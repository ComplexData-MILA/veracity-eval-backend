# from app.services.user_service import UserService
# from app.repositories.implementations.user_repository import UserRepository
# from app.db.session import AsyncSessionLocal
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import router
from app.core.auth.auth0_middleware import Auth0Middleware
from app.core.config import settings
from app.core.llm import prompt_overrides
from app.core.log_context import CheckFilter
from app.core.scoring import load_distribution
from app.services import search_relevance
from app.services.claim_matching import ClaimVerifier

formatter = logging.Formatter(fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

BASE_DIR = Path(__file__).resolve().parent

# Point to the CSV in that same folder
DISTRIBUTION_FILE = str(BASE_DIR / "distribution_1497.csv")

logging.basicConfig(
    level=settings.LOG_LEVEL.upper(),
    format="%(asctime)s | %(levelname)s | %(check)s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# Every line names its check ("claim 1a2b3c4d"), so concurrent sessions can be followed with grep
for handler in logging.getLogger().handlers:
    handler.addFilter(CheckFilter())

logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logging.getLogger("uvicorn.error").setLevel(logging.ERROR)
logging.getLogger("fastapi").setLevel(logging.WARNING)


# async def get_user_service_startup():
#     async with AsyncSessionLocal() as session:
#         user_repo = UserRepository(session)
#         return UserService(user_repo)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.info("API Starting up")
    # user_service = await get_user_service_startup()
    app.state.auth_middleware = Auth0Middleware()
    load_distribution(DISTRIBUTION_FILE)
    if settings.PROMPT_OVERRIDES_PATH:
        app.state.prompt_overrides = asyncio.create_task(prompt_overrides.watch(settings.PROMPT_OVERRIDES_PATH))
    if (
        settings.semantic_cache_enabled
        and settings.SEMCACHE_NLI_ENABLED
        and settings.CLAIM_DECOMPOSITION_ENABLED
        and settings.SUBCLAIM_CACHE_ENABLED
    ):
        # Only the subclaim cache uses NLI. Load it in the background so startup and health checks aren't delayed
        app.state.verifier_warm_up = asyncio.create_task(ClaimVerifier().warm_up())
    if settings.SEARCH_RELEVANCE_MIN:
        app.state.relevance_warm_up = asyncio.create_task(search_relevance.warm_up())
    yield
    logging.info("API Shutting down")


app = FastAPI(
    title="Misinformation Mitigation API",
    response_model_exclude_unset=True,
    response_validation=False,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://misinformation-mitigation-ui.vercel.app",
        "http://localhost:3000",
        "https://www.veri-fact.ai",
        "https://veracity-eval-frontend-git-g0frontend-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g1frontend-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g2frontend-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g1frontendmod-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g1frontendmod2-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g0frontendmod-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-feature-open-f37c90-complex-data-lab.vercel.app",
        "https://veracity-eval-frontend-git-g0frontend-veracity-s-projects.vercel.app",
        "https://veracity-eval-frontend-git-g0frontendmod-veracity-s-projects.vercel.app",
        "https://veracity-eval-frontend-git-dev-env-veracity-s-projects.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

app.include_router(router, prefix="/v1")


@app.middleware("http")
async def server_timing(request: Request, call_next):
    """Time to response headers: the whole request, or for a stream its setup (auth, loading the claim)."""
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = (time.perf_counter() - started) * 1000
    response.headers["Server-Timing"] = f"app;dur={elapsed:.1f}"
    if request.url.path != "/v1/health":
        logging.info(f"Request timings: {request.method} {request.url.path} {response.status_code} ms={elapsed:.0f}")
    return response
