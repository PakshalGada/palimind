"""Vector store backed by FAISS HNSW index.

Provides:
- Sub-millisecond approximate nearest-neighbour search via HNSW
- O(1) deletion by external uint64 ID (via removed-ids set + lazy rebuild)
- Configurable quantization (none / sq8 / pq)
- Disk persistence via faiss.write_index() / faiss.read_index()

The external IDs stored in FAISS are the ``id`` primary keys from the
``chunks`` SQLite table.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from palimind.config import palimind_dir
from palimind.exceptions import VectorIndexError

_DEFAULT_DIM = 768
_M = 32  # HNSW bi-directional links per node
_EF_CONSTRUCTION = 200  # HNSW build-time search depth
_EF_SEARCH = 64  # HNSW query-time search depth
_REBUILD_THRESHOLD = 0.05  # rebuild when removed_ids > 5% of total vectors

_META_FILE = "faiss_meta.json"
_INDEX_FILE = "faiss.index"
_REMOVED_FILE = "faiss_removed.json"
_STAMP_FILE = "faiss_stamp.json"  # records {model, dim} the index was built with

# Module-level cache to avoid disk reads on every search
_global_search_cache: dict[str, tuple[faiss.Index, dict[int, dict[str, Any]], set[int]]] = {}


def _index_path(root: Path) -> Path:
    return palimind_dir(root) / _INDEX_FILE


def _meta_path(root: Path) -> Path:
    return palimind_dir(root) / _META_FILE


def _removed_path(root: Path) -> Path:
    return palimind_dir(root) / _REMOVED_FILE


def _stamp_path(root: Path) -> Path:
    return palimind_dir(root) / _STAMP_FILE


def _atomic_write_text(path: Path, text: str) -> None:
    """Write *text* via temp file + ``os.replace`` so a crash never leaves a
    truncated sidecar that makes the whole index unloadable."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with tmp.open("w") as f:
        f.write(text)
    os.replace(tmp, path)


def read_stamp(root: Path) -> dict[str, Any] | None:
    """Return the {model, dim} stamp the persisted index was built with."""
    p = _stamp_path(root)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_stamp(root: Path, model: str, dim: int, chunker: int | None = None) -> None:
    """Record which embedding model + dimension produced the index.

    ``chunker`` records the chunker version so an index built with older
    chunking semantics is rebuilt instead of being silently mixed with new
    child chunks.
    """
    payload: dict[str, Any] = {"model": model, "dim": int(dim)}
    if chunker is not None:
        payload["chunker"] = int(chunker)
    try:
        _atomic_write_text(_stamp_path(root), json.dumps(payload))
    except Exception:
        pass


def _load_meta(root: Path) -> dict[int, dict[str, Any]]:
    p = _meta_path(root)
    if not p.exists():
        return {}
    with p.open() as f:
        raw: dict[str, Any] = json.load(f)
    return {int(k): v for k, v in raw.items()}


def _save_meta(root: Path, meta: dict[int, dict[str, Any]]) -> None:
    _atomic_write_text(_meta_path(root), json.dumps({str(k): v for k, v in meta.items()}))


def _load_removed(root: Path) -> set[int]:
    p = _removed_path(root)
    if not p.exists():
        return set()
    try:
        return set(json.loads(p.read_text()))
    except Exception:
        return set()


def _save_removed(root: Path, removed: set[int]) -> None:
    _atomic_write_text(_removed_path(root), json.dumps(sorted(removed)))


def _create_index(dim: int, quantization: str = "none") -> faiss.Index:
    """Create a FAISS HNSW index with the given quantization strategy."""
    quantizer: Any
    if quantization == "sq8":
        # 8-bit scalar quantization — 4x compression vs float32
        quantizer = faiss.IndexHNSWSQ(
            dim,
            faiss.ScalarQuantizer.QT_8bit,  # type: ignore[arg-type]
            _M,
        )
    elif quantization == "pq":
        # Product quantization — M_sub=8, nbits=8 (faiss signature: d, M, nbits)
        quantizer = faiss.IndexHNSWPQ(dim, _M, 8)  # type: ignore[arg-type]
    else:
        # No quantization — best accuracy, float32 storage
        quantizer = faiss.IndexHNSWFlat(dim, _M)

    quantizer.hnsw.efConstruction = _EF_CONSTRUCTION
    quantizer.hnsw.efSearch = _EF_SEARCH

    # Wrap in IndexIDMap to support arbitrary int64 external IDs
    return faiss.IndexIDMap(quantizer)


