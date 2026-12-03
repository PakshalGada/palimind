"""Setup status and persisted settings (OpenCode key, voice/STT)."""

from __future__ import annotations

import json
import os as _os
from typing import Any

import httpx
from fastapi import APIRouter, Request

router = APIRouter(tags=["settings"])


def _server() -> Any:
    from palimind import api_server as server

    return server


@router.get("/api/setup/status")
async def setup_status_endpoint():
    """Active first-run model downloads / loads, for the UI progress banner."""
    from palimind import setup_status

    return {"tasks": setup_status.snapshot()}


# -- Settings: OpenCode API Key --

# Same upstream as palimind.opencode_proxy; env override kept in sync.
_OPENCODE_BASE_URL = _os.environ.get("OPENCODE_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip(
    "/"
)

# Optional model used for the fallback completion probe. The primary check is
# the credential-scoped ``GET /models`` call: validating a key must not depend
# on any particular model remaining available (OpenCode retires free models
# regularly, which previously made valid keys fail with
# "400 Model is unavailable").
_OPENCODE_KEY_PROBE_MODEL = _os.environ.get("OPENCODE_KEY_PROBE_MODEL", "").strip()


async def _probe_opencode_key(key: str) -> tuple[bool, str]:
    """Verify *key* against OpenCode Zen without depending on a specific model.

    The credential is checked with ``GET /models`` (401/403 means rejected).
    If that endpoint is unavailable, fall back to a 1-token completion. A
    completion that fails only because the probe model is unavailable is
    treated as "the credential authenticated", not as a bad key.

    Returns ``(ok, reason)`` where ``reason`` is a short, user-facing
    explanation. Distinguishes an upstream 401 ("rejected") from transport
    problems ("could not reach") so the UI does not claim a key is invalid
    when the real problem is the network.
    """
    from palimind.opencode.session import SESSION_HEADER, opencode_session_id

    server = _server()
    base_url = server._OPENCODE_BASE_URL
    headers = {
        "Authorization": f"Bearer {key}",
        SESSION_HEADER: opencode_session_id(),
    }
    timeout = httpx.Timeout(connect=15.0, read=30.0, write=15.0, pool=15.0)
    models_status: int | None = None
    model_ids: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            models_resp = await client.get(f"{base_url}/models", headers=headers)
            models_status = models_resp.status_code
            if models_resp.status_code in (401, 403):
                return False, "OpenCode rejected this key (401 Unauthorized)."
            if models_resp.status_code == 200:
                try:
                    body = models_resp.json()
                    model_ids = [
                        str(m.get("id"))
                        for m in (body.get("data") or [])
                        if isinstance(m, dict) and m.get("id")
                    ]
                except Exception:
                    model_ids = []
                # A 200 from this credential-scoped endpoint is sufficient proof.
                return True, ""

            # Some deployments expose chat but not /models. Probe with a model
            # that is actually listed, or the configured fallback.
            probe_model = server._OPENCODE_KEY_PROBE_MODEL
            if not probe_model and model_ids:
                probe_model = model_ids[0]
            if probe_model:
                payload = {
                    "model": probe_model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                }
                resp = await client.post(
                    f"{base_url}/chat/completions", json=payload, headers=headers
                )
                if resp.status_code in (401, 403):
                    return False, "OpenCode rejected this key (401 Unauthorized)."
                if resp.status_code < 400:
                    return True, ""
                detail = ""
                try:
                    detail = (resp.json().get("error") or {}).get("message", "")
                except Exception:
                    pass
                # Auth succeeded but the probe model is retired/unavailable.
                if resp.status_code == 400 and "model" in detail.lower():
                    return True, ""
                suffix = f": {detail}" if detail else ""
                return False, f"OpenCode returned HTTP {resp.status_code}{suffix}"
    except Exception:
        return False, "Could not reach OpenCode — check your network connection."

    if models_status is not None and models_status >= 400:
        return False, f"OpenCode returned HTTP {models_status} while checking the key."
    return True, ""


