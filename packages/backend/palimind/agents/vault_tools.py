"""Agent tools for the local credential vault.

Agents can see login metadata and fill a saved login without ever receiving the
password.  Creating a login or changing a password stays a user action in the
vault API/UI.
"""

from __future__ import annotations

import json
from typing import Any

from palimind.security import vault


def _caller() -> str:
    from palimind.llm.mixture_of_expert.tools import _get_context

    return str(_get_context().get("agent_id") or "")


def vault_status() -> str:
    """Report whether the local vault can be opened."""
    return json.dumps(vault.status(), ensure_ascii=False)


def vault_list(kind: str = "") -> str:
    """List saved vault items. Passwords and card numbers are never returned."""
    try:
        items = vault.list_items(kind)
    except vault.VaultError as exc:
        return f"Error: {exc}"
    return json.dumps(
        {
            "items": [
                {
                    "id": item.get("id"),
                    "kind": item.get("kind"),
                    "label": item.get("label"),
                    "site": item.get("site"),
                    "username": item.get("username"),
                    "name": item.get("name"),
                    "email": item.get("email"),
                    "name_on_card": item.get("name_on_card"),
                    "brand": item.get("brand"),
                    "last4": item.get("last4"),
                    "expiry": item.get("expiry"),
                }
                for item in items
            ]
        },
        ensure_ascii=False,
    )


def vault_save_contact(
    name: str = "",
    email: str = "",
    phone: str = "",
    address: str = "",
    label: str = "",
) -> str:
    """Save a contact (name, email, phone, address) in the local vault."""
    if not any([name, email, phone, address]):
        return "Error: provide at least one contact field"
    try:
        item = vault.create_item(
            "contact",
            {"label": label, "name": name, "email": email, "phone": phone, "address": address},
            created_by=_caller() or "agent",
        )
    except vault.VaultError as exc:
        return f"Error: {exc}"
    return json.dumps(item, ensure_ascii=False)


def vault_delete_item(item_id: str) -> str:
    """Delete a vault item that this agent created."""
    item = vault.get_item(item_id)
    if item is None:
        return "Error: vault item not found"
    caller = _caller()
    if str(item.get("created_by") or "") not in {caller, "agent"}:
        return "Error: only the item's creator can delete it; ask the user"
    return "Deleted." if vault.delete_item(item_id) else "Error: could not delete the item"


def browser_fill_login(
    login_id: str,
    username_ref: int = 0,
    password_ref: int = 0,
    submit: bool = False,
) -> str:
    """Fill a saved login into the current page without exposing the password."""
    login = vault.get_login_for_fill(item_id=login_id)
    if login is None:
        return "Error: saved login not found"
    if not int(username_ref or 0) and not int(password_ref or 0):
        return "Error: provide username_ref and/or password_ref from a fresh snapshot"
    from palimind.agents.tools.browser.tool import browser_type

    if int(username_ref or 0) and login.get("username"):
        result = browser_type(int(username_ref), str(login["username"]))
        if result.startswith("Error"):
            return result
    if int(password_ref or 0) and login.get("password"):
        result = browser_type(int(password_ref), str(login["password"]), submit=bool(submit))
        if result.startswith("Error"):
            return result
    return f"Filled the saved login for {login.get('site') or 'this site'}; the password was not shown."


def browser_fill_card(
    card_id: str,
    number_ref: int = 0,
    expiry_ref: int = 0,
    cvv_ref: int = 0,
    name_ref: int = 0,
    submit: bool = False,
) -> str:
    """Fill a saved card into the current page without exposing number or CVV."""
    card = vault.get_card_for_fill(card_id)
    if card is None:
        return "Error: saved card not found"
    if not int(number_ref or 0):
        return "Error: provide number_ref from a fresh snapshot"
    from palimind.agents.tools.browser.tool import browser_type

    result = browser_type(int(number_ref), str(card.get("number") or ""))
    if result.startswith("Error"):
        return result
    if int(expiry_ref or 0) and card.get("expiry"):
        result = browser_type(int(expiry_ref), str(card["expiry"]))
        if result.startswith("Error"):
            return result
    if int(cvv_ref or 0) and card.get("security_code"):
        result = browser_type(int(cvv_ref), str(card["security_code"]))
        if result.startswith("Error"):
            return result
    if int(name_ref or 0) and card.get("name_on_card"):
        result = browser_type(int(name_ref), str(card["name_on_card"]))
        if result.startswith("Error"):
            return result
    if submit:
        from palimind.agents.tools.browser.tool import browser_press

        result = browser_press("Enter")
        if result.startswith("Error"):
            return result
    return f"Filled the saved card ending {card.get('last4') or '****'}; the number and CVV were not shown."


def _connector(name: str) -> Any:
    from palimind.agents import connectors

    key = str(name or "").strip().lower()
    if key == "onepassword":
        return connectors.registry.onepassword
    if key == "bitwarden":
        return connectors.registry.bitwarden
    raise ValueError("connector must be onepassword or bitwarden")