def _load_index(root: Path, dim: int = _DEFAULT_DIM, quantization: str = "none") -> faiss.Index:
    p = _index_path(root)
    if p.exists():
        # The persisted index is authoritative; trust its own dimension rather
        # than a hard-coded default (which broke 1024-dim models like bge-m3).
        try:
            return faiss.read_index(str(p))
        except Exception as e:
            raise VectorIndexError(f"Vector index at {p} could not be loaded: {e}") from e
    return _create_index(dim, quantization)


def index_load_error(root: Path, expected_model: str | None = None) -> str | None:
    """Return why the persisted index cannot be used, or ``None`` if it is
    absent or healthy. Never raises — intended as a pre-flight check.

    Also flags an embedding-model change (the stamp recorded at build time vs
    ``expected_model``) so callers can rebuild instead of mixing vectors from
    two incompatible models.
    """
    p = _index_path(root)
    if not p.exists():
        return None
    try:
        faiss.read_index(str(p))
        # Also check meta is readable
        _load_meta(root)
    except Exception as e:
        return str(e)

    stamp = read_stamp(root)
    if expected_model and stamp and stamp.get("model"):
        if stamp["model"] != expected_model:
            return (
                f"Embedding model changed ({stamp['model']} → {expected_model}) — rebuilding index"
            )
    return None


_COMPAT_CACHE: dict[tuple[str, int, int, str, int], str | None] = {}


def index_compatibility_error(
    root: Path,
    *,
    expected_model: str | None = None,
    expected_dim: int | None = None,
) -> str | None:
    """Return an actionable incompatibility message, or ``None`` if healthy.

    The result is cached by index mtime/size: this is called on the query path,
    and re-reading a multi-megabyte FAISS file just to ask "is it compatible?"
    used to dominate retrieval latency.
    """
    p = _index_path(root)
    if not p.exists():
        return None

    try:
        stat = p.stat()
        key = (
            str(p),
            int(stat.st_mtime_ns),
            int(stat.st_size),
            str(expected_model or ""),
            int(expected_dim or 0),
        )
        if key in _COMPAT_CACHE:
            return _COMPAT_CACHE[key]
    except OSError:
        key = None

    index_dim = index_dimension(root)
    if not index_dim:
        return (
            f"The vector index at {p} could not be loaded. "
            "Rebuild it with 'pm update' (or re-run indexing from the UI)."
        )

    stamp = read_stamp(root)
    problem: str | None = None
    if stamp:
        stamp_dim = int(stamp.get("dim") or 0)
        stamp_model = str(stamp.get("model") or "")
        if stamp_dim and index_dim and stamp_dim != index_dim:
            problem = (
                f"Vector index dimension ({index_dim}) does not match its stamp "
                f"({stamp_dim}). The index is corrupt; rebuild it with 'pm update'."
            )
        elif expected_model and stamp_model and stamp_model != expected_model:
            problem = (
                f"Embedding model changed ({stamp_model} → {expected_model}) but the "
                "vector index was not rebuilt. Run 'pm update' (or re-index from the "
                "UI) so semantic search does not silently return wrong results."
            )
        else:
            # Compare against the model's *known* output dimension rather than a
            # possibly stale embed_dim value (which used to reject healthy
            # nomic-768 indexes after a default of 1024).
            expected = int(expected_dim or 0)
            if expected_model:
                try:
                    from palimind.model_capabilities import infer_from_name

                    known = int(infer_from_name(expected_model).embedding_dim or 0)
                    if known:
                        expected = known
                except Exception:
                    pass
            if expected and expected != index_dim:
                problem = (
                    f"Configured embedding dimension ({expected}) does not match the "
                    f"index dimension ({index_dim}). Set embed_dim to match embed_model "
                    "or rebuild the index with 'pm update'."
                )
    elif index_dim:
        problem = (
            "The vector index has no embedding-model stamp (it predates stamping). "
            "Rebuild it with 'pm update' so model/dimension mismatches can be detected."
        )

    if key is not None:
        if len(_COMPAT_CACHE) > 64:
            _COMPAT_CACHE.clear()
        _COMPAT_CACHE[key] = problem
    return problem


def reset(root: Path) -> None:
    """Delete the persisted index and its sidecar metadata.

    Used to recover from an incompatible/corrupt index. Vectors must be
    rebuilt from source afterwards (a full re-index).
    """
    for p in (_index_path(root), _meta_path(root), _removed_path(root), _stamp_path(root)):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    _global_search_cache.pop(str(root), None)


