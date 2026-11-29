"""Do mode: request parsing and deliverable write-back."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.spaces import do_mode
from palimind.spaces import sources as sources_mod


@pytest.fixture(autouse=True)
def _isolated_state(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    yield


def test_slash_command_sets_deliverable_and_title() -> None:
    parsed = do_mode.parse_do_request("/pptx Acme renewal risks")

    assert parsed["deliverable"] == "deck"
    assert parsed["format"] == "pptx"
    assert parsed["title"] == "Acme renewal risks"
    assert parsed["instruction"] == "Acme renewal risks"
    assert parsed["broad"] is True


def test_natural_language_selects_deliverable() -> None:
    assert do_mode.parse_do_request("make short notes about pricing")["deliverable"] == "notes"
    assert do_mode.parse_do_request("/doc launch plan")["deliverable"] == "document"
    assert do_mode.parse_do_request("write a Word document on hiring")["deliverable"] == "docx"
    assert do_mode.parse_do_request("compare the 2024 and 2025 policies")["deliverable"] == "compare"
    assert do_mode.parse_do_request("build a timeline of the project")["deliverable"] == "timeline"
    assert do_mode.parse_do_request("summarize the whole space")["deliverable"] == "summary"


def test_default_deliverable_is_notes() -> None:
    parsed = do_mode.parse_do_request("what the team decided last quarter")

    assert parsed["deliverable"] == "notes"
    assert parsed["instruction"] == "what the team decided last quarter"


def test_broad_scope_markers() -> None:
    assert do_mode.parse_do_request("extract every deadline")["broad"] is True
    assert do_mode.parse_do_request("write notes on the pricing source")["broad"] is False


def test_footer_reports_honest_coverage() -> None:
    evidence = {
        "entries": [
            {"n": 1, "file": "a.md", "label": "A"},
            {"n": 2, "file": "b.md", "label": "B"},
        ],
        "citations": [
            {"file": "a.md", "url": "https://example.test/a"},
            {"file": "b.md", "url": ""},
        ],
        "used": 2,
        "total": 9,
        "with_summary": 1,
    }

    footer = do_mode._footer(evidence)

    assert "[1] A — https://example.test/a" in footer
    assert "[2] B" in footer
    assert "Consulted 2 of 9 indexed sources" in footer
    assert "1 with summaries" in footer


def test_gather_empty_space_is_empty(tmp_path: Path) -> None:
    root = tmp_path / "space"
    (root / ".palimind").mkdir(parents=True)

    evidence = do_mode.gather_evidence(root, "", broad=True)

    assert evidence["entries"] == []
    assert evidence["total"] == 0
    assert evidence["used"] == 0


def test_create_output_source_writes_file_and_registers_row(tmp_path: Path) -> None:
    root = tmp_path / "space"
    (root / ".palimind").mkdir(parents=True)

    saved = sources_mod.create_output_source(
        root,
        b"fake-pptx-bytes",
        title="Quarterly Review",
        suffix="pptx",
        tags=["generated", "do", "deck"],
        note="test",
    )

    assert saved["kind"] == "file"
    assert saved["title"] == "Quarterly Review"
    target = root / saved["file_path"]
    assert target.is_file()
    assert target.read_bytes() == b"fake-pptx-bytes"
    assert saved["tags"] == ["generated", "do", "deck"]


def test_save_markdown_deliverable_uses_space_source(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "space"
    (root / ".palimind").mkdir(parents=True)

    # Indexing needs an embedding model; the note itself must not depend on it.
    monkeypatch.setattr(sources_mod, "index_source", lambda *_a, **_k: {"status": "skipped"})

    parsed = do_mode.parse_do_request("/notes Launch checklist")
    evidence = {
        "entries": [{"n": 1, "file": "plan.md", "label": "Plan"}],
        "citations": [{"file": "plan.md", "url": ""}],
        "used": 1,
        "total": 3,
        "with_summary": 1,
        "instruction": parsed["instruction"],
    }

    saved = do_mode.save_deliverable(
        root,
        parsed=parsed,
        body="# Launch checklist\n\n- Ship it [1]",
        evidence=evidence,
    )

    assert saved["kind"] == "text"
    target = root / saved["file_path"]
    body = target.read_text("utf-8")
    assert target.is_file()
    assert "Launch checklist" in body
    assert "Ship it [1]" in body
    assert "Consulted 1 of 3 indexed sources" in body
