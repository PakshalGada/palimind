"""Durable human-decision records (approvals, questions, outcomes, takeovers)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import (
    Review,
    ReviewKind,
    ReviewStatus,
    utc_now,
)
from palimind.agent_os.store import schema


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _loads(value: str, fallback: object) -> object:
    try:
        parsed = json.loads(value or "null")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _row(row: sqlite3.Row) -> Review:
    return Review(
        id=row["id"],
        run_id=row["run_id"],
        kind=ReviewKind(row["kind"]),
        title=row["title"] or "",
        summary=row["summary"] or "",
        evidence=_loads(row["evidence"], {}),  # type: ignore[arg-type]
        status=ReviewStatus(row["status"]),
        decision=row["decision"] or "",
        decided_at=row["decided_at"],
        decided_by=row["decided_by"] or "",
        created_at=row["created_at"],
    )


def create_review(review: Review) -> Review:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_reviews
                    (id, run_id, kind, title, summary, evidence, status,
                     decision, decided_at, decided_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review.id,
                    review.run_id,
                    review.kind.value,
                    review.title,
                    review.summary,
                    _json(review.evidence),
                    review.status.value,
                    review.decision,
                    review.decided_at,
                    review.decided_by,
                    review.created_at,
                ),
            )
    finally:
        conn.close()
    return review


def get_review(review_id: str) -> Review | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_reviews WHERE id = ?", (str(review_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def require_review(review_id: str) -> Review:
    review = get_review(review_id)
    if review is None:
        raise NotFoundError(f"Review not found: {review_id}")
    return review


def list_reviews(
    *,
    status: str = "",
    kind: str = "",
    agent_id: str = "",
    run_id: str = "",
    limit: int = 100,
) -> list[Review]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if agent_id:
            clauses.append("r.agent_id = ?")
            params.append(str(agent_id))
        if status:
            clauses.append("v.status = ?")
            params.append(str(status))
        if kind:
            clauses.append("v.kind = ?")
            params.append(str(kind))
        if run_id:
            clauses.append("v.run_id = ?")
            params.append(str(run_id))
        sql = (
            "SELECT v.* FROM agent_os_reviews v "
            "JOIN agent_os_runs r ON r.id = v.run_id"
        )
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY v.created_at ASC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def pending_reviews(*, agent_id: str = "", kind: str = "", limit: int = 100) -> list[Review]:
    return list_reviews(status="pending", agent_id=agent_id, kind=kind, limit=limit)


def pending_for_run(run_id: str) -> Review | None:
    reviews = list_reviews(run_id=run_id, status="pending", limit=1)
    return reviews[0] if reviews else None


def resolve_review(
    review_id: str,
    *,
    status: ReviewStatus | str,
    decision: str = "",
    decided_by: str = "user",
) -> Review:
    review = require_review(review_id)
    if review.status != ReviewStatus.PENDING:
        return review
    review.status = status if isinstance(status, ReviewStatus) else ReviewStatus(str(status))
    review.decision = str(decision or "")
    review.decided_at = utc_now()
    review.decided_by = str(decided_by or "user")
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                UPDATE agent_os_reviews
                   SET status = ?, decision = ?, decided_at = ?, decided_by = ?
                 WHERE id = ?
                """,
                (
                    review.status.value,
                    review.decision,
                    review.decided_at,
                    review.decided_by,
                    review.id,
                ),
            )
    finally:
        conn.close()
    return review


def update_evidence(review_id: str, evidence: dict[str, Any]) -> Review:
    review = require_review(review_id)
    review.evidence = dict(evidence)
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_reviews SET evidence = ? WHERE id = ?",
                (_json(review.evidence), review.id),
            )
    finally:
        conn.close()
    return review


def review_counts() -> dict[str, int]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM agent_os_reviews GROUP BY status"
        ).fetchall()
    finally:
        conn.close()
    return {str(row["status"]): int(row["n"]) for row in rows}


def new_review(
    run_id: str,
    *,
    kind: ReviewKind,
    title: str,
    summary: str = "",
    evidence: dict[str, Any] | None = None,
) -> Review:
    return Review(
        id=ids.review_id(),
        run_id=run_id,
        kind=kind,
        title=title,
        summary=summary,
        evidence=dict(evidence or {}),
    )