def _save_index(root: Path, index: faiss.Index) -> None:
    path = _index_path(root)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    faiss.write_index(index, str(tmp))
    os.replace(tmp, path)


def _get_cached_search_data(
    root: Path,
) -> tuple[faiss.Index, dict[int, dict[str, Any]], set[int]] | None:
    path_str = str(root)
    if path_str in _global_search_cache:
        cached = _global_search_cache.pop(path_str)
        _global_search_cache[path_str] = cached
        return cached

    if not _index_path(root).exists():
        return None

    meta = _load_meta(root)
    if not meta:
        return None

    try:
        index = _load_index(root)
    except VectorIndexError:
        return None

    removed = _load_removed(root)
    # FAISS indexes are large. Keep a small LRU-ish set so warming or visiting
    # many spaces cannot grow process memory without bound.
    if len(_global_search_cache) >= 4:
        _global_search_cache.pop(next(iter(_global_search_cache)), None)
    _global_search_cache[path_str] = (index, meta, removed)
    return index, meta, removed


class VectorStore:
    """Batched session wrapper around a FAISS HNSW index."""

    def __init__(self, root: Path, quantization: str = "none") -> None:
        self.root = root
        self.quantization = quantization
        self._index: faiss.Index | None = None
        self._meta: dict[int, dict[str, Any]] | None = None
        self._removed: set[int] = set()
        self._dirty = False

    # -- context manager --------------------------------------------------

    def __enter__(self) -> VectorStore:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.commit()

    # -- internal ---------------------------------------------------------

    def _ensure_loaded(self, dim: int | None = None) -> None:
        if self._index is None:
            self._index = _load_index(
                self.root, _DEFAULT_DIM if dim is None else dim, self.quantization
            )
            self._meta = _load_meta(self.root)
            self._removed = _load_removed(self.root)
            # Safety net: never add vectors of one dimension to an index built
            # at another. Indexing resets on a model change, so this only
            # triggers on an out-of-band path (e.g. capture) — fail loudly.
            #
            # Only enforce when the caller actually knows the expected
            # embedding dimension (i.e. at insert time). Deletions must not
            # assume a dimension: the persisted index is authoritative, and
            # assuming the 768 default aborts re-indexing for any model with a
            # different dimension (e.g. bge-m3 = 1024).
            if dim is not None and self._index.ntotal > 0 and self._index.d != dim:
                raise VectorIndexError(
                    f"Index dimension {self._index.d} does not match embedding "
                    f"dimension {dim}; rebuild the index."
                )

    # -- public API -------------------------------------------------------

    def insert(self, data: list[dict]) -> None:
        """Insert vectors into the active session.

        Supports multi-vector: if a dict has a "vectors" key (list of vectors),
        all vectors are stored with the same chunk_db_id. The first vector is
        used for the primary index; additional vectors are stored in a secondary
        index for multi-vector retrieval.
        """
        if not data:
            return

        dim = len(data[0]["vector"])
        self._ensure_loaded(dim)

        if self._index is None or self._meta is None:
            raise RuntimeError("VectorStore failed to initialise")

        # Check if any items have multi-vector data
        has_multi_vector = any("vectors" in d for d in data)

        if has_multi_vector:
            # Multi-vector mode: store primary vector in main index,
            # additional vectors in a secondary index
            primary_vectors = []
            primary_ids = []
            for d in data:
                cid = int(d["chunk_db_id"])
                vectors = d.get("vectors", [d["vector"]])
                primary_vectors.append(vectors[0])
                primary_ids.append(cid)

                # Store all vectors in meta for multi-vector retrieval
                self._meta[cid] = {
                    "file_path": d["file_path"],
                    "chunk_index": d["chunk_index"],
                    "chunk_type": d["chunk_type"],
                    "content": d["content"],
                    "section_title": d.get("section_title", ""),
                    "subsection": d.get("subsection", ""),
                    "main_section": d.get("main_section", ""),
                    "parent_section": d.get("parent_section", ""),
                    "doc_year": d.get("doc_year"),
                    "doc_type": d.get("doc_type", "other"),
                    "entity_name": d.get("entity_name", ""),
                    "media_start_ts": d.get("media_start_ts"),
                    "media_end_ts": d.get("media_end_ts"),
                    "source_id": d.get("source_id", ""),
                    "source_kind": d.get("source_kind", ""),
                    "source_url": d.get("source_url", ""),
                    "source_title": d.get("source_title", ""),
                    "source_site": d.get("source_site", ""),
                    "source_author": d.get("source_author", ""),
                    "source_published_at": d.get("source_published_at", ""),
                    "source_fetched_at": d.get("source_fetched_at"),
                    "vectors": vectors,  # Store all vectors for multi-vector retrieval
                }
                self._removed.discard(cid)

            vectors_array = np.array(primary_vectors, dtype=np.float32)
            ids_array = np.array(primary_ids, dtype=np.int64)
            self._index.add_with_ids(vectors_array, ids_array)
        else:
            # Single-vector mode (original behavior)
            vectors = np.array([d["vector"] for d in data], dtype=np.float32)
            ids = np.array([d["chunk_db_id"] for d in data], dtype=np.int64)
            self._index.add_with_ids(vectors, ids)

            for d in data:
                cid = int(d["chunk_db_id"])
                self._meta[cid] = {
                    "file_path": d["file_path"],
                    "chunk_index": d["chunk_index"],
                    "chunk_type": d["chunk_type"],
                    "content": d["content"],
                    "section_title": d.get("section_title", ""),
                    "subsection": d.get("subsection", ""),
                    "main_section": d.get("main_section", ""),
                    "parent_section": d.get("parent_section", ""),
                    "doc_year": d.get("doc_year"),
                    "doc_type": d.get("doc_type", "other"),
                    "entity_name": d.get("entity_name", ""),
                    "media_start_ts": d.get("media_start_ts"),
                    "media_end_ts": d.get("media_end_ts"),
                    "source_id": d.get("source_id", ""),
                    "source_kind": d.get("source_kind", ""),
                    "source_url": d.get("source_url", ""),
                    "source_title": d.get("source_title", ""),
                    "source_site": d.get("source_site", ""),
                    "source_author": d.get("source_author", ""),
                    "source_published_at": d.get("source_published_at", ""),
                    "source_fetched_at": d.get("source_fetched_at"),
                }
                self._removed.discard(cid)

        self._dirty = True

    def delete_file(self, file_path: str) -> None:
        """Remove all vectors matching *file_path*."""
        if not _index_path(self.root).exists() and self._index is None:
            return

        self._ensure_loaded()

        if self._index is None or self._meta is None:
            return

        ids_to_remove = [cid for cid, m in self._meta.items() if m["file_path"] == file_path]
        if not ids_to_remove:
            return

        for cid in ids_to_remove:
            self._removed.add(cid)
            del self._meta[cid]
        self._dirty = True

    def commit(self) -> None:
        """Persist all pending changes to disk."""
        if self._dirty:
            if self._index is not None:
                # Rebuild index if too many removals have accumulated
                total_vectors = self._index.ntotal
                if total_vectors > 0 and len(self._removed) > _REBUILD_THRESHOLD * total_vectors:
                    self._rebuild_index()
                _save_index(self.root, self._index)
            if self._meta is not None:
                _save_meta(self.root, self._meta)
            if self._removed or _removed_path(self.root).exists():
                # Also rewrite when a rebuild just emptied the set, so a stale
                # removed-list on disk cannot hide re-used ids later.
                _save_removed(self.root, self._removed)

            # Invalidate cache
            path_str = str(self.root)
            if path_str in _global_search_cache:
                del _global_search_cache[path_str]

            self._dirty = False

    def _rebuild_index(self) -> None:
        """Rebuild the FAISS index without removed vectors."""
        if self._index is None or self._meta is None:
            return

        # Collect all non-removed vectors
        keep_ids = [cid for cid in self._meta.keys() if cid not in self._removed]
        if not keep_ids:
            # Everything was removed — create a fresh empty index
            dim = self._index.d
            self._index = _create_index(dim, self.quantization)
            self._removed.clear()
            return

        # ``IndexIDMap`` does not support ``reconstruct(external_id)`` (it
        # raises), so read every stored vector from the wrapped index by its
        # *internal* position and map it back through ``id_map``. The old code
        # caught that exception per id and ended up rebuilding an EMPTY index,
        # silently wiping all semantic search after enough deletions.
        keep = set(keep_ids)
        ntotal = int(self._index.ntotal)
        index_map: Any = self._index
        ext_ids = faiss.vector_to_array(index_map.id_map) if ntotal else np.array([])
        all_vecs = index_map.index.reconstruct_n(0, ntotal) if ntotal else None
        latest: dict[int, int] = {}
        for pos, ext in enumerate(ext_ids):
            cid = int(ext)
            if cid in keep:
                latest[cid] = pos  # last write wins for re-inserted ids
        vectors_list = [all_vecs[pos] for pos in latest.values()] if all_vecs is not None else []
        ids_list = list(latest.keys())

        if not vectors_list:
            dim = self._index.d
            self._index = _create_index(dim, self.quantization)
            self._removed.clear()
            return

        # Create new index and re-add vectors
        dim = self._index.d
        new_index = _create_index(dim, self.quantization)
        vectors_array = np.array(vectors_list, dtype=np.float32)
        ids_array = np.array(ids_list, dtype=np.int64)
        new_index.add_with_ids(vectors_array, ids_array)

        self._index = new_index
        self._removed.clear()


