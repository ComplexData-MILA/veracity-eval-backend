"""Drops search results that aren't about what was searched, judged by meaning (the semantic cache's embedding model).

A search restricted to trusted sites returns their closest pages even when none covers the claim (1998 tax treaties
for a Montreal council story), and those pages then passed for evidence and stopped the search from going wider.
"""

import asyncio
import logging
import math
from typing import Dict, List

from app.core.config import settings

logger = logging.getLogger(__name__)

EMBED_TIMEOUT_SECONDS = 10  # one batched call normally takes about 0.2 s; past this the results are kept unfiltered


def _cosine(a: List[float], b: List[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a) * sum(y * y for y in b)) or 1.0)


async def _embed(texts: List[str]) -> List[List[float]]:
    from vertexai.language_models import TextEmbeddingInput

    from app.services.semantic_cache_service import _get_embedding_model

    result = await _get_embedding_model().get_embeddings_async([TextEmbeddingInput(t, "SEMANTIC_SIMILARITY") for t in texts])
    return [r.values for r in result]


async def warm_up() -> None:
    """Load the embedding model at startup: the first call takes about 5 s, and every search of the first check after a
    restart waited for it."""
    from app.services.semantic_cache_service import _get_embedding_model

    try:
        await asyncio.to_thread(_get_embedding_model)  # synchronous, so off the event loop
        await _embed(["warm up"])
    except Exception as e:
        logger.warning(f"Search relevance warm-up failed: {type(e).__name__} {e}")


async def relevant_results(query: str, items: List[Dict]) -> List[Dict]:
    """The results whose title and snippet are at least SEARCH_RELEVANCE_MIN similar to the query (0 = off).

    If the embedding call fails, every result is kept: a search must not fail because the filter did.
    """
    threshold = settings.SEARCH_RELEVANCE_MIN
    if not threshold or not items:
        return items
    try:
        texts = [query] + [f"{item.get('title', '')}. {item.get('snippet', '')}" for item in items]
        vectors = await asyncio.wait_for(_embed(texts), EMBED_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning(f"Search relevance check failed, keeping every result: {type(e).__name__} {e}")
        return items
    similarity = [_cosine(vectors[0], vector) for vector in vectors[1:]]
    for item, value in zip(items, similarity):
        if value < threshold:
            logger.debug(f"Dropped as not relevant ({value:.2f}): {item.get('link')}")
    return [item for item, value in zip(items, similarity) if value >= threshold]
