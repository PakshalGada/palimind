"""OpenCode model routing for the main API server.

Palimind's chat stack speaks the Ollama wire format to ``ollama_url``. The
OpenCode proxy (``palimind.opencode_proxy``, port 11435) exposes OpenCode Zen
models on that same wire format, so the app can use cloud models without
touching the LLM call sites.

This module:
  - lazily starts the proxy as a sidecar when an OpenCode API key exists,
  - lists OpenCode models (Ollama-style entries with provider "opencode"),
  - resolves whether a given model id must be served by the proxy.

All HTTP here is blocking (``urllib``) and guarded by a lock so it can be
called from both async handlers and sync worker threads without tripping
over a running event loop.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

PROXY_URL = os.environ.get("OPENCODE_PROXY_URL", "http://127.0.0.1:11435").rstrip("/")
OPENCODE_BASE_URL = os.environ.get("OPENCODE_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip("/")


def _proxy_headers() -> dict[str, str]:
    try:
        from palimind.security.tokens import get_proxy_token

        return {"Authorization": f"Bearer {get_proxy_token()}"}
    except Exception:
        return {}


def _bare_proxy_url() -> str:
    """PROXY_URL without embedded credentials (for urllib/health checks)."""
    if "@" not in PROXY_URL:
        return PROXY_URL
    scheme, _, rest = PROXY_URL.partition("://")
    return f"{scheme}://{rest.split('@', 1)[1]}"


_REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_models_cache: list[dict] | None = None
_models_cache_at = 0.0
# The OpenCode catalogue changes rarely; re-read it once a day (and whenever a
# key appears or the cache is explicitly reset). The UI picker also caches for
# a day, so this keeps both sides on the same cadence.
_MODELS_TTL = 24 * 60 * 60.0
_cache_lock = threading.Lock()
# The proxy process this backend spawned (None until first spawn). Tracked so
# a proxy that died is respawned instead of being given up on forever.
_proxy_proc: subprocess.Popen | None = None
_proxy_lock = threading.Lock()
_proxy_last_spawn = float("-inf")
# Minimum seconds between spawn attempts, so a proxy that crashes on startup
# is not respawned on every call.
_PROXY_RESPAWN_INTERVAL = 10.0

# Cache of `/api/tags` model ids per base URL, so the availability check that
# backs :func:`resolve_model` does not add an HTTP round-trip to every chat
# request. The model set changes only when something is pulled/removed.
_ollama_ids_cache: dict[str, tuple[float, set[str]]] = {}
_OLLAMA_IDS_TTL = 30.0


def _proxy_alive() -> bool:
    """Return True if the OpenCode proxy is reachable on its port."""
    try:
        req = urllib.request.Request(f"{_bare_proxy_url()}/health", method="GET")
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def _key_configured() -> bool:
    try:
        from palimind.opencode.auth import get_key

        return bool(get_key("opencode"))
    except Exception:
        return False


def ensure_proxy() -> bool:
    """Start the OpenCode proxy sidecar if a key exists and it is not running.

    Non-fatal: returns True when the proxy is (now) reachable. A missing key
    or a failed spawn simply returns False.
    """
    global _proxy_proc, _proxy_last_spawn
    if _proxy_alive():
        return True
    if not _key_configured():
        return False
    with _proxy_lock:
        if _proxy_proc is not None and _proxy_proc.poll() is None:
            # Our proxy is still running (likely still starting up).
            return False
        if time.monotonic() - _proxy_last_spawn < _PROXY_RESPAWN_INTERVAL:
            return False
        if _proxy_proc is not None:
            print(f"[opencode] proxy exited (code {_proxy_proc.returncode}); respawning")
        _proxy_proc = None
        _proxy_last_spawn = time.monotonic()
        try:
            with open(str(_REPO_ROOT / ".opencode-proxy.log"), "ab") as log:
                _proxy_proc = subprocess.Popen(
                    [sys.executable, "-m", "palimind.opencode_proxy"],
                    cwd=str(_REPO_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except Exception as e:
            print(f"[opencode] failed to start proxy: {e}")
    return False


def _get_json(url: str, headers: dict | None = None, timeout: int = 8) -> dict | None:
    from palimind.opencode.session import SESSION_HEADER, opencode_session_id

    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "Palimind/2.0")
    req.add_header(SESSION_HEADER, opencode_session_id())
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            if "html" in ctype:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"[opencode] GET failed ({url}): {e}")
        return None


def _from_ollama_tags(data: dict) -> list[dict]:
    out = []
    for m in data.get("models", []):
        mid = m.get("model") or m.get("name", "")
        if not mid:
            continue
        out.append(
            {
                "model_id": mid,
                "display_name": mid,
                "family": "",
                "parameter_size": "",
                "size_gb": 0,
                "provider": "opencode",
            }
        )
    return out


def _fetch_sync() -> list[dict]:
    """Blocking fetch of OpenCode models (proxy first, then direct Zen)."""
    models: list[dict] = []
    if ensure_proxy():
        data = _get_json(f"{_bare_proxy_url()}/api/tags", headers=_proxy_headers())
        if data:
            models = _from_ollama_tags(data)

    if not models:
        from palimind.opencode.auth import get_key

        key = get_key("opencode")
        if key:
            data = _get_json(
                f"{OPENCODE_BASE_URL}/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            if data:
                models = [
                    {
                        "model_id": m.get("id", ""),
                        "display_name": m.get("id", ""),
                        "family": "",
                        "parameter_size": "",
                        "size_gb": 0,
                        "provider": "opencode",
                    }
                    for m in data.get("data", [])
                    if m.get("id")
                ]
    return models


def list_opencode_models() -> list[dict]:
    """Return OpenCode models as Ollama-style entries (provider 'opencode').

    Cached for a day. An empty result is retried on the next call while a key
    is configured, so a wallet that was just funded does not wait 24 hours.
    """
    global _models_cache, _models_cache_at
    with _cache_lock:
        stale = _models_cache is None or (time.monotonic() - _models_cache_at) >= _MODELS_TTL
        if stale or (_models_cache == [] and _key_configured()):
            _models_cache = _fetch_sync()
            _models_cache_at = time.monotonic()
        return list(_models_cache)


def opencode_model_ids() -> set[str]:
    return {m["model_id"] for m in list_opencode_models()}


def reset_cache() -> None:
    global _models_cache, _models_cache_at
    with _cache_lock:
        _models_cache = None
        _models_cache_at = 0.0
        _ollama_ids_cache.clear()


def resolve_model_url(model_id: str, default_ollama_url: str) -> str:
    """Return the backend URL that can serve *model_id*.

    OpenCode model ids are routed to the proxy; everything else stays on the
    configured Ollama instance.
    """
    if model_id and model_id in opencode_model_ids():
        return PROXY_URL
    return default_ollama_url


def resolve_model(
    model_id: str,
    default_ollama_url: str,
    *,
    fallback_model: str = "",
) -> tuple[str, str, str]:
    """Resolve *model_id* to a served model and its backend URL.

    Returns ``(model_id, base_url, note)``. OpenCode ids route to the proxy.
    When *model_id* is not served by the configured Ollama instance, fall back
    to *fallback_model* (typically the field's ``chat_model``) or the first
    installed model, and describe the switch in *note*. If availability cannot
    be determined the requested model is returned unchanged (empty note), so
    behavior is identical to :func:`resolve_model_url` when the check fails.
    """
    requested = (model_id or "").strip()
    fallback = (fallback_model or "").strip()
    if not requested:
        requested = fallback or "llama3"

    if requested in opencode_model_ids():
        return requested, PROXY_URL, ""

    try:
        local_ids = fetch_ollama_model_ids(default_ollama_url)
    except Exception as e:  # availability check is best-effort
        print(f"[opencode] model availability check failed: {e}")
        return requested, default_ollama_url, ""

    if not local_ids or requested in local_ids:
        return requested, default_ollama_url, ""

    if fallback and fallback != requested and fallback in local_ids:
        return (
            fallback,
            default_ollama_url,
            f"Model '{requested}' is not installed; using field default '{fallback}'.",
        )

    first = sorted(local_ids)[0]
    return (
        first,
        default_ollama_url,
        f"Model '{requested}' is not installed; using '{first}' instead.",
    )


def fetch_ollama_model_ids(ollama_url: str, timeout: int = 8) -> set[str]:
    """Return the model ids served by an Ollama-compatible endpoint.

    Tries the configured URL first, then falls back to the local Ollama
    instance (``http://localhost:11434``) when the configured URL is remote
    or unreachable.
    """
    base = (ollama_url or "http://localhost:11434").rstrip("/")
    now = time.monotonic()
    cached = _ollama_ids_cache.get(base)
    if cached is not None and now - cached[0] < _OLLAMA_IDS_TTL:
        return set(cached[1])

    candidates = [base]
    if "localhost" not in base and "127.0.0.1" not in base:
        candidates.append("http://localhost:11434")

    ids: set[str] = set()
    for url in candidates:
        data = _get_json(f"{url}/api/tags", timeout=timeout)
        if not data:
            continue
        for m in data.get("models", []) or []:
            mid = m.get("name") or m.get("model", "")
            if mid:
                ids.add(mid)
        if ids:
            break
    _ollama_ids_cache[base] = (now, set(ids))
    return ids


def available_model_ids(ollama_url: str) -> set[str]:
    """Every model id the app can serve: local Ollama + OpenCode proxy."""
    return fetch_ollama_model_ids(ollama_url) | opencode_model_ids()