@router.get("/api/settings/opencode-key")
async def get_opencode_key():
    """Report whether an OpenCode API key is stored globally.

    Never returns the raw key — only a masked preview fragment. A broken
    global auth store (unreadable file, invalid/non-object JSON) is reported
    via ``error`` instead of surfacing as a 500.
    """
    from palimind.opencode.auth import get_key, masked_preview

    try:
        key = get_key()
    except (OSError, ValueError):
        return {"configured": False, "masked": None, "error": "Failed to read API key"}
    if not key:
        return {"configured": False, "masked": None}
    return {"configured": True, "masked": masked_preview(key)}


@router.post("/api/settings/opencode-key")
async def save_opencode_key(req: Request):
    """Validate an OpenCode Zen API key against upstream, then store it globally."""
    from palimind.opencode.auth import set_key

    data = await req.json()
    key = str(data.get("key") or "").strip()
    if len(key) < 10:
        return {"error": "Invalid API key: must be at least 10 characters"}
    # Reject obvious non-credentials early. Keys are opaque tokens, but real
    # ones never contain whitespace or sentence punctuation; catching this here
    # avoids a pointless round-trip and gives a clearer message than a 401.
    if any(c.isspace() for c in key):
        return {"error": "That does not look like an API key — it contains spaces."}

    ok, reason = await _probe_opencode_key(key)
    if not ok:
        return {"error": reason}

    try:
        set_key(key)
    except (ValueError, OSError) as e:
        return {"error": f"Key is valid but could not be saved: {e}"}

    # Drop any model list cached while the key was missing/invalid so the new
    # key takes effect on the very next request.
    try:
        from palimind.opencode.router import reset_cache

        reset_cache()
    except Exception:
        pass
    return {"status": "success"}


@router.delete("/api/settings/opencode-key")
async def delete_opencode_key():
    """Remove the stored OpenCode API key from the global auth file."""
    from palimind.opencode.auth import remove_key

    try:
        remove_key()
    except (ValueError, OSError):
        return {"error": "Failed to remove API key"}
    try:
        from palimind.opencode.router import reset_cache

        reset_cache()
    except Exception:
        pass
    return {"status": "success"}


# -- Settings: Voice / Speech-to-text --

VOICE_STT_OPTIONS = [
    {
        "id": "tiny.en",
        "label": "Tiny (English)",
        "size_mb": 75,
        "note": "Fastest, least accurate",
    },
    {
        "id": "base.en",
        "label": "Base (English)",
        "size_mb": 145,
        "note": "Recommended default for CPU",
    },
    {
        "id": "small.en",
        "label": "Small (English)",
        "size_mb": 480,
        "note": "More accurate, slower on CPU",
    },
    {
        "id": "distil-small.en",
        "label": "Distil Small (English)",
        "size_mb": 330,
        "note": "Fast and accurate (English)",
    },
    {
        "id": "small",
        "label": "Small (multilingual)",
        "size_mb": 480,
        "note": "For non-English dictation",
    },
    {
        "id": "medium",
        "label": "Medium (multilingual)",
        "size_mb": 1500,
        "note": "Slower on CPU",
    },
    {
        "id": "large-v3",
        "label": "Large v3 (multilingual)",
        "size_mb": 3100,
        "note": "Best accuracy; needs a GPU",
    },
]


@router.get("/api/settings/voice")
async def get_voice_settings():
    """Return the configured microphone STT model and the selectable options."""
    from palimind.audio.stt import resolve_model_name

    return {"stt_whisper_model": resolve_model_name(), "options": VOICE_STT_OPTIONS}


@router.patch("/api/settings/voice")
async def update_voice_settings(req: Request):
    """Persist the microphone STT model to the global config."""
    server = _server()
    data = await req.json()
    model = str(data.get("stt_whisper_model", "")).strip()
    if not model:
        return {"error": "stt_whisper_model is required"}
    try:
        global_data: dict = {}
        if server.GLOBAL_CONFIG_PATH.exists():
            global_data = json.loads(server.GLOBAL_CONFIG_PATH.read_text("utf-8"))
        global_data["stt_whisper_model"] = model
        server._write_global_config(global_data)
    except Exception:
        return {"error": "Failed to update voice settings"}
    return {"status": "success", "stt_whisper_model": model}