def index_dimension(root: Path) -> int | None:
    """Return the persisted index dimension, or None when no index is readable.

    Uses the same process cache as search so callers do not re-read a large
    FAISS file just to ask "how wide are these vectors?".
    """
    if not _index_path(root).exists():
        return None
    cached = _get_cached_search_data(root)
    if cached:
        return int(getattr(cached[0], "d", 0) or 0) or None
    try:
        return int(getattr(faiss.read_index(str(_index_path(root))), "d", 0) or 0) or None
    except Exception:
        return None


def get_vectors(root: Path, chunk_ids: set[int] | list[int]) -> dict[int, list[float]]:
    """Return the stored embedding for each requested chunk id.

    Used by MMR diversity selection so it does not have to re-embed chunks or
    load the (potentially huge) JSON embedding cache at query time.
    """
    cached = _get_cached_search_data(root)
    if not cached or not chunk_ids:
        return {}
    index, _meta, _removed = cached
    wanted = {int(cid) for cid in chunk_ids}
    ntotal = int(getattr(index, "ntotal", 0) or 0)
    if not ntotal:
        return {}
    try:
        ext_ids = faiss.vector_to_array(index.id_map)  # type: ignore[attr-defined]
    except Exception:
        return {}
    # Vectorised membership keeps this O(n) in C rather than a Python loop over
    # every stored id, which matters for large indexes.
    wanted_arr = np.fromiter(wanted, dtype=np.int64, count=len(wanted))
    mask = np.isin(ext_ids, wanted_arr)
    positions = {int(ext_ids[pos]): int(pos) for pos in np.nonzero(mask)[0]}
    if not positions:
        return {}
    vectors: dict[int, list[float]] = {}
    for cid, pos in positions.items():
        try:
            # IndexIDMap cannot reconstruct by external id; the wrapped index
            # reconstructs by internal position.
            vec = index.index.reconstruct(int(pos))  # type: ignore[attr-defined]
            vectors[cid] = np.asarray(vec, dtype="float32").tolist()
        except Exception:
            continue
    return vectors


