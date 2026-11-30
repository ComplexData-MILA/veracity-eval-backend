import asyncio
import logging
from abc import ABC, abstractmethod
from typing import List, Optional
from uuid import UUID

from app.core.config import settings
from app.core.utils.domain_preferences import matches_preferred_domain
from app.core.utils.url import normalize_domain_name
from app.models.database.models import SourceModel

logger = logging.getLogger(__name__)


class WebSearchServiceInterface(ABC):
    @abstractmethod
    async def search_and_create_sources(
        self,
        claim_text: str,
        search_id: UUID,
        num_results: int = 5,
        language: str = "english",
        preferred_domains: list[str] | None = None,
    ) -> List[SourceModel]:
        pass

    @abstractmethod
    async def fetch_results(
        self, claim_text: str, language: str = "english", preferred_domains: list[str] | None = None
    ) -> List[dict]:
        """The provider call alone, with no DB access, so it is safe to run concurrently."""

    async def fetch_trusted_first(self, claim_text: str, language: str = "english") -> List[dict]:
        """Trusted results alone if they come from at least TRUSTED_MIN_SOURCES different sites; otherwise the wider
        web's results, as before, followed by up to 3 trusted ones."""
        domains = settings.TRUSTED_SOURCE_DOMAINS
        # Both searches at once: the trusted sites were enough for only 4 of 51 subclaims on the Canada set, so waiting
        # for the trusted search before starting the wider one added a whole search (about 1.5 s) to almost every check
        trusted_items, wider_items = await asyncio.gather(
            self.fetch_results(claim_text, language, domains), self.fetch_results(claim_text, language)
        )
        trusted = [item for item in trusted_items if matches_preferred_domain(item.get("link", ""), domains)]
        # Different sites, so one site's pages can't stop the search on their own
        sites = {normalize_domain_name(item["link"]) for item in trusted}
        enough = len(sites) >= settings.TRUSTED_MIN_SOURCES
        logger.info(
            f"Trusted-first {claim_text[:80]!r}: {len(trusted)} relevant results from {len(sites)} trusted sites "
            f"(need {settings.TRUSTED_MIN_SOURCES}) -> {'trusted only' if enough else 'adding the wider web'}"
        )
        if enough:
            return trusted
        # Too few: the trusted sites don't cover the claim well (a developing story, say), so the wider web leads and
        # up to 3 trusted results follow; listed first, trusted pages that miss the story crowded out the reports
        trusted = trusted[:3]
        links = {item["link"] for item in trusted}
        wider = [item for item in wider_items if item.get("link") not in links]
        return wider[:7] + trusted

    @abstractmethod
    async def create_sources(
        self, items: List[dict], search_id: UUID, preferred_domains: list[str] | None = None
    ) -> List[SourceModel]:
        """Save fetched results. This uses the shared DB session, so call it one search at a time."""

    @abstractmethod
    async def _get_existing_source(self, url: str) -> Optional[SourceModel]:
        pass

    @abstractmethod
    async def _update_source_analysis(
        self, source: SourceModel, search_id: UUID, credibility_score: float
    ) -> SourceModel:
        pass

    @abstractmethod
    async def _create_new_source(
        self, item: dict, search_id: UUID, domain_id: UUID, credibility_score: float
    ) -> Optional[SourceModel]:
        pass

    @abstractmethod
    def format_sources_for_prompt(self, sources: List[SourceModel], language: str = "english") -> str:
        pass

    @abstractmethod
    def calculate_overall_credibility(self, sources: List[SourceModel]) -> float:
        pass
