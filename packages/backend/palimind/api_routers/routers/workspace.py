"""Workspace, field and file-tree endpoints.

Covers knowledge-field selection, quick capture, filesystem browsing and the
per-field update action. Shared state lives on ``palimind.api_server`` and is
resolved lazily so monkeypatching that module keeps working.
"""

from __future__ import annotations

import asyncio
import platform
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from palimind.api import update_index

router = APIRouter(tags=["workspace"])

# -- Clipboard capture state --
captured_text: str = ""


def _server() -> Any:
    from palimind import api_server as server

    return server


def _read_clipboard() -> str:
    """Read clipboard text using platform-specific tools.

    On Wayland (Hyprland etc.), the frontend reads clipboard via JS
    ``navigator.clipboard.readText()``, which is more reliable than
    subprocess calls. This function is purely a fallback.
    """
    system = platform.system()
    try:
        if system == "Linux":
            # Wayland (wl-paste) first, then X11 (xclip) fallback
            for cmd in [
                ["wl-paste", "--no-newline"],
                ["wl-paste"],
                ["xclip", "-selection", "clipboard", "-o"],
            ]:
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
                    if result.returncode == 0 and result.stdout.strip():
                        return result.stdout.strip()
                except FileNotFoundError:
                    continue
                except (subprocess.TimeoutExpired, UnicodeDecodeError):
                    continue
        elif system == "Darwin":
            result = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            if result.returncode == 0:
                return result.stdout.strip()
        elif system == "Windows":
            result = subprocess.run(
                ["powershell", "-command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
    except Exception:
        pass
    return ""


def _is_single_url(text: str) -> bool:
    import re as _re

    return bool(_re.fullmatch(r"https?://[^\s]+", (text or "").strip()))


def _add_url_capture(root: Path, url: str) -> dict:
    """Clipboard quick capture: a single link becomes a crawled source."""
    from palimind.spaces import sources as sources_mod

    record = sources_mod.create_web_source(root, url)
    if record.get("error"):
        return record
    result = sources_mod.ingest_web_source(root, str(record["id"]))
    try:
        from palimind import knowledge

        knowledge.run_index(root, wait=False)
    except Exception:  # noqa: BLE001 - the source is saved; sync can retry
        pass
    return result


def _add_capture_to_field(root: Path, text: str) -> dict:
    """Index a captured text snippet into a field's vector DB and rebuild the knowledge graph."""
    from palimind.config import load_config
    from palimind.core.embedder import generate_embedding
    from palimind.storage.db import get_connection, insert_chunks, upsert_file
    from palimind.storage.vector_store import VectorStore

    config = load_config(root)

    # Generate embedding
    embedding = generate_embedding(text, config["ollama_base_url"], config["embed_model"], root)
    if not embedding:
        return {"error": "Failed to generate embedding"}

    capture_id = str(uuid.uuid4())[:8]
    capture_path = f"_captures_/{capture_id}.md"

    conn = get_connection(root)
    try:
        file_id = upsert_file(conn, capture_path, capture_id, time.time())

        chunk_db_ids = insert_chunks(
            conn,
            file_id,
            [
                (0, "capture", text, "Capture", "", "", None, None, None),
            ],
        )

        # Insert into vector store
        with VectorStore(root) as vstore:
            vstore.insert(
                [
                    {
                        "vector": embedding,
                        "chunk_db_id": chunk_db_ids[0],
                        "file_path": capture_path,
                        "chunk_index": 0,
                        "chunk_type": "capture",
                        "content": text,
                        "section_title": "Capture",
                        "subsection": "",
                        "main_section": "Captures",
                        "parent_section": "",
                        "doc_year": None,
                        "doc_type": "capture",
                        "entity_name": "",
                    }
                ]
            )

        conn.commit()
    finally:
        conn.close()

    # Update knowledge graph incrementally in background
    try:
        from palimind.document.graph import build_doc_graph_incremental

        build_doc_graph_incremental(root, config["ollama_base_url"])
    except Exception as e:
        print(f"[capture] graph rebuild failed: {e}")

    return {"status": "success", "capture_id": capture_id}


def _select_dir_blocking():
    import subprocess
    import sys

    script = """
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.attributes('-topmost', True)
folder_path = filedialog.askdirectory(title="Select a directory for Palimind Field")
if folder_path:
    print(folder_path)
root.destroy()
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=180
        )
        if res.returncode == 0:
            path = res.stdout.strip()
            return path if path else None
    except Exception as e:
        print(f"Subprocess folder picker failed: {e}")
    return None


def build_file_tree(root: Path, _max_depth: int = 10) -> list[dict]:
    def walk(path: Path, depth: int = 0) -> list[dict]:
        if depth >= _max_depth:
            return [{"name": "...", "path": "", "type": "truncated"}]
        items = []
        try:
            for entry in sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                if entry.name in [
                    ".palimind",
                    ".git",
                    "node_modules",
                    "__pycache__",
                    ".venv",
                    "venv",
                    ".idea",
                    ".vscode",
                ]:
                    continue
                if entry.name.startswith("."):
                    continue

                rel_path = str(entry.relative_to(root))
                if entry.is_dir():
                    children = walk(entry, depth + 1)
                    items.append(
                        {
                            "name": entry.name,
                            "path": rel_path,
                            "type": "directory",
                            "children": children,
                        }
                    )
                else:
                    items.append({"name": entry.name, "path": rel_path, "type": "file"})
        except Exception:
            pass
        return items

    return walk(root)


def list_directory_shallow(root: Path, subpath: str) -> list[dict]:
    root_resolved = root.resolve()
    target = (root / subpath).resolve() if subpath else root_resolved
    # Path traversal protection: ensure target is inside root
    if root_resolved != target and root_resolved not in target.parents:
        return []
    items = []
    try:
        for entry in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if entry.name in [
                ".palimind",
                ".git",
                "node_modules",
                "__pycache__",
                ".venv",
                "venv",
                ".idea",
                ".vscode",
            ]:
                continue
            if entry.name.startswith("."):
                continue
            items.append(
                {
                    "name": entry.name,
                    "path": str(entry.relative_to(root)),
                    "type": "directory" if entry.is_dir() else "file",
                }
            )
    except Exception:
        pass
    return items


@router.post("/api/select")
async def select_field(req: Request):
    """Save captured text to the chosen field's vector DB and knowledge graph."""
    global captured_text
    data = await req.json()
    path_str = data.get("path")

    if path_str is None:
        captured_text = ""
        return {"status": "cancelled"}

    field_path = Path(path_str).resolve()
    if not field_path.is_dir():
        return {"error": f"Field directory not found: {field_path}"}

    # Use text from frontend (preferred, reliable across all platforms)
    text = data.get("text", "").strip()

    # Fallback: read clipboard if frontend didn't send text
    if not text:
        if not captured_text:
            captured_text = await asyncio.to_thread(_read_clipboard)
        text = captured_text

    if not text:
        return {"error": "No text to capture — copy text first, then retry"}

    try:
        if _is_single_url(text):
            asyncio.create_task(asyncio.to_thread(_add_url_capture, field_path, text.strip()))
            captured_text = ""
            return {
                "status": "success",
                "message": "Link saved — crawling it in the background",
            }
        result = await asyncio.to_thread(_add_capture_to_field, field_path, text)
        if "error" in result:
            return result
        captured_text = ""
        return {"status": "success", "message": "Captured text saved to field"}
    except Exception:
        return {"error": "Failed to save capture"}


@router.post("/api/capture/file")
async def capture_file(req: Request):
    """Index an attached file's text into the active field as a capture.

    The frontend reads file contents (UTF-8 text) and posts them here so a
    dropped attachment becomes searchable by document-mode RAG before the
    follow-up chat query runs.
    """
    server = _server()
    if not server.state.active_field:
        return {"error": "No active field"}
    data = await req.json()
    name = str(data.get("name", "attachment")).strip() or "attachment"
    content = str(data.get("content", ""))
    if not content.strip():
        return {"error": "No content to index"}
    try:
        if len(content) > 200_000:
            content = content[:200_000]
        text = f"[Attachment: {name}]\n{content}"
        result = await asyncio.to_thread(_add_capture_to_field, server.state.active_field, text)
        if "error" in result:
            return result
        return {"status": "success", "capture_id": result.get("capture_id")}
    except Exception:
        return {"error": "Failed to index field"}


@router.get("/api/fields")
async def get_fields():
    state = _server().state
    return {
        "fields": state.fields,
        "active_field": str(state.active_field) if state.active_field else None,
        "is_indexing": state.is_indexing,
        "indexing_status": state.indexing_status,
    }


@router.post("/api/fields/select_dialog")
async def select_dialog():
    """Opens a native OS folder picker."""
    folder_path = await asyncio.to_thread(_select_dir_blocking)
    if folder_path:
        return {"path": str(Path(folder_path).resolve())}
    return {"path": None}


@router.get("/api/fs/list")
async def list_fs(path: str | None = None):
    state = _server().state
    target_path = None
    if path:
        target_path = Path(path).resolve()
    else:
        if state.active_field:
            target_path = state.active_field.resolve()
        else:
            target_path = Path.home()

    if not target_path.exists():
        target_path = Path.home()

    if not target_path.is_dir():
        target_path = target_path.parent

    # Prevent listing sensitive system directories
    _SENSITIVE_PATHS = {
        Path("/etc").resolve(),
        Path("/sys").resolve(),
        Path("/proc").resolve(),
        Path("/dev").resolve(),
        Path("/boot").resolve(),
        Path("/root").resolve(),
    }
    if target_path in _SENSITIVE_PATHS:
        return {"error": "Access to this directory is restricted"}

    current_path = str(target_path)
    parent_path = str(target_path.parent) if target_path.parent != target_path else None

    items = []
    try:
        for entry in sorted(target_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            # Hide hidden files/folders by default
            if entry.name.startswith("."):
                continue
            items.append(
                {
                    "name": entry.name,
                    "path": str(entry.resolve()),
                    "type": "directory" if entry.is_dir() else "file",
                }
            )
    except Exception:
        return {"error": "Failed to list directory"}

    return {"current_path": current_path, "parent_path": parent_path, "items": items}


@router.post("/api/fields/add")
async def add_field(req: Request):
    server = _server()
    state = server.state
    data = await req.json()
    path_str = data.get("path")
    if not path_str:
        return {"error": "Path is required"}

    path = Path(path_str).resolve()
    if not path.is_dir():
        return {"error": f"Directory not found: {path}"}

    path_key = str(path)
    is_new = path_key not in state.fields
    if is_new:
        state.fields.append(path_key)

    try:
        from palimind import spaces

        spaces.create_space(path.name or "Knowledge", root=path_key, mode="link")
    except Exception:  # noqa: BLE001 - legacy endpoint must keep working
        pass

    state.active_field = path
    state.save()

    # Index only the first time this folder is selected as a field.
    # Subsequent syncs happen via the "Sync Active Field" button.
    if is_new:
        asyncio.create_task(server.background_index_field(path))
        server._on_field_changed(path)
        return {"status": "indexing", "field": path_key}
    server._on_field_changed(path)
    return {"status": "ok", "field": path_key}


@router.post("/api/fields/remove")
async def remove_field(req: Request):
    server = _server()
    state = server.state
    data = await req.json()
    path_str = data.get("path")
    if not path_str:
        return {"error": "Path is required"}

    path_key = str(Path(path_str).resolve())
    if path_key in state.fields:
        state.fields.remove(path_key)

    try:
        from palimind import spaces

        match = spaces.find_by_root(path_key)
        if match:
            spaces.delete_space(str(match["id"]), delete_files=False)
    except Exception:  # noqa: BLE001
        pass

    if state.active_field and str(state.active_field) == path_key:
        state.active_field = None
        server.update_watcher(None)

    state.save()
    server._on_field_changed(state.active_field)
    return {"status": "success"}


@router.post("/api/fields/set_active")
async def set_active_field(req: Request):
    server = _server()
    state = server.state
    data = await req.json()
    path_str = data.get("path")
    if not path_str:
        return {"error": "Path is required"}

    path = Path(path_str).resolve()
    if not path.is_dir():
        return {"error": f"Directory not found: {path}"}

    state.active_field = path
    if str(path) not in state.fields:
        state.fields.append(str(path))
    try:
        from palimind import spaces

        spaces.create_space(path.name or "Knowledge", root=str(path), mode="link")
    except Exception:  # noqa: BLE001
        pass
    state.save()
    server._on_field_changed(path)

    return {"status": "ok", "active_field": str(path)}


@router.post("/api/update")
async def api_update():
    state = _server().state
    if not state.active_field:
        return {"error": "No active field"}
    try:
        result = await asyncio.to_thread(update_index, state.active_field)

        # Fire and forget incremental graph update so we don't block the UI
        async def _build_graph():
            try:
                from palimind.config import load_config

                cfg = load_config(state.active_field)
                if not cfg.get("build_graph", True):
                    return
                ollama_url = cfg.get("ollama_base_url", "http://localhost:11434")
                light = cfg.get("light_model") or ""
                from palimind.document.graph import build_doc_graph_incremental

                await asyncio.to_thread(
                    build_doc_graph_incremental, state.active_field, ollama_url, light
                )
            except Exception as e:
                print(f"Background graph build failed: {e}")

        asyncio.create_task(_build_graph())

        return {
            "status": "success",
            "indexed_files": result.indexed_files,
            "deleted_files": result.deleted_files,
        }
    except Exception as e:
        print(f"Index update failed for {state.active_field}: {e!r}")
        return {"error": f"Failed to update index: {e}"}


@router.get("/api/files/tree")
async def get_files_tree():
    state = _server().state
    if not state.active_field:
        return {"error": "No active field"}
    tree = await asyncio.to_thread(build_file_tree, state.active_field)
    return {"tree": tree}


@router.get("/api/files/tree/sub")
async def get_file_tree_sub(path: str = ""):
    state = _server().state
    if not state.active_field:
        return {"error": "No active field"}
    children = await asyncio.to_thread(list_directory_shallow, state.active_field, path)
    return {"children": children}
