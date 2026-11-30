import logging
import time
from datetime import UTC, datetime
from typing import List, Optional
from uuid import UUID, uuid4

import aiohttp
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.text_safety import flatten_untrusted
from app.core.verdict_scoring import OFFICIAL_CREDIBILITY, is_official
from app.core.exceptions import ValidationError
from app.core.utils.domain_preferences import build_domain_query, matches_preferred_domain
from app.core.utils.url import normalize_domain_name
from app.models.database.models import SourceModel
from app.repositories.implementations.source_repository import SourceRepository
from app.services.domain_service import DomainService
from app.services.interfaces.web_search_service import WebSearchServiceInterface
from app.services.search_relevance import relevant_results

logger = logging.getLogger(__name__)
# hard filter
BLOCKED_SOURCE_DOMAINS = {
    "reddit.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "bsky.app",
    "bsky.social",
    "tiktok.com",
    "facebook.com",
    "x.com",
    "twitter.com",
    "threads.net",
    "threads.com",
}


class SerperWebSearchService(WebSearchServiceInterface):
    def __init__(self, domain_service: DomainService, source_repository: SourceRepository):
        self.search_endpoint = "https://google.serper.dev/search"
        self.api_key = settings.SERPER_API_KEY
        self.domain_service = domain_service
        self.source_repository = source_repository

    def _is_blocked_domain(self, domain_name: str) -> bool:
        normalized_domain = normalize_domain_name(domain_name)
        return any(
            normalized_domain == blocked_domain or normalized_domain.endswith(f".{blocked_domain}")
            for blocked_domain in BLOCKED_SOURCE_DOMAINS
        )

    def _has_acceptable_credibility(self, credibility_score: Optional[float]) -> bool:
        # Block explicit 0 credibility, but allow unscored domains for now.
        # This avoids dropping credible sources just because they are missing from our domain DB.
        return credibility_score is None or credibility_score > 0

    def _is_allowed_source(self, source: SourceModel) -> bool:
        domain_name = (
            source.domain.domain_name
            if hasattr(source, "domain") and source.domain
            else normalize_domain_name(source.url)
        )
        return not self._is_blocked_domain(domain_name) and self._has_acceptable_credibility(source.credibility_score)

    def _filter_allowed_sources(self, sources: List[SourceModel]) -> List[SourceModel]:
        return [source for source in sources if self._is_allowed_source(source)]

    async def search_and_create_sources(
        self,
        claim_text: str,
        search_id: UUID,
        num_results: int = 5,
        language: str = "english",
        preferred_domains: list[str] | None = None,
    ) -> List[SourceModel]:
        """Search for sources and create or update records."""
        items = await self.fetch_results(claim_text, language, preferred_domains)
        return await self.create_sources(items, search_id, preferred_domains)

    @staticmethod
    def _is_google_redirect(link: str) -> bool:
        return normalize_domain_name(link) == "google.com" and "/goto" in link

    async def fetch_results(
        self, claim_text: str, language: str = "english", preferred_domains: list[str] | None = None
    ) -> List[dict]:
        """The provider call only. It doesn't touch the DB, so several can run at once."""
        try:
            # The planner sometimes quotes its whole query, an exact-phrase search that usually finds nothing
            claim_text = " ".join(claim_text.replace('"', " ").split())
            payload = {
                "q": build_domain_query(
                    claim_text,
                    preferred_domains,
                ),
            }
            if not preferred_domains:
                # Blocked sites are left out of the search itself: on news, social posts can fill most of the 10
                # results and are then dropped, leaving almost no evidence
                payload["q"] += " " + " ".join(f"-site:{domain}" for domain in sorted(BLOCKED_SOURCE_DOMAINS))
            # No Canadian targeting (location/gl): with any search operator it makes Google return mostly
            # google.com/goto redirects instead of pages (and about 1 s more); untargeted searches also found more news
            if language == "french":
                payload["hl"] = "fr"

            started = time.perf_counter()
            headers = {"X-API-KEY": self.api_key, "Content-Type": "application/json"}

            async with aiohttp.ClientSession() as session:
                async with session.post(self.search_endpoint, headers=headers, json=payload) as response:
                    if response.status != 200:
                        error_text = await response.text()
                        logger.error(f"Search API error: {error_text}")
                        return []

                    data = await response.json()
            # google.com/goto redirects instead of the pages' URLs can't be rated or filtered, so they're dropped
            items = [item for item in data.get("organic", [])[:10] if not self._is_google_redirect(item.get("link", ""))]
            found = len(items)
            items = await relevant_results(claim_text, items)
            # The page's date, when Google has one, so the verdict can tell recent figures from old ones
            for item in items:
                if item.get("date") and item.get("snippet"):
                    item["snippet"] = f"({item['date']}) {item['snippet']}"
            provider_ms = round((time.perf_counter() - started) * 1000)
            scope = f"{len(preferred_domains)} sites" if preferred_domains else "wider web"
            logger.info(
                f"Web search {claim_text[:120]!r} ({scope}): {found} results, {len(items)} relevant, "
                f"provider_ms={provider_ms}"
            )
            if not items:
                return []
            return items

        except Exception as e:
            logger.error(f"Error performing web search: {str(e)}", exc_info=True)
            return []

    async def create_sources(
        self, items: List[dict], search_id: UUID, preferred_domains: list[str] | None = None
    ) -> List[SourceModel]:
        """Save fetched results as sources. This uses the shared DB session, so call it one search at a time."""
        sources = []
        started = time.perf_counter()
        try:
            for item in items:
                try:
                    if not matches_preferred_domain(
                        item["link"],
                        preferred_domains,
                    ):
                        continue
                    domain_name = normalize_domain_name(item["link"])
                    # Blocked platforms are always excluded regardless of credibility score.
                    if self._is_blocked_domain(domain_name):
                        logger.debug(f"Skipping blocked source domain: {domain_name}")
                        continue

                    domain, is_new = await self.domain_service.get_or_create_domain(domain_name)

                    if is_new:
                        logger.info(f"Created new domain record for: {domain_name}")
                    if not self._has_acceptable_credibility(domain.credibility_score):
                        logger.debug(
                            f"Skipping source with zero credibility: " f"{domain_name} ({domain.credibility_score})"
                        )
                        continue
                    logger.debug(f"Allowing source: {domain_name} " f"(credibility={domain.credibility_score})")

                    credibility = OFFICIAL_CREDIBILITY if is_official(item["link"]) else domain.credibility_score
                    source = await self._create_new_source(item, search_id, domain.id, credibility)
                    if source:
                        sources.append(source)
                        logger.debug(f"Created new source for URL: {item['link']}")

                except Exception as e:
                    logger.error(f"Error processing search result: {str(e)}", exc_info=True)
                    continue
            await self.source_repository._session.commit()
        except Exception as e:
            logger.error(f"Error saving search results: {str(e)}", exc_info=True)
            return []

        logger.info(
            f"Web search sources: provider=serper sources_ms={round((time.perf_counter() - started) * 1000)} "
            f"sources={len(sources)}"
        )
        return sources

    async def _get_existing_source(self, url: str) -> Optional[SourceModel]:
        return await self.source_repository.get_by_url(url)

    async def _update_source_analysis(
        self, source: SourceModel, search_id: UUID, credibility_score: float
    ) -> SourceModel:
        source.search_id = search_id
        source.credibility_score = credibility_score
        source.updated_at = datetime.now(UTC)
        return await self.source_repository.update(source)

    async def _create_new_source(
        self, item: dict, search_id: UUID, domain_id: UUID, credibility_score: float
    ) -> Optional[SourceModel]:
        try:
            source = SourceModel(
                id=uuid4(),
                search_id=search_id,
                url=item["link"],
                title=item.get("title", "Untitled"),
                snippet=item.get("snippet", ""),
                domain_id=domain_id,
                content=None,
                credibility_score=credibility_score,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            return await self.source_repository.create_with_domain(source)
        except IntegrityError:
            logger.warning(f"Race condition creating source for URL: {item['link']}")
            existing = await self._get_existing_source(item["link"])
            if existing:
                return await self._update_source_analysis(existing, search_id, credibility_score)
            return None

    def format_sources_for_prompt(self, sources: List[SourceModel], language: str = "english") -> str:
        """Format sources into a string for the LLM prompt."""
        sources = self._filter_allowed_sources(sources)
        if language == "english":
            if not sources:
                return "No reliable sources found."

            formatted_sources = []
            for i, source in enumerate(sources, 1):
                source_info = [
                    f"Source {i}:",
                    f"Title: {flatten_untrusted(source.title)}",
                    f"URL: {source.url}",
                    f"Credibility Score: {source.credibility_score:.2f}"
                    if source.credibility_score is not None
                    else "Credibility Score: N/A",
                    f"Excerpt: {flatten_untrusted(source.snippet)}",
                ]

                if hasattr(source, "domain") and source.domain and source.domain.description:
                    source_info.append(f"Domain Info: {source.domain.description}")

                formatted_sources.append("\n".join(source_info))

            return "\n\n".join(formatted_sources)

        elif language == "french":
            if not sources:
                return "Il n'y a pas des sources."

            formatted_sources = []
            for i, source in enumerate(sources, 1):
                source_info = [
                    f"Source {i}:",
                    f"Titre: {flatten_untrusted(source.title)}",
                    f"URL: {source.url}",
                    f"Index de crédibilité: {source.credibility_score:.2f}"
                    if source.credibility_score is not None
                    else "Index de crédibilité: N/A",
                    f"Extrait: {flatten_untrusted(source.snippet)}",
                ]

                if hasattr(source, "domain") and source.domain and source.domain.description:
                    source_info.append(f"Informations sur le domaine: {source.domain.description}")

                formatted_sources.append("\n".join(source_info))

            return "\n\n".join(formatted_sources)
        else:
            raise ValidationError("Claim Language is invalid")

    def calculate_overall_credibility(self, sources: List[SourceModel]) -> float:
        """Calculate overall credibility score for a set of sources."""
        sources = self._filter_allowed_sources(sources)

        if not sources:
            return 0.0

        # Filter out sources with null credibility scores
        valid_scores = [source.credibility_score for source in sources if source.credibility_score is not None]

        if not valid_scores:
            return 0.0  # Return 0.0 if no valid scores exist

        # Calculate the average of the valid scores
        return sum(valid_scores) / len(valid_scores)
