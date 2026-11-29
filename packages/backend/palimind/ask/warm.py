"""Warm a knowledge space's retrieval assets in the background.

First-question latency pays for loading FAISS and for the first embedding
request. Warming on space activation moves that cost off the Ask path. Tasks
are deduplicated per root and removed when done, so repeated activation cannot
accumulate threads or futures.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_TASKS: dict[str, asyncio.Task] = {}
_MAX_TASKS = 16


def warm_space(root: Path) -> None:
    """Load the vector index and touch the embedding model. Best-effort."""
    root = Path(root)
    try:
        from palimind.config import load_config
        from palimind.core.embedder import generate_embeddings_batch
        from palimind.storage.vector_store import index_dimension

        dimension = index_dimension(root)
        config = load_config(root)
        url = str(config.get("ollama_base_url") or "http://localhost:11434")
        model = str(config.get("embed_model") or "bge-m3")
        generate_embeddings_batch(
            ["palimind warmup"],
            url,
            model,
            root,
            expected_dim=dimension,
            timeout=5.0,
        )
    except Exception as exc:  # noqa: BLE001 - warming must never break activation
        logger.debug("Space warm-up failed for %s: %s", root, exc)


def schedule_warm(root: Path) -> None:
    """Start one warm-up task per space; safe to call repeatedly."""
    key = str(Path(root))
    existing = _TASKS.get(key)
    if existing is not None and not existing.done():
        return
    if existing is not None:
        _TASKS.pop(key, None)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(asyncio.to_thread(warm_space, Path(root)))
    _TASKS[key] = task

    def _done(finished: asyncio.Task) -> None:
        if _TASKS.get(key) is finished:
            _TASKS.pop(key, None)

    task.add_done_callback(_done)
    if len(_TASKS) > _MAX_TASKS:
        # Drop finished entries first; otherwise evict the oldest schedule.
        for stale_key, stale in list(_TASKS.items()):
            if stale.done():
                _TASKS.pop(stale_key, None)
        if len(_TASKS) > _MAX_TASKS:
            _TASKS.pop(next(iter(_TASKS)), None)
