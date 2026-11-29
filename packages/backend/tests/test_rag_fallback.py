"""Ask fallback: grounded context when vector/keyword retrieval comes up empty."""

from __future__ import annotations

from pathlib import Path

import pytest


def _fake_embeddings(texts, _url=None, _model=None, root=None):  # noqa: ANN001
    return [[0.01 * ((sum(ord(c) for c in str(text)) % 7) + 1)] * 8 for text in texts]


@pytest.fixture()
def kb(tmp_path: Path, monkeypatch) -> Path:
    from palimind.core import embedder
    from palimind.rag import indexing

    monkeypatch.setattr(indexing, "generate_embeddings_batch", _fake_embeddings)
    monkeypatch.setattr(embedder, "generate_embeddings_batch", _fake_embeddings)
    root = tmp_path / "kb"
    root.mkdir()
    indexing.initialize_index(root)
    return root


def test_fallback_uses_summaries_when_retrieval_is_empty(kb: Path) -> None:
    from palimind.document.stream import _fallback_context
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Data Retention\n\nAudit logs are retained for seven years.\n",
        encoding="utf-8",
    )
    assert update_index(kb).indexed_files == 1

    context = _fallback_context(kb, "How long are audit logs retained?")

    assert context is not None
    assert context["sources"] == ["policy.md"]
    assert "seven years" in context["content"]
    assert context["total_results"] == 1


def test_fallback_reads_excerpts_without_summaries(kb: Path, monkeypatch) -> None:
    from palimind.document.stream import _fallback_context
    from palimind.rag.indexing import update_index

    (kb / "production_access.md").write_text(
        "# Access\n\nProduction access requires multi-factor authentication.\n",
        encoding="utf-8",
    )
    update_index(kb)

    # Simulate a space with no summary lane and no stored summaries.
    monkeypatch.setattr(
        "palimind.storage.db.search_summary_files", lambda *a, **k: []
    )
    monkeypatch.setattr(
        "palimind.knowledge.list_files",
        lambda *a, **k: {
            "files": [
                {
                    "path": "production_access.md",
                    "name": "production_access.md",
                    "summary": "",
                    "has_summary": False,
                    "last_indexed": 1.0,
                }
            ],
            "total": 1,
        },
    )

    context = _fallback_context(kb, "production access authentication")

    assert context is not None
    assert context["sources"] == ["production_access.md"]
    assert "multi-factor" in context["content"]


def test_fallback_returns_none_for_an_empty_space(kb: Path) -> None:
    from palimind.document.stream import _fallback_context

    assert _fallback_context(kb, "anything") is None