def search(
    root: Path, query_vector: list[float], limit: int = 5, candidate_ids: set[int] | None = None
) -> list[dict]:
    """Return up to *limit* results closest to *query_vector*.

    When *candidate_ids* filtering is active, starts with a cheap over-fetch
    (k = limit * 10) and only escalates to scanning the whole index if that
    doesn't yield enough matching candidates.
    """
    cached = _get_cached_search_data(root)
    if not cached:
        return []

    index, meta, removed = cached

    def _run(k: int) -> list[dict]:
        query = np.array(query_vector, dtype=np.float32).reshape(1, -1)
        if int(getattr(index, "d", 0) or 0) != query.shape[1]:
            raise VectorIndexError(
                f"Embedding dimension mismatch: query has {query.shape[1]} dimensions "
                f"but the vector index has {index.d}. Rebuild the index with 'pm update' "
                "or use the embedding model it was built with."
            )
        # Over-fetch to account for removed IDs
        over_fetch = min(k + len(removed) + 10, index.ntotal) if removed else k
        over_fetch = min(over_fetch, index.ntotal)
        if over_fetch <= 0:
            return []

        _scores, ext_ids = index.search(query, k=over_fetch)
        results = []
        for ext_id in ext_ids[0]:
            cid = int(ext_id)
            if cid in removed:
                continue
            if candidate_ids is not None and cid not in candidate_ids:
                continue
            if cid in meta:
                item = dict(meta[cid])
                item["chunk_db_id"] = cid
                results.append(item)
                if len(results) >= limit:
                    break
        return results

    if candidate_ids is None:
        return _run(min(limit, len(meta)))

    # Filtered search: escalate only when needed
    total_indexed = len(meta)
    k = min(limit * 10, total_indexed)
    results = _run(k)
    if len(results) < limit and k < total_indexed:
        results = _run(total_indexed)
    return results
