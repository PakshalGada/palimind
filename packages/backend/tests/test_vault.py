"""Local credential vault contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.security import vault


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    yield


def test_vault_encrypts_at_rest_and_never_returns_the_password() -> None:
    item = vault.create_item(
        "login",
        {
            "label": "Work",
            "site": "https://example.com",
            "username": "ada@example.com",
            "password": "super-secret-value",
        },
        created_by="user",
    )
    assert "password" not in item
    raw = (vault._data_path()).read_bytes()
    assert b"super-secret-value" not in raw
    assert b"ada@example.com" not in raw

    listed = vault.list_items("login")
    assert listed[0]["username"] == "ada@example.com"
    assert "password" not in listed[0]

    secret = vault.get_login_for_fill(item["id"])
    assert secret and secret["password"] == "super-secret-value"

    updated = vault.update_item(item["id"], {"username": "ada2@example.com"})
    assert updated["username"] == "ada2@example.com"
    assert vault.delete_item(item["id"]) is True
    assert vault.list_items() == []


def test_vault_rejects_a_non_https_login() -> None:
    with pytest.raises(vault.VaultError):
        vault.create_item(
            "login",
            {"site": "http://example.com", "password": "x"},
            created_by="user",
        )


def test_vault_tools_are_registered_and_fill_hides_the_secret(monkeypatch) -> None:
    from palimind.agents import vault_tools
    from palimind.agents.tools import get_registry

    registry = get_registry()
    assert "vault_list" in registry
    assert "browser_fill_login" in registry

    vault.create_item(
        "login",
        {
            "site": "https://example.com",
            "username": "ada",
            "password": "hidden-password",
        },
        created_by="user",
    )
    login = vault.list_items("login")[0]
    typed: list[tuple[int, str, bool]] = []

    def fake_type(ref: int, text: str, submit: bool = False) -> str:
        typed.append((ref, text, submit))
        return "Typed."

    monkeypatch.setattr("palimind.agents.tools.browser.tool.browser_type", fake_type)
    result = vault_tools.browser_fill_login(login["id"], username_ref=1, password_ref=2, submit=True)
    assert "hidden-password" not in result
    assert typed == [(1, "ada", False), (2, "hidden-password", True)]
