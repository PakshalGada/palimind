"""Per-provider accounts.

Accounts are metadata in ``~/.palimind/provider_accounts.json``; the secret is
a separate ``0600`` file.  A context variable carries the selected account to a
provider adapter for the duration of one async run, so two agents can use
different endpoints or keys without mutating process environment.
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_lock = threading.RLock()
_current: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "palimind_provider_account", default=None
)
_PROVIDERS = {
    "ollama",
    "opencode",
    "openai",
    "anthropic",
    "claude",
    "codex",
    "acp",
    "gemini",
    "grok",
    "cursor",
    "cline",
}


def _home() -> Path:
    return Path(os.environ.get("PALIMIND_HOME", str(Path.home() / ".palimind"))).expanduser()


def _meta_path() -> Path:
    return _home() / "provider_accounts.json"


def _key_path(account_id: str) -> Path:
    return _home() / "provider_accounts" / f"{account_id}.key"


def _config_dir(account_id: str) -> Path:
    return _home() / "provider_accounts" / str(account_id) / "config"


def _ensure_config_dir(account_id: str) -> str:
    path = _config_dir(account_id)
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return str(path)


def _read() -> list[dict[str, Any]]:
    path = _meta_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [dict(item) for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _write(items: list[dict[str, Any]]) -> None:
    home = _home()
    home.mkdir(parents=True, exist_ok=True)
    path = _meta_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in ("api_key", "key_file")}


def list_accounts(provider: str = "") -> list[dict[str, Any]]:
    wanted = str(provider or "").strip().lower()
    with _lock:
        items = _read()
    return [_public(item) for item in items if not wanted or item.get("provider") == wanted]


def get_account(account_id: str) -> dict[str, Any] | None:
    with _lock:
        for item in _read():
            if item.get("id") == str(account_id):
                return _public(item)
    return None


def create_account(
    provider: str,
    label: str,
    *,
    base_url: str = "",
    api_key: str = "",
    default_model: str = "",
    models: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    pid = str(provider or "").strip().lower()
    if pid not in _PROVIDERS:
        raise ValueError(f"unknown provider: {provider}")
    name = str(label or "").strip()
    if not name:
        raise ValueError("account label is required")
    account_id = f"acct_{uuid.uuid4().hex[:16]}"
    secret = str(api_key or "").strip()
    if secret:
        path = _key_path(account_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secret, "utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    item = {
        "id": account_id,
        "provider": pid,
        "label": name,
        "base_url": str(base_url or "").strip().rstrip("/"),
        "default_model": str(default_model or "").strip(),
        "models": [str(model) for model in (models or []) if str(model).strip()],
        "config_dir": _ensure_config_dir(account_id),
        "env": {str(key): str(value) for key, value in (env or {}).items()},
        "has_key": bool(secret),
        "key_last4": secret[-4:] if secret else "",
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    with _lock:
        items = _read()
        items.append(item)
        _write(items)
    return _public(item)


def update_account(account_id: str, **fields: Any) -> dict[str, Any] | None:
    with _lock:
        items = _read()
        for index, item in enumerate(items):
            if item.get("id") != str(account_id):
                continue
            for key in ("label", "base_url", "default_model"):
                if key in fields and fields[key] is not None:
                    item[key] = str(fields[key]).strip()
            if fields.get("api_key") is not None:
                secret = str(fields.get("api_key") or "").strip()
                path = _key_path(account_id)
                if secret:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(secret, "utf-8")
                    try:
                        os.chmod(path, 0o600)
                    except OSError:
                        pass
                elif path.exists():
                    path.unlink(missing_ok=True)
                item["has_key"] = bool(secret)
                item["key_last4"] = secret[-4:] if secret else ""
            if isinstance(fields.get("models"), list):
                item["models"] = [str(model) for model in fields["models"] if str(model).strip()]
            if isinstance(fields.get("env"), dict):
                item["env"] = {
                    str(key): str(value) for key, value in fields["env"].items()
                }
            item["updated_at"] = time.time()
            items[index] = item
            _write(items)
            return _public(item)
    return None


def delete_account(account_id: str) -> bool:
    with _lock:
        items = _read()
        remaining = [item for item in items if item.get("id") != str(account_id)]
        if len(remaining) == len(items):
            return False
        _write(remaining)
    _key_path(account_id).unlink(missing_ok=True)
    import shutil

    shutil.rmtree(_config_dir(account_id).parent, ignore_errors=True)
    return True


def secret_for(account_id: str) -> str:
    path = _key_path(str(account_id))
    try:
        return path.read_text("utf-8").strip()
    except OSError:
        return ""


def activate(account: dict[str, Any] | None) -> contextvars.Token:
    """Make an account current for the caller's async context."""
    if account is None:
        return _current.set(None)
    payload = dict(account)
    payload["api_key"] = secret_for(str(account.get("id") or ""))
    return _current.set(payload)


def reset(token: contextvars.Token) -> None:
    try:
        _current.reset(token)
    except ValueError:
        _current.set(None)


def account_env(account: dict[str, Any] | None) -> dict[str, str]:
    """Environment a CLI provider should receive for one account.

    Codex and Claude Code honour dedicated config-directory variables; the
    generic ACP family honours XDG_CONFIG_HOME.  Other adapters simply receive
    the account marker and any explicit env the user configured.
    """
    if not account:
        return {}
    account_id = str(account.get("id") or "")
    config_dir = str(account.get("config_dir") or _ensure_config_dir(account_id))
    provider = str(account.get("provider") or "").lower()
    env: dict[str, str] = {
        "PALIMIND_PROVIDER_ACCOUNT": account_id,
        "PALIMIND_PROVIDER_CONFIG_DIR": config_dir,
    }
    if provider == "codex":
        env["CODEX_HOME"] = config_dir
    elif provider in ("claude", "anthropic"):
        env["CLAUDE_CONFIG_DIR"] = config_dir
    elif provider in ("acp", "gemini", "grok", "cursor", "cline"):
        env["XDG_CONFIG_HOME"] = config_dir
    env.update({str(key): str(value) for key, value in (account.get("env") or {}).items()})
    return env


def configure_client(client: Any, account: dict[str, Any] | None) -> Any:
    """Apply an account's isolated config directory and environment to a client."""
    if client is None or not account:
        return client
    env = account_env(account)
    if env:
        current = getattr(client, "env", None)
        if isinstance(current, dict):
            current.update(env)
        else:
            try:
                client.env = dict(env)
            except Exception:  # noqa: BLE001 - some adapters are frozen
                pass
    config_dir = str(account.get("config_dir") or "")
    if config_dir and hasattr(client, "config_dir"):
        try:
            client.config_dir = config_dir
        except Exception:  # noqa: BLE001
            pass
    return client


def current_account() -> dict[str, Any] | None:
    return _current.get()


def account_value(key: str, default: str = "") -> str:
    account = _current.get()
    if not account:
        return default
    value = account.get(key)
    return str(value or default)


__all__ = [
    "account_env",
    "account_value",
    "activate",
    "configure_client",
    "current_account",
    "create_account",
    "delete_account",
    "get_account",
    "list_accounts",
    "reset",
    "secret_for",
    "update_account",
]
