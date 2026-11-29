"""FlashAsk: a deadline-driven, model-agnostic retrieval and answer path."""

from palimind.ask.flash import (
    answer_cache_get,
    answer_cache_set,
    clear_flash_cache,
    fast_ask,
    fast_retrieve,
    index_fingerprint,
)
from palimind.ask.router import classify_query

__all__ = [
    "answer_cache_get",
    "answer_cache_set",
    "classify_query",
    "clear_flash_cache",
    "fast_ask",
    "fast_retrieve",
    "index_fingerprint",
]