def browser_list_connector_logins(connector: str = "onepassword", site: str = "") -> str:
    """List login metadata from a connected 1Password or Bitwarden vault."""
    try:
        item = _connector(connector)
        logins = item.list_logins(site)
        return json.dumps(
            {"connector": connector, "logins": logins},
            ensure_ascii=False,
            default=str,
        )
    except Exception as exc:  # noqa: BLE001 - model-readable error
        from palimind.agents import connectors as connector_module

        return f"Error: {connector_module.redact(str(exc))}"


def browser_fill_connector_login(
    connector: str,
    item_id: str,
    username_ref: int = 0,
    password_ref: int = 0,
    submit: bool = False,
) -> str:
    """Fill a 1Password/Bitwarden login without returning the password."""
    try:
        from palimind.agents import connectors as connector_module

        item = _connector(connector)
        logins = item.list_logins()
        match = next(
            (login for login in logins if str(login.get("id")) == str(item_id)),
            None,
        )
        if match is None:
            return "Error: connector login not found"
        if not int(username_ref or 0) and not int(password_ref or 0):
            return "Error: provide username_ref and/or password_ref from a fresh snapshot"
        from palimind.agents.tools.browser.tool import browser_type

        if int(username_ref or 0) and match.get("username"):
            result = browser_type(int(username_ref), str(match["username"]))
            if result.startswith("Error"):
                return result
        password = item.get_password(str(item_id))
        if int(password_ref or 0) and password:
            result = browser_type(int(password_ref), str(password), submit=bool(submit))
            if result.startswith("Error"):
                return result
        return (
            f"Filled the {connector} login for {match.get('title') or 'this site'}; "
            "the password was not shown."
        )
    except Exception as exc:  # noqa: BLE001 - model-readable error
        from palimind.agents import connectors as connector_module

        return f"Error: {connector_module.redact(str(exc))}"


TOOLS: dict[str, dict[str, Any]] = {
    "vault_status": {
        "fn": vault_status,
        "description": "Report whether the local credential vault can be opened.",
        "parameters": {},
        "tier": 1,
        "requires_approval": False,
    },
    "vault_list": {
        "fn": vault_list,
        "description": (
            "List saved logins and contacts. Returns labels, sites and usernames only; "
            "passwords are never returned."
        ),
        "parameters": {
            "kind": {"type": "string", "description": "Optional login, contact or note", "required": False}
        },
        "tier": 1,
        "requires_approval": False,
    },
    "vault_save_contact": {
        "fn": vault_save_contact,
        "description": "Save a contact in the local vault when the user asks.",
        "parameters": {
            "name": {"type": "string", "required": False},
            "email": {"type": "string", "required": False},
            "phone": {"type": "string", "required": False},
            "address": {"type": "string", "required": False},
            "label": {"type": "string", "required": False},
        },
        "tier": 2,
        "requires_approval": True,
    },
    "vault_delete_item": {
        "fn": vault_delete_item,
        "description": "Delete a vault item that this agent created.",
        "parameters": {"item_id": {"type": "string"}},
        "tier": 2,
        "requires_approval": True,
    },
    "browser_fill_card": {
        "fn": browser_fill_card,
        "description": (
            "Fill a saved card into refs from a fresh browser snapshot. The number "
            "and CVV are typed by the tool and never returned to you."
        ),
        "parameters": {
            "card_id": {"type": "string"},
            "number_ref": {"type": "integer"},
            "expiry_ref": {"type": "integer", "required": False},
            "cvv_ref": {"type": "integer", "required": False},
            "name_ref": {"type": "integer", "required": False},
            "submit": {"type": "boolean", "required": False},
        },
        "tier": 2,
        "requires_approval": True,
    },
    "browser_list_connector_logins": {
        "fn": browser_list_connector_logins,
        "description": (
            "List login metadata from 1Password or Bitwarden. Passwords are "
            "never returned."
        ),
        "parameters": {
            "connector": {
                "type": "string",
                "enum": ["onepassword", "bitwarden"],
                "required": False,
            },
            "site": {"type": "string", "required": False},
        },
        "tier": 1,
        "requires_approval": False,
    },
    "browser_fill_connector_login": {
        "fn": browser_fill_connector_login,
        "description": (
            "Fill a 1Password or Bitwarden login into refs from a fresh snapshot. "
            "The password is typed by the tool and never returned to you."
        ),
        "parameters": {
            "connector": {"type": "string", "enum": ["onepassword", "bitwarden"]},
            "item_id": {"type": "string"},
            "username_ref": {"type": "integer", "required": False},
            "password_ref": {"type": "integer", "required": False},
            "submit": {"type": "boolean", "required": False},
        },
        "tier": 2,
        "requires_approval": True,
    },
    "browser_fill_login": {
        "fn": browser_fill_login,
        "description": (
            "Fill a saved login into refs from a fresh browser snapshot. The password "
            "is typed by the tool and never returned to you."
        ),
        "parameters": {
            "login_id": {"type": "string"},
            "username_ref": {"type": "integer", "required": False},
            "password_ref": {"type": "integer", "required": False},
            "submit": {"type": "boolean", "required": False},
        },
        "tier": 2,
        "requires_approval": True,
    },
}
