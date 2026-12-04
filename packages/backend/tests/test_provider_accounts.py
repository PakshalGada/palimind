"""Per-provider accounts and the merged v2 model catalog."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import model_catalog
from palimind.agent_os.store import schema as schema_store
from palimind.agents.providers import accounts
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    yield
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def test_accounts_persist_and_never_expose_the_key() -> None:
    account = accounts.create_account(
        "openai",
        "Work",
        base_url="https://api.example.com/v1",
        api_key="secret-key-1234",
        default_model="gpt-test",
    )
    assert account["has_key"] is True
    assert account["key_last4"] == "1234"
    assert "api_key" not in account
    assert accounts.secret_for(account["id"]) == "secret-key-1234"

    listed = accounts.list_accounts("openai")
    assert listed[0]["label"] == "Work"
    assert "api_key" not in listed[0]
    updated = accounts.update_account(account["id"], label="Personal")
    assert updated and updated["label"] == "Personal"
    assert accounts.delete_account(account["id"]) is True
    assert accounts.list_accounts() == []


def test_agent_model_account_selection_roundtrips() -> None:
    account = accounts.create_account("ollama", "Local", base_url="http://localhost:11434")
    agent = agent_service.create_agent(
        {
            "name": "accounted",
            "display_name": "Accounted",
            "model": {
                "provider": "ollama",
                "model": "llama3",
                "account_id": account["id"],
            },
            "capabilities": {"tool_packs": ["custom"]},
        }
    )
    assert agent.model.account_id == account["id"]
    stored = agent_service.get_agent(agent.id)
    assert stored.model.account_id == account["id"]
    assert stored.model.to_dict()["account_id"] == account["id"]


def test_merged_catalog_includes_account_models() -> None:
    account = accounts.create_account(
        "openai",
        "Gateway",
        base_url="https://api.example.com/v1",
        api_key="secret",
        models=["gpt-one", "gpt-two"],
        default_model="gpt-one",
    )
    payload = asyncio.run(model_catalog.catalog("openai"))
    ids = {(item["id"], item.get("account_id")) for item in payload["models"]}
    assert ("gpt-one", account["id"]) in ids
    assert ("gpt-two", account["id"]) in ids
    assert any(item["id"] == account["id"] for item in payload["accounts"])


def test_cli_accounts_get_isolated_config_dirs_and_env() -> None:
    codex = accounts.create_account("codex", "Work Codex")
    claude = accounts.create_account("claude", "Work Claude")
    acp = accounts.create_account("acp", "Work ACP")

    assert codex["config_dir"] and claude["config_dir"] and acp["config_dir"]
    assert codex["config_dir"] != claude["config_dir"]
    assert Path(codex["config_dir"]).is_dir()

    assert accounts.account_env(accounts.get_account(codex["id"]))["CODEX_HOME"] == codex["config_dir"]
    assert (
        accounts.account_env(accounts.get_account(claude["id"]))["CLAUDE_CONFIG_DIR"]
        == claude["config_dir"]
    )
    assert (
        accounts.account_env(accounts.get_account(acp["id"]))["XDG_CONFIG_HOME"]
        == acp["config_dir"]
    )


def test_account_environment_reaches_a_cli_provider_client() -> None:
    from palimind.agent_os.engine import provider as provider_module

    class Dummy:
        id = "acp"
        capabilities = None

        def __init__(self) -> None:
            self.env: dict[str, str] = {}

    account = accounts.create_account("acp", "Isolated", env={"CUSTOM_FLAG": "1"})
    provider_module.register_provider("acp", Dummy, replace=True)
    token = accounts.activate(accounts.get_account(account["id"]))
    try:
        client = provider_module.get_provider("acp")
        assert client is not None
        assert client.env["XDG_CONFIG_HOME"] == account["config_dir"]
        assert client.env["CUSTOM_FLAG"] == "1"
        assert client.env["PALIMIND_PROVIDER_ACCOUNT"] == account["id"]
    finally:
        accounts.reset(token)
        provider_module.unregister_provider("acp")


def test_account_context_reaches_the_openai_adapter() -> None:
    account = accounts.create_account(
        "openai",
        "Context",
        base_url="https://gateway.example/v1",
        api_key="context-key",
    )
    token = accounts.activate(accounts.get_account(account["id"]))
    try:
        from palimind.agents.providers.openai_compat import _api_key, _base_url

        assert _base_url() == "https://gateway.example/v1"
        assert _api_key() == "context-key"
    finally:
        accounts.reset(token)
