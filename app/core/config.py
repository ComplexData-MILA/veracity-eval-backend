import logging
import os
from functools import lru_cache
from typing import List, Optional

from pydantic_settings import BaseSettings  # type: ignore

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    DATABASE_URL: Optional[str] = None
    DATABASE_PASSWORD: Optional[str] = None
    POSTGRES_USER: str = "will"
    POSTGRES_PASSWORD: str = "nordai123"
    POSTGRES_DB: str = "mitigation_misinformation_db"
    POSTGRES_HOST: str = "misinformation_mitigation_db"
    POSTGRES_PORT: str = "5432"

    # Llama 4 on Vertex MaaS is served only from us-east5
    VERTEX_AI_LOCATION: str = "us-east5"
    VERTEX_AI_ENDPOINT_ID: str = "us-central1-aiplatform.googleapis.com"
    GOOGLE_CLOUD_PROJECT: str = "misinformation-mitigation"
    GOOGLE_APPLICATION_CREDENTIALS: str = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "service-account.json"
    )
    GOOGLE_SEARCH_API_KEY: str = ""
    GOOGLE_SEARCH_ENGINE_ID: str = ""

    SERPER_API_KEY: str = ""

    TOGETHER_API_KEY: str = ""

    LLAMA_MODEL_NAME: str = "meta/llama-4-scout-17b-16e-instruct-maas"

    # Which provider backs claim extraction: "vertex" | "together"
    EXTRACTION_LLM_PROVIDER: str = "vertex"
    # Longest input the extraction step will process; longer text is refused
    # rather than truncated so the user never confirms an incomplete list.
    MAX_EXTRACTION_CHARS: int = 8000

    AUTH0_DOMAIN: str = "veri-fact.ca.auth0.com"
    AUTH0_AUDIENCE: str = "https://veri-fact.ca.auth0.com/api/v2/"
    AUTH0_CLIENT_ID: str = ""
    AUTH0_CLIENT_SECRET: str = ""
    AUTH0_ALGORITHMS: str = "RS256"
    AUTH0_ISSUER: str = "https://veri-fact.ca.auth0.com/"

    # Semantic cache of completed analyses (pgvector). "off" disables it entirely,
    # e.g. for a benchmark deployment; per-request eval_mode does the same.
    SEMANTIC_CACHE_MODE: str = "on"  # "on" | "shadow" | "off"
    # On/off switches for benchmarking each feature alone; flip with `kubectl set env` (pod restarts, no deploy)
    SEMANTIC_CACHE_ENABLED: bool = True
    # Clarifying questions before a check and the follow-up router after it
    MULTITURN_ENABLED: bool = True
    # Screen every claim for requests for harmful help before any search or cached verdict (~0.35 s, one LLM call)
    HARM_CHECK_ENABLED: bool = True
    # One LLM call both clarifies the claim and plans its first search (CLARIFY_AND_PLAN); False restores the
    # separate CLARIFY_CLAIM call and turn 1 of the search loop
    USE_COMBINED_MULTI_PROMPT: bool = True
    # JSON file of prompt texts overriding AnalysisPrompt, reloaded when it changes (no redeploy); "" turns this off.
    # In Kubernetes it is the veracity-prompt-overrides ConfigMap; see docs/prompt-overrides.md
    PROMPT_OVERRIDES_PATH: str = ""
    # Per-user limits on routes that call the LLM; 0 turns a limit off, e.g. for a benchmark run
    LLM_RATE_LIMIT_PER_MINUTE: int = 30
    LLM_RATE_LIMIT_PER_DAY: int = 500
    LLM_MAX_OUTPUT_TOKENS: int = 4096
    # Per-attempt limit on a Vertex model call, and retries after a timeout or server error. Without them the client
    # waits 600 s and retries twice, so a check hung for up to half an hour while Vertex was failing.
    LLM_TIMEOUT_SECONDS: float = 60
    # INFO has one line per decision in a check (query, results kept, verdict per part); DEBUG adds every source and
    # the raw verdict reply
    LOG_LEVEL: str = "INFO"
    LLM_MAX_RETRIES: int = 1
    # Comma-separated Auth0 ids allowed to edit domain credibility; empty means nobody
    ADMIN_AUTH0_IDS: str = ""
    SEMCACHE_EMBEDDING_MODEL: str = "text-multilingual-embedding-002"
    SEMCACHE_EMBEDDING_LOCATION: str = "us-central1"
    # Similarity only proposes candidates (top K above T_RECALL); the NLI verifier decides reuse.
    # T_RECALL / ENTAIL_T were calibrated on curated claim pairs, XNLI and role-swap pairs (docs/semantic-cache.md).
    SEMCACHE_TOP_K: int = 3
    SEMCACHE_T_RECALL: float = 0.85
    SEMCACHE_VERIFIER_MODEL: str = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
    # Run the verifier with its vocabulary trimmed to EN/FR pieces (~0.37 GB instead of ~1.27 GB loaded)
    SEMCACHE_VERIFIER_TRIM: bool = True
    SEMCACHE_ENTAIL_T: float = 0.92
    # NLI matching for the subclaim cache (whole claims are matched on exact text only, for batch runs).
    # false: exact (normalized) subclaim matches only and the NLI model is not loaded. Embeddings are still stored,
    # so turning it back on can match entries written meanwhile.
    SEMCACHE_NLI_ENABLED: bool = True
    # Oldest entry each path may reuse: interactive UI checks, and POST /claims/batch
    SEMCACHE_UI_TTL_HOURS: int = 24
    SEMCACHE_BATCH_TTL_HOURS: int = 168
    # The oldest entries are deleted once the cache holds this many (~11 KB each with indexes)
    SEMCACHE_MAX_ENTRIES: int = 50_000
    SEMCACHE_VERDICT_TEMPERATURE: float = 0.2
    SEMCACHE_REPLAY_DELAY_MS: int = 15

    # Atomic claim decomposition before the search loop (CAAFC, arXiv 2605.12436), on a small MaaS model
    CLAIM_DECOMPOSITION_ENABLED: bool = True
    # gpt-oss-20b is not offered as MaaS; Gemma 4 matched gpt-oss-120b on WiCE and is faster (docs/claim-decomposition.md)
    DECOMPOSE_MODEL_NAME: str = "google/gemma-4-26b-a4b-it-maas"
    # Gemma 4 on Vertex MaaS is served only through the global endpoint
    DECOMPOSE_LOCATION: str = "global"
    # Both MaaS decomposers occasionally stall for 30-60 s; past this, the claim is checked whole
    DECOMPOSE_TIMEOUT_S: float = 3.0
    DECOMPOSE_MAX_SUBCLAIMS: int = 5
    # Score the verdict in code from the sources behind each part of the claim (docs/verdict-scoring.md)
    WEIGHTED_VERDICT: bool = True
    # The weighted verdict judges at most this many sources, the most trusted first (all are still saved and listed)
    WEIGHTED_MAX_SOURCES: int = 20
    # Search these sites first and the wider web only if their results come from fewer than TRUSTED_MIN_SOURCES
    # different sites; the verdict is told to weigh sources by credibility (docs/verdict-scoring.md). A site matches
    # its subdomains, and "gc.ca" covers every federal department. Keep it short: it goes into the search query.
    TRUSTED_SOURCES_FIRST: bool = True
    TRUSTED_SOURCE_DOMAINS: List[str] = [
        # Canada: federal (bilingual), Parliament, and the largest provinces, Québec in French
        "canada.ca",
        "gc.ca",
        "parl.ca",
        "quebec.ca",
        "gouv.qc.ca",
        "ontario.ca",
        "gov.bc.ca",
        "alberta.ca",
        # International
        "who.int",
        "un.org",
        "oecd.org",
        # News rated High in domain_pc1.csv: Canadian in English and French, and one international agency
        "cbc.ca",
        "ledevoir.com",
        "reuters.com",
    ]
    TRUSTED_MIN_SOURCES: int = 5
    # Search results less similar than this to the query (embedding cosine) are dropped, so pages that aren't about
    # the claim never become evidence or count as trusted coverage; 0 turns the check off (docs/verdict-scoring.md)
    SEARCH_RELEVANCE_MIN: float = 0.70
    # With TRUSTED_SOURCES_FIRST, the planner only gathers evidence: at most this many turns (1 + extra searches)
    RETRIEVAL_MAX_TURNS: int = 4
    # The government and intergovernmental sites in that list: with TRUSTED_SOURCES_FIRST they are rated 1.0 and form
    # the Official tier (weight 4), including sites under "gc.ca" that have no row in the domains table
    OFFICIAL_SOURCE_DOMAINS: List[str] = [
        # Canada: federal (bilingual), Parliament, and the largest provinces, Québec in French
        "canada.ca",
        "gc.ca",
        "parl.ca",
        "quebec.ca",
        "gouv.qc.ca",
        "ontario.ca",
        "gov.bc.ca",
        "alberta.ca",
        # International
        "who.int",
        "un.org",
        "oecd.org",
    ]
    # Reuse a cached subclaim's search results for a different claim; needs decomposition and the semantic cache on
    SUBCLAIM_CACHE_ENABLED: bool = True
    SUBCLAIM_CACHE_MAX_ENTRIES: int = 200_000

    DEBUG: bool = False

    # For OpenFake
    OPENFAKE_API_URL: str = "https://deepfake-detector.ai4.institute/api/predict"
    MEDIA_VERIFICATION_ENABLED: bool = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if self.DEBUG:
            self._log_debug_info()

    def _log_debug_info(self) -> None:
        """Log debug information about configuration"""

        def mask_password_in_url(url: str) -> str:
            if not url:
                return "None"
            try:
                from urllib.parse import urlparse, urlunparse

                parsed = urlparse(url)
                if "@" in parsed.netloc:
                    userpass, host = parsed.netloc.rsplit("@", 1)
                    if ":" in userpass:
                        user, _ = userpass.split(":", 1)
                        masked_netloc = f"{user}:****@{host}"
                        parsed = parsed._replace(netloc=masked_netloc)
                return urlunparse(parsed)
            except Exception as e:
                logger.error(f"Error masking URL: {e}")
                return "Error masking URL"

        print("\n=== Configuration Debug Information ===")
        print(f"Current working directory: {os.getcwd()}")
        print(f"Environment file location: {os.path.join(os.getcwd(), '.env')}")
        print("\nEnvironment variables loaded:")
        print(f"DATABASE_URL: {mask_password_in_url(self.DATABASE_URL)}")
        print(f"Using Direct DB URL: {bool(self.DATABASE_URL)}")
        print(f"VERTEX_AI_LOCATION: {self.VERTEX_AI_LOCATION}")
        print(f"VERTEX_AI_ENDPOINT_ID: {self.VERTEX_AI_ENDPOINT_ID}")
        print(f"GOOGLE_CLOUD_PROJECT: {self.GOOGLE_CLOUD_PROJECT}")
        print(f"GOOGLE_SEARCH_ENGINE_ID: {self.GOOGLE_SEARCH_ENGINE_ID}")
        print(f"Google Search API configured: {bool(self.GOOGLE_SEARCH_API_KEY)}")
        print(f"Serper Search API configured: {bool(self.SERPER_API_KEY)}")
        print(f"Together AI API configured: {bool(self.TOGETHER_API_KEY)}")
        print(f"LLAMA_MODEL_NAME: {self.LLAMA_MODEL_NAME}")
        print("=====================================\n")

    @property
    def semantic_cache_enabled(self) -> bool:
        return self.SEMANTIC_CACHE_ENABLED and self.SEMANTIC_CACHE_MODE != "off"

    @property
    def get_sync_database_url(self) -> str:
        """Get synchronous database URL for migrations"""
        if self.DATABASE_URL:
            if self.DATABASE_URL.startswith("postgresql+asyncpg://"):
                return self.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
            return self.DATABASE_URL

        return (
            f"postgresql://"
            f"{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
            f"{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/"
            f"{self.POSTGRES_DB}"
        )

    @property
    def get_async_database_url(self) -> str:
        """Get async database URL for application"""
        sync_url = self.get_sync_database_url
        if sync_url.startswith("postgresql://"):
            return sync_url.replace("postgresql://", "postgresql+asyncpg://")
        return sync_url

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    """Cached settings instance"""
    return Settings()


settings = get_settings()
