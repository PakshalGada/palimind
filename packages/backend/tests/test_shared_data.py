"""Owner-scoped shared agent data tables."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from palimind.agents import shared_data, shared_data_tools


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    yield


def test_table_lifecycle_and_owner_rules() -> None:
    shared_data.initialize()
    created = shared_data.create_table(
        "research_notes",
        [
            {"name": "title", "type": "text"},
            {"name": "score", "type": "integer"},
        ],
        agent_id="agent-a",
    )
    assert created["owner_id"] == "agent-a"
    assert shared_data.list_tables()[0]["name"] == "research_notes"
    assert shared_data.describe("research_notes")["columns"]["score"] == "INTEGER"

    inserted = shared_data.insert(
        "research_notes", {"title": "Alpha", "score": 3}, agent_id="agent-b"
    )
    assert inserted["inserted"] == 1
    rows = shared_data.query("research_notes", where={"title": "Alpha"})
    assert rows == [{"title": "Alpha", "score": 3}]

    updated = shared_data.update(
        "research_notes", {"score": 4}, where={"title": "Alpha"}, agent_id="agent-b"
    )
    assert updated["updated"] == 1
    assert shared_data.query("research_notes", where={"title": "Alpha"})[0]["score"] == 4

    try:
        shared_data.drop_table("research_notes", agent_id="agent-b")
    except shared_data.SharedDataError:
        pass
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("non-owner dropped a shared table")

    deleted = shared_data.delete(
        "research_notes", where={"title": "Alpha"}, agent_id="agent-b"
    )
    assert deleted["deleted"] == 1
    assert shared_data.drop_table("research_notes", agent_id="agent-a")["dropped"] is True


def test_invalid_names_and_mass_mutations_are_refused() -> None:
    shared_data.initialize()
    shared_data.create_table("safe", {"value": "text"}, agent_id="a")
    with pytest.raises(shared_data.SharedDataError):
        shared_data.create_table("bad name", {"v": "text"}, agent_id="a")
    with pytest.raises(shared_data.SharedDataError):
        shared_data.query("missing")
    with pytest.raises(shared_data.SharedDataError):
        shared_data.update("safe", {"value": "x"}, where={}, agent_id="a")
    with pytest.raises(shared_data.SharedDataError):
        shared_data.delete("safe", where={}, agent_id="a")
    with pytest.raises(shared_data.SharedDataError):
        shared_data.query("safe", columns=["nope"])
    with pytest.raises(shared_data.SharedDataError):
        shared_data.create_table("weird", {"v": "javascript"}, agent_id="a")


def test_legacy_table_is_adopted_without_owner() -> None:
    path = shared_data.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE legacy_items (name TEXT, value INTEGER)")
    conn.execute("INSERT INTO legacy_items VALUES ('old', 1)")
    conn.commit()
    conn.close()

    shared_data.initialize()
    table = next(item for item in shared_data.list_tables() if item["name"] == "legacy_items")
    assert table["owner_id"] == ""
    assert shared_data.query("legacy_items") == [{"name": "old", "value": 1}]
    with pytest.raises(shared_data.SharedDataError):
        shared_data.drop_table("legacy_items", agent_id="agent-a")


def test_tools_are_registered_and_write_tier_is_gated() -> None:
    from palimind.agents.tools import get_registry

    registry = get_registry()
    assert "shared_data_query" in registry
    assert "shared_data_insert" in registry
    assert registry["shared_data_insert"].requires_approval is True
    assert registry["shared_data_query"].requires_approval is False
    assert registry["shared_data_drop_table"].tier >= 2


def test_tool_context_identity_is_used() -> None:
    from palimind.llm.mixture_of_expert.tools import set_tool_context

    set_tool_context(Path("/tmp"), agent_id="tool-owner")
    created = shared_data_tools.shared_data_create_table(
        "tool_table", [{"name": "name", "type": "text"}]
    )
    assert "tool-owner" in created
    inserted = shared_data_tools.shared_data_insert("tool_table", {"name": "row"})
    assert '"inserted": 1' in inserted
    listed = shared_data_tools.shared_data_query("tool_table")
    assert '"row"' in listed
    assert shared_data_tools.shared_data_list()
