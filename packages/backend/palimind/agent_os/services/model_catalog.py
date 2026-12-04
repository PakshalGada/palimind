"""Merged provider/model catalog for Agent OS v2."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.engine.provider import get_provider, provider_status
from palimind.agents.providers import accounts


def _account_rows(provider: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for account in accounts.list_accounts(provider):
        provider_id = str(account.get("provider") or "")
        for model_id in account.get("models") or []:
            rows.append(
                {
                    "id": str(model_id),
                    "provider": provider_id,
                    "name": str(model_id),
                    "account_id": account.get("id"),
                    "account_label": account.get("label"),
                    "free": False,
                    "capabilities": {},
                    "source": "account",
                }
            )
        default = str(account.get("default_model") or "")
        if default and default not in (account.get("models") or []):
            rows.append(
                {
                    "id": default,
                    "provider": provider_id,
                    "name": default,
                    "account_id": account.get("id"),
                    "account_label": account.get("label"),
                    "free": False,
                    "capabilities": {},
                    "source": "account",
                }
            )
    return rows


async def catalog(provider: str = "") -> dict[str, Any]:
    wanted = str(provider or "").strip()
    providers = provider_status()
    if wanted:
        providers = [item for item in providers if item.get("id") == wanted]
    models: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in providers:
        pid = str(item.get("id") or "")
        if not item.get("available") or not pid:
            continue
        client = get_provider(pid)
        if client is None:
            continue
        try:
            rows = await client.list_models()
        except Exception:  # noqa: BLE001 - one provider must not hide the rest
            continue
        for model in rows:
            row = model.as_dict()
            row.setdefault("account_id", "")
            key = (str(row.get("provider")), str(row.get("id")), str(row.get("account_id") or ""))
            if key not in seen:
                seen.add(key)
                models.append(row)
    for row in _account_rows(wanted):
        key = (str(row.get("provider")), str(row.get("id")), str(row.get("account_id") or ""))
        if key not in seen:
            seen.add(key)
            models.append(row)
    models.sort(key=lambda item: (str(item.get("provider")), str(item.get("id"))))
    account_rows = accounts.list_accounts(wanted)
    return {
        "providers": providers,
        "accounts": account_rows,
        "models": models,
    }


__all__ = ["catalog"]
