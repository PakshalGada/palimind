"""Runtime helpers shared by the API composition root and route modules.

These functions touch process-wide state (the active field, the file watcher,
indexing) and the global event hub. Route modules reach the state through
``api_server`` (lazily, at call time) so tests and callers can keep
monkeypatching ``palimind.api_server``.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from palimind.api import (
    IndexNotFoundError,
    initialize_index,
    require_index,
    update_index,
)
from palimind.events import hub as event_hub


def _server() -> Any:
    from palimind import api_server as server

    return server


async def broadcast_event(data: dict):
    """Persist a global event and push it to live subscribers.

    Persisting before fan-out is what makes ``Last-Event-ID`` replay reliable:
    a client that missed the live push can reconnect and catch up.
    """
    await event_hub.publish("global", data)


async def background_index_field(path: Path):
    server = _server()
    state = server.state
    state.is_indexing = True
    state.indexing_status = f"Indexing [{path.name}]..."
    await server.broadcast_event({"type": "indexing_start", "message": state.indexing_status})

    try:
        # Require or initialize index
        try:
            await asyncio.to_thread(require_index, path)
        except IndexNotFoundError:
            await asyncio.to_thread(initialize_index, path)

        await asyncio.to_thread(update_index, path)
        update_watcher(path)
    except Exception as e:
        print(f"Failed to index [{path.name}]: {e!r}")
        state.is_indexing = False
        state.indexing_status = ""
        await server.broadcast_event(
            {"type": "indexing_error", "message": f"Failed to index [{path.name}]: {e}"}
        )
        return

    # Indexing (crawl + parse + embed) is done — clear the UI state now. The
    # knowledge-graph build is a separate, optional LLM pass and must NOT hold
    # the "indexing" spinner: it was the main reason a 2-file folder felt slow.
    state.is_indexing = False
    state.indexing_status = ""
    await server.broadcast_event(
        {"type": "indexing_complete", "message": f"[{path.name}] indexed successfully!"}
    )
    await server.broadcast_event({"type": "sync", "message": f"[{path.name}] Context Updated"})

    try:
        from palimind.config import load_config

        cfg = load_config(path)
        if cfg.get("build_graph", True):
            ollama_url = cfg.get("ollama_base_url", "http://localhost:11434")
            light = cfg.get("light_model") or ""
            from palimind.document.graph import build_doc_graph_incremental

            await asyncio.to_thread(build_doc_graph_incremental, path, ollama_url, light)
            await server.broadcast_event(
                {"type": "graph_ready", "message": f"[{path.name}] knowledge graph ready"}
            )
    except Exception as e:
        print(f"Background graph build failed: {e}")


def handle_watcher_change(root: Path, changed_path: str = ""):
    print(f"Watcher: detected file changes in {root}.")
    # Auto-reindex is opt-in via config 'auto_reindex' (default off). A full
    # field reindex does CPU-heavy work (OCR, table extraction, embeddings)
    # that starves the async event loop and wedges the server — so by default
    # the watcher only fires watcher-mode agents and leaves indexing to manual
    # Sync. When enabled, it is single-flight: events during a running
    # reindex are skipped because update_index crawls the whole field anyway.
    server = _server()
    state = server.state
    from palimind.config import load_config
    from palimind.storage.db import INDEX_WRITE_LOCK

    cfg = load_config(root)
    if cfg.get("auto_reindex", False) and not INDEX_WRITE_LOCK.locked():
        try:
            result = update_index(root)
            print("Watcher: index updated successfully.")

            # Keep the knowledge graph in sync with the changed files.
            try:
                from palimind.document.graph import build_doc_graph_incremental

                build_doc_graph_incremental(
                    root, cfg.get("ollama_base_url", "http://localhost:11434")
                )
            except Exception as e:
                print(f"Watcher: incremental graph update failed: {e}")

            if state.loop:
                asyncio.run_coroutine_threadsafe(
                    server.broadcast_event(
                        {
                            "type": "sync",
                            "message": f"[{root.name}] Context Updated",
                            "indexed": result.indexed_files,
                            "deleted": result.deleted_files,
                        }
                    ),
                    state.loop,
                )
        except Exception as e:
            print(f"Watcher: index update failed: {e}")

    # Fire watcher-mode agents whose glob matches the changed file.
    try:
        from palimind.agents.scheduler import check_watcher_triggers

        check_watcher_triggers(root, changed_path)
    except Exception as e:
        print(f"Watcher: trigger dispatch failed: {e}")


def update_watcher(path: Path | None):
    """Start (or restart) the file watcher for the active field."""
    state = _server().state
    if state.watcher:
        try:
            state.watcher.stop()
        except Exception:
            pass
        state.watcher = None
    if path is None:
        return
    from palimind.core.watcher import FieldWatcher

    try:
        watcher = FieldWatcher(path, handle_watcher_change)
        watcher.start()
        state.watcher = watcher
        print(f"Watcher: watching {path}")
    except Exception as e:
        print(f"Watcher: failed to start for {path}: {e}")


def _on_field_changed(field: Path | None) -> None:
    """Repoint the agent registry at the active field (no-op before startup)."""
    try:
        import asyncio as _aio

        from palimind.agents.registry import set_registry_field

        if _aio.get_running_loop() is not None:
            set_registry_field(field)
    except RuntimeError:
        pass


def _fetch_ollama_models_blocking(ollama_url: str) -> list[dict]:
    """Fetch available models from Ollama. Tries configured URL, then localhost fallback."""

    def _try_fetch(url: str) -> list[dict] | None:
        """Returns parsed model list or None on any failure."""
        try:
            req = urllib.request.Request(url, method="GET")
            req.add_header("User-Agent", "Palimind/2.0")
            req.add_header("bypass-tunnel-reminder", "lol")  # localtunnel bypass
            with urllib.request.urlopen(req, timeout=8) as resp:
                # localtunnel sometimes returns an HTML warning page
                ctype = resp.headers.get("Content-Type", "")
                if "html" in ctype:
                    return None  # not JSON — tunnel warning page
                data = json.loads(resp.read().decode("utf-8"))
                models = []
                for m in data.get("models", []):
                    name = m.get("name", "")
                    size_bytes = m.get("size", 0)
                    size_gb = round(size_bytes / (1024**3), 1) if size_bytes else 0
                    models.append(
                        {
                            "model_id": name,
                            "display_name": name,
                            "family": m.get("details", {}).get("family", ""),
                            "parameter_size": m.get("details", {}).get("parameter_size", ""),
                            "size_gb": size_gb,
                            "provider": "ollama",
                        }
                    )
                return models
        except Exception as e:
            print(f"[Models] fetch failed ({url}): {e}")
            return None

    base = ollama_url.rstrip("/")
    configured_result = _try_fetch(f"{base}/api/tags")
    if configured_result is not None:
        return configured_result

    # Fallback: try local Ollama if configured URL failed
    if "localhost" not in base and "127.0.0.1" not in base:
        local_result = _try_fetch("http://localhost:11434/api/tags")
        if local_result is not None:
            return local_result

    return []
