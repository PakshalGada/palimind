"""Owner-scoped shared SQLite tables for agents.

Every agent can read/write registered tables; only the creating agent can
alter or drop its table.  The implementation is deliberately structured: no
tool accepts arbitrary SQL, identifiers are validated, filters are
parameterised and mass update/delete without a filter is refused.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_TYPES = {"text", "integer", "real", "numeric", "blob", "boolean"}
_META = "agent_data_tables"
MAX_TABLES = 100
MAX_ROWS = 100_000


class SharedDataError(ValueError):
    pass


def _home() -> Path:
    return Path(os.environ.get("PALIMIND_HOME", str(Path.home() / ".palimind"))).expanduser()


def db_path() -> Path:
    path = _home() / "shared" / "agent_data.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _ident(value: str, *, label: str = "identifier") -> str:
    text = str(value or "").strip()
    if not _IDENT.match(text) or text.lower().startswith("sqlite_"):
        raise SharedDataError(f"invalid {label}: {value!r}")
    if text.lower() == _META:
        raise SharedDataError("that table name is reserved")
    return text


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path()), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def initialize() -> None:
    with _connect() as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_META} (
                name       TEXT PRIMARY KEY,
                owner_id   TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        # Adopt tables created before the metadata table existed.  Owner is
        # unknown so only reads are safe; the user can drop it explicitly.
        known = {row["name"] for row in conn.execute(f"SELECT name FROM {_META}")}
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ):
            name = str(row["name"])
            if name == _META or name in known:
                continue
            conn.execute(
                f"INSERT OR IGNORE INTO {_META} (name, owner_id, created_at) VALUES (?, '', ?)",
                (name, time.time()),
            )
        conn.commit()


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return {str(row["name"]): str(row["type"]) for row in rows}


def _registered(conn: sqlite3.Connection, table: str) -> dict[str, Any]:
    name = _ident(table, label="table")
    row = conn.execute(f"SELECT * FROM {_META} WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise SharedDataError(f"unknown shared table: {name}")
    return dict(row)


def list_tables() -> list[dict[str, Any]]:
    initialize()
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT name, owner_id, created_at FROM {_META} ORDER BY name"
        ).fetchall()
        out = []
        for row in rows:
            count = conn.execute(f'SELECT COUNT(*) FROM "{row["name"]}"').fetchone()[0]
            out.append(
                {
                    "name": row["name"],
                    "owner_id": row["owner_id"],
                    "created_at": row["created_at"],
                    "rows": int(count or 0),
                }
            )
        return out


def describe(table: str) -> dict[str, Any]:
    initialize()
    with _connect() as conn:
        meta = _registered(conn, table)
        columns = _columns(conn, meta["name"])
        return {"table": meta["name"], "owner_id": meta["owner_id"], "columns": columns}


def create_table(
    table: str,
    columns: list[dict[str, Any]] | dict[str, str],
    *,
    agent_id: str,
) -> dict[str, Any]:
    initialize()
    name = _ident(table, label="table")
    if isinstance(columns, dict):
        entries = [{"name": key, "type": value} for key, value in columns.items()]
    else:
        entries = [dict(item) for item in (columns or []) if isinstance(item, dict)]
    if not entries:
        raise SharedDataError("at least one column is required")
    definitions: list[str] = []
    for item in entries:
        column = _ident(str(item.get("name") or ""), label="column")
        kind = str(item.get("type") or "text").lower()
        if kind not in _TYPES:
            raise SharedDataError(f"unsupported column type: {kind}")
        definitions.append(f'"{column}" {kind.upper()}')
    with _connect() as conn:
        if len(conn.execute(f"SELECT name FROM {_META}").fetchall()) >= MAX_TABLES:
            raise SharedDataError(f"at most {MAX_TABLES} shared tables are allowed")
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)
        ).fetchone():
            raise SharedDataError(f"table already exists: {name}")
        conn.execute(f'CREATE TABLE "{name}" ({", ".join(definitions)})')
        conn.execute(
            f"INSERT INTO {_META} (name, owner_id, created_at) VALUES (?, ?, ?)",
            (name, str(agent_id or ""), time.time()),
        )
        conn.commit()
    return {"table": name, "columns": definitions, "owner_id": agent_id}


def drop_table(table: str, *, agent_id: str) -> dict[str, Any]:
    initialize()
    with _connect() as conn:
        meta = _registered(conn, table)
        if str(meta.get("owner_id") or "") != str(agent_id or ""):
            raise SharedDataError("only the table owner can drop this table")
        conn.execute(f'DROP TABLE "{meta["name"]}"')
        conn.execute(f"DELETE FROM {_META} WHERE name = ?", (meta["name"],))
        conn.commit()
    return {"dropped": True, "table": meta["name"]}


def drop_owned(agent_id: str) -> list[str]:
    """Drop every shared table whose owner is *agent_id*.

    Used by agent deletion; tables with an unknown legacy owner are preserved
    because no one can prove ownership.
    """
    initialize()
    owner = str(agent_id or "")
    if not owner:
        return []
    dropped: list[str] = []
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT name FROM {_META} WHERE owner_id = ? ORDER BY name", (owner,)
        ).fetchall()
        for row in rows:
            name = str(row["name"])
            conn.execute(f'DROP TABLE IF EXISTS "{name}"')
            conn.execute(f"DELETE FROM {_META} WHERE name = ?", (name,))
            dropped.append(name)
        conn.commit()
    return dropped


def query(
    table: str,
    *,
    where: dict[str, Any] | None = None,
    columns: list[str] | None = None,
    order_by: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    initialize()
    with _connect() as conn:
        meta = _registered(conn, table)
        available = _columns(conn, meta["name"])
        selected = [str(item) for item in (columns or list(available))]
        for column in selected:
            if column not in available:
                raise SharedDataError(f"unknown column: {column}")
        clause, args = _where(available, where or {})
        order = ""
        if order_by:
            column, _, direction = str(order_by).partition(" ")
            if column not in available:
                raise SharedDataError(f"unknown order column: {column}")
            order = f' ORDER BY "{column}" {"DESC" if direction.lower() == "desc" else "ASC"}'
        sql = (
            "SELECT "
            + ", ".join(f'"{column}"' for column in selected)
            + f' FROM "{meta["name"]}"'
            + clause
            + order
            + " LIMIT ?"
        )
        args.append(max(1, min(int(limit or 50), 500)))
        rows = conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]


def insert(table: str, values: dict[str, Any], *, agent_id: str = "") -> dict[str, Any]:
    initialize()
    with _connect() as conn:
        meta = _registered(conn, table)
        available = _columns(conn, meta["name"])
        clean = {str(key): value for key, value in (values or {}).items() if str(key) in available}
        if not clean:
            raise SharedDataError("no valid columns supplied")
        count = conn.execute(f'SELECT COUNT(*) FROM "{meta["name"]}"').fetchone()[0]
        if int(count or 0) >= MAX_ROWS:
            raise SharedDataError(f"table row limit is {MAX_ROWS}")
        columns = ", ".join(f'"{key}"' for key in clean)
        placeholders = ", ".join("?" for _ in clean)
        cur = conn.execute(
            f'INSERT INTO "{meta["name"]}" ({columns}) VALUES ({placeholders})',
            tuple(clean.values()),
        )
        conn.commit()
        return {"inserted": cur.rowcount, "rowid": cur.lastrowid, "table": meta["name"]}


def update(
    table: str, values: dict[str, Any], *, where: dict[str, Any], agent_id: str = ""
) -> dict[str, Any]:
    initialize()
    if not where:
        raise SharedDataError("update requires a filter")
    with _connect() as conn:
        meta = _registered(conn, table)
        available = _columns(conn, meta["name"])
        clean = {str(key): value for key, value in (values or {}).items() if str(key) in available}
        if not clean:
            raise SharedDataError("no valid columns supplied")
        clause, args = _where(available, where, required=True)
        assignments = ", ".join(f'"{key}" = ?' for key in clean)
        cur = conn.execute(
            f'UPDATE "{meta["name"]}" SET {assignments}{clause}',
            (*clean.values(), *args),
        )
        conn.commit()
        return {"updated": cur.rowcount, "table": meta["name"]}


def delete(table: str, *, where: dict[str, Any], agent_id: str = "") -> dict[str, Any]:
    initialize()
    if not where:
        raise SharedDataError("delete requires a filter")
    with _connect() as conn:
        meta = _registered(conn, table)
        available = _columns(conn, meta["name"])
        clause, args = _where(available, where, required=True)
        cur = conn.execute(f'DELETE FROM "{meta["name"]}"{clause}', args)
        conn.commit()
        return {"deleted": cur.rowcount, "table": meta["name"]}


def _where(
    available: dict[str, str], where: dict[str, Any], *, required: bool = False
) -> tuple[str, list[Any]]:
    if not where:
        if required:
            raise SharedDataError("a filter is required")
        return "", []
    parts: list[str] = []
    args: list[Any] = []
    for key, value in where.items():
        column = str(key)
        if column not in available:
            raise SharedDataError(f"unknown column: {column}")
        parts.append(f'"{column}" = ?')
        args.append(value)
    return " WHERE " + " AND ".join(parts), args


__all__ = [
    "MAX_ROWS",
    "MAX_TABLES",
    "SharedDataError",
    "create_table",
    "db_path",
    "delete",
    "describe",
    "drop_table",
    "initialize",
    "insert",
    "list_tables",
    "query",
    "update",
]
