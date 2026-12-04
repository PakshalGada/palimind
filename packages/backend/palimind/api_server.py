import asyncio
import json
import os as _os
import re
import tempfile
from pathlib import Path
from typing import Any

# ── Cap native thread pools BEFORE any heavy lib (torch/onnxruntime/OpenMP)
# ── is imported. Without this, OCR/rerank/indexing can spin up dozens of
# ── worker threads that busy-wait a CPU core and wedge the API server.
for _k, _v in (
    ("OMP_NUM_THREADS", "2"),
    ("OMP_WAIT_POLICY", "PASSIVE"),
    ("OMP_PROC_BIND", "false"),
    ("MKL_NUM_THREADS", "2"),
    ("OPENBLAS_NUM_THREADS", "2"),
    ("VECLIB_MAXIMUM_THREADS", "2"),
    ("NUMEXPR_NUM_THREADS", "2"),
    # glibc defaults to up to 8 malloc arenas per core. This process carries
    # dozens of threads (uvicorn, torch/OpenMP, index workers, watchers), and
    # each arena grows to 64 MB and is never returned to the OS — the main
    # reason RSS stayed at several GB after an index run finished.
    ("MALLOC_ARENA_MAX", "4"),
):
    _os.environ.setdefault(_k, _v)


import httpx as httpx  # noqa: F401  (tests monkeypatch api_server.httpx)
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from palimind import config as _palimind_config
from palimind.agent_os.api.feed import router as routine_feed_router
from palimind.agent_os.api.v2 import router as agent_os_router
from palimind.agents.api import router as agents_router
from palimind.agents.browser_profiles_api import router as browser_profiles_router
from palimind.agents.channels_api import router as channels_router
from palimind.agents.flows_api import router as flows_router
from palimind.agents.memory_api import router as memory_router
from palimind.agents.providers_api import router as providers_router
from palimind.agents.sharing_api import router as sharing_router
from palimind.agents.tasks_api import router as agent_tasks_router
from palimind.agents.teams_api import router as teams_router
from palimind.agents.usage_api import router as usage_router
from palimind.agents.visuals_api import router as visuals_router
from palimind.agents.webhooks_api import router as webhooks_router
from palimind.api_routers.routers.automation_v2 import router as automation_v2_router
from palimind.api_routers.routers.backup import router as backup_router
from palimind.api_routers.routers.capture import router as capture_router
from palimind.api_routers.routers.chat_intel import router as chat_intel_router
from palimind.api_routers.routers.chat_stream import (
    _CHAT_STREAMS as _CHAT_STREAMS,
)
from palimind.api_routers.routers.chat_stream import (
    _STREAM_ID_RE as _STREAM_ID_RE,
)
from palimind.api_routers.routers.chat_stream import (
    _agent_scope_chat as _agent_scope_chat,
)
from palimind.api_routers.routers.chat_stream import (
    _chat_stream_response as _chat_stream_response,
)
from palimind.api_routers.routers.chat_stream import (
    _ChatStreamEntry as _ChatStreamEntry,
)
from palimind.api_routers.routers.chat_stream import (
    _register_chat_stream as _register_chat_stream,
)
from palimind.api_routers.routers.chat_stream import (
    _resolve_chat_session as _resolve_chat_session,
)
from palimind.api_routers.routers.chat_stream import (
    _tracked_chat_sse as _tracked_chat_sse,
)
from palimind.api_routers.routers.chat_stream import (
    _unregister_chat_stream as _unregister_chat_stream,
)
from palimind.api_routers.routers.chat_stream import (
    chat_coach as chat_coach,
)
from palimind.api_routers.routers.chat_stream import (
    chat_stop as chat_stop,
)
from palimind.api_routers.routers.chat_stream import (
    chat_stream as chat_stream,
)
from palimind.api_routers.routers.chat_stream import (
    compare_stream as compare_stream,
)
from palimind.api_routers.routers.chat_stream import router as chat_stream_router
from palimind.api_routers.routers.config import (
    moe_hardware_check as moe_hardware_check,  # noqa: F401
)
from palimind.api_routers.routers.config import router as config_router
from palimind.api_routers.routers.connectors import router as connectors_router
from palimind.api_routers.routers.cookbook import router as cookbook_router
from palimind.api_routers.routers.data_mode import router as data_mode_router
from palimind.api_routers.routers.desktop import router as desktop_router
from palimind.api_routers.routers.document import router as document_router
from palimind.api_routers.routers.events import events_stream as events_stream
from palimind.api_routers.routers.events import router as events_router
from palimind.api_routers.routers.events import stream_events as stream_events
from palimind.api_routers.routers.files import router as files_router
from palimind.api_routers.routers.images import router as images_router
from palimind.api_routers.routers.index_runs import router as index_runs_router
from palimind.api_routers.routers.jobs import router as jobs_router
from palimind.api_routers.routers.mcp import router as mcp_router
from palimind.api_routers.routers.media import router as media_router
from palimind.api_routers.routers.metrics import router as metrics_router
from palimind.api_routers.routers.models import router as models_router
from palimind.api_routers.routers.prompts import router as prompts_router
from palimind.api_routers.routers.remote import router as remote_router
from palimind.api_routers.routers.research import router as research_router
from palimind.api_routers.routers.search import router as search_router
from palimind.api_routers.routers.sessions import (
    _run_agent_and_record as _run_agent_and_record,
)
from palimind.api_routers.routers.sessions import (
    create_session as create_session,
)
from palimind.api_routers.routers.sessions import (
    delete_message as delete_message,
)
from palimind.api_routers.routers.sessions import (
    delete_session_message_by_id as delete_session_message_by_id,
)
from palimind.api_routers.routers.sessions import (
    edit_session_message as edit_session_message,
)
from palimind.api_routers.routers.sessions import (
    fork_message_endpoint as fork_message_endpoint,
)
from palimind.api_routers.routers.sessions import (
    get_sessions as get_sessions,
)
from palimind.api_routers.routers.sessions import (
    list_message_reactions as list_message_reactions,
)
from palimind.api_routers.routers.sessions import (
    mark_session_read as mark_session_read,
)
from palimind.api_routers.routers.sessions import (
    pin_session_endpoint as pin_session_endpoint,
)
from palimind.api_routers.routers.sessions import (
    prepare_regenerate as prepare_regenerate,
)
from palimind.api_routers.routers.sessions import (
    remove_session as remove_session,
)
from palimind.api_routers.routers.sessions import (
    rename_session_endpoint as rename_session_endpoint,
)
from palimind.api_routers.routers.sessions import router as sessions_router
from palimind.api_routers.routers.sessions import (
    search_sessions as search_sessions,
)
from palimind.api_routers.routers.sessions import (
    set_active_session as set_active_session,
)
from palimind.api_routers.routers.sessions import (
    switch_branch_endpoint as switch_branch_endpoint,
)
from palimind.api_routers.routers.sessions import (
    toggle_message_reaction as toggle_message_reaction,
)
from palimind.api_routers.routers.sessions import (
    truncate_session as truncate_session,
)
from palimind.api_routers.routers.settings import (
    _OPENCODE_BASE_URL as _OPENCODE_BASE_URL,
)
from palimind.api_routers.routers.settings import (
    _OPENCODE_KEY_PROBE_MODEL as _OPENCODE_KEY_PROBE_MODEL,
)
from palimind.api_routers.routers.settings import (
    VOICE_STT_OPTIONS as VOICE_STT_OPTIONS,
)
from palimind.api_routers.routers.settings import (
    _probe_opencode_key as _probe_opencode_key,
)
from palimind.api_routers.routers.settings import (
    delete_opencode_key as delete_opencode_key,
)
from palimind.api_routers.routers.settings import (
    get_opencode_key as get_opencode_key,
)
from palimind.api_routers.routers.settings import (
    get_voice_settings as get_voice_settings,
)
from palimind.api_routers.routers.settings import router as settings_router
from palimind.api_routers.routers.settings import (
    setup_status_endpoint as setup_status_endpoint,
)
from palimind.api_routers.routers.settings import (
    update_voice_settings as update_voice_settings,
)
from palimind.api_routers.routers.spaces import router as spaces_router
from palimind.api_routers.routers.tasks import router as tasks_router
from palimind.api_routers.routers.uploads import router as uploads_router
from palimind.api_routers.routers.vault import router as vault_router
from palimind.api_routers.routers.voice import router as voice_router
from palimind.api_routers.routers.workspace import (
    _add_capture_to_field as _add_capture_to_field,
)
from palimind.api_routers.routers.workspace import (
    _add_url_capture as _add_url_capture,
)
from palimind.api_routers.routers.workspace import (
    _is_single_url as _is_single_url,
)
from palimind.api_routers.routers.workspace import (
    _read_clipboard as _read_clipboard,
)
from palimind.api_routers.routers.workspace import (
    _select_dir_blocking as _select_dir_blocking,
)
from palimind.api_routers.routers.workspace import (
    add_field as add_field,
)
from palimind.api_routers.routers.workspace import (
    api_update as api_update,
)
from palimind.api_routers.routers.workspace import (
    build_file_tree as build_file_tree,
)
from palimind.api_routers.routers.workspace import (
    capture_file as capture_file,
)
from palimind.api_routers.routers.workspace import (
    get_fields as get_fields,
)
from palimind.api_routers.routers.workspace import (
    get_file_tree_sub as get_file_tree_sub,
)
from palimind.api_routers.routers.workspace import (
    get_files_tree as get_files_tree,
)
from palimind.api_routers.routers.workspace import (
    list_directory_shallow as list_directory_shallow,
)
from palimind.api_routers.routers.workspace import (
    list_fs as list_fs,
)
from palimind.api_routers.routers.workspace import (
    remove_field as remove_field,
)
from palimind.api_routers.routers.workspace import router as workspace_router
from palimind.api_routers.routers.workspace import (
    select_dialog as select_dialog,
)
from palimind.api_routers.routers.workspace import (
    select_field as select_field,
)
from palimind.api_routers.routers.workspace import (
    set_active_field as set_active_field,
)
from palimind.api_routers.runtime import (
    _fetch_ollama_models_blocking as _fetch_ollama_models_blocking,
)
from palimind.api_routers.runtime import (
    _on_field_changed as _on_field_changed,
)
from palimind.api_routers.runtime import (
    background_index_field as background_index_field,
)
from palimind.api_routers.runtime import (
    broadcast_event as broadcast_event,
)
from palimind.api_routers.runtime import (
    handle_watcher_change as handle_watcher_change,
)
from palimind.api_routers.runtime import (
    update_watcher as update_watcher,
)
from palimind.artifacts.api import router as artifacts_router
from palimind.artifacts.chat_bundle_api import router as chat_bundle_router
from palimind.artifacts.office_api import router as office_router
from palimind.document.stream import document_mode_stream as document_mode_stream
from palimind.llm.stream import (
    deep_research_mode_stream as deep_research_mode_stream,
)
from palimind.llm.stream import llm_mode_stream as llm_mode_stream
from palimind.llm.stream import moe_mode_stream as moe_mode_stream
from palimind.metrics import MetricsMiddleware
from palimind.openai_compat import router as openai_router
from palimind.projects.api import router as projects_router
from palimind.security.auth import install_auth
from palimind.security.tokens import get_api_token
from palimind.server_boot import detach_stdio as _detach_stdio
from palimind.server_boot import install_parent_watchdog as _install_parent_watchdog
from palimind.workflows.api import router as workflows_router

# `@agent-name` mention anywhere in a chat turn. Emails (a@b) do not match
# because the `@` must follow whitespace or the start of the message.
_AGENT_MENTION_RE = re.compile(r"(^|\s)@([A-Za-z0-9][A-Za-z0-9_-]*)")


def _split_agent_mention(text: str) -> tuple[str | None, str]:
    """Return (mentioned agent name, input without the mention token)."""
    match = _AGENT_MENTION_RE.search(text or "")
    if not match:
        return None, text
    name = match.group(2).strip()
    stripped = (text[: match.start()] + text[match.end() :]).strip()
    return name or None, stripped


app = FastAPI(title="Palimind V2 API")

# CORS is limited to loopback origins. The UI is normally same-origin; the
# extra ports cover `vite` dev servers. Never allow `*` with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Every /api/* and /v1/* request must present the per-install bearer token.
# Loading /ui sets an HttpOnly same-origin cookie so the browser app (and
# EventSource) authenticates automatically.
install_auth(
    app,
    token_provider=get_api_token,
    protected_prefixes=("/api", "/v1"),
    cookie_path_prefix="/ui",
    # OAuth providers redirect the browser here without our bearer token; the
    # one-time state value authenticates the callback instead.
    public_paths={"/api/connectors/oauth/callback"},
)
app.add_middleware(MetricsMiddleware)

app.include_router(teams_router)
if _os.environ.get("PALIMIND_AGENTS_V2", "1").strip().lower() not in ("0", "false", "off"):
    app.include_router(agent_os_router)
    app.include_router(routine_feed_router)
app.include_router(agents_router)
app.include_router(agent_tasks_router)
app.include_router(channels_router)
app.include_router(browser_profiles_router)
app.include_router(providers_router)
app.include_router(flows_router)
app.include_router(usage_router)
app.include_router(memory_router)
app.include_router(sharing_router)
app.include_router(visuals_router)
app.include_router(webhooks_router)
app.include_router(projects_router)
app.include_router(artifacts_router)
app.include_router(office_router)
app.include_router(chat_bundle_router)
app.include_router(openai_router)
app.include_router(workflows_router)
app.include_router(uploads_router)
app.include_router(vault_router)
app.include_router(remote_router)
app.include_router(connectors_router)
app.include_router(automation_v2_router)
app.include_router(tasks_router)
app.include_router(research_router)
app.include_router(search_router)
app.include_router(prompts_router)
app.include_router(mcp_router)
app.include_router(index_runs_router)
app.include_router(images_router)
app.include_router(jobs_router)
app.include_router(document_router)
app.include_router(spaces_router)
app.include_router(capture_router)
app.include_router(chat_intel_router)
app.include_router(data_mode_router)
app.include_router(files_router)
app.include_router(cookbook_router)
app.include_router(desktop_router)
app.include_router(config_router)
app.include_router(backup_router)
app.include_router(media_router)
app.include_router(metrics_router)
app.include_router(models_router)
app.include_router(voice_router)
app.include_router(workspace_router)
app.include_router(sessions_router)
app.include_router(events_router)
app.include_router(chat_stream_router)
app.include_router(settings_router)


# Built frontend lives at packages/frontend/dist (repo layout: backend package
# sits two levels deeper). Fall back to the legacy sibling layout if present.
_FRONTEND_ROOTS = [
    Path(__file__).parent.parent.parent / "frontend" / "dist",
    Path(__file__).parent.parent / "frontend" / "dist",
]
_UI_ENV = _os.environ.get("PALIMIND_UI_DIR", "").strip()
if _UI_ENV:
    _FRONTEND_ROOTS.insert(0, Path(_UI_ENV))
UI_DIR = next((p for p in _FRONTEND_ROOTS if p.exists()), _FRONTEND_ROOTS[0])


class SPAStaticFiles(StaticFiles):
    """Serve index.html for unknown paths so the SPA can route client-side."""

    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException:
            response = None
        if response is None:
            # File/dir not found → fall back to the SPA entry point
            response = await super().get_response("index.html", scope)
        # Never cache HTML: the webview would otherwise keep the stale
        # index.html that references old hashed bundles that no longer exist,
        # leaving the app blank/broken after a frontend rebuild.
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response


@app.get("/client", response_class=HTMLResponse, include_in_schema=False)
async def thin_web_client() -> HTMLResponse:
    """Public HTML shell for phones/tablets; API calls still need the token."""
    from palimind.web_client import CLIENT_HTML

    return HTMLResponse(CLIENT_HTML, headers={"Cache-Control": "no-store"})


if UI_DIR.exists():
    app.mount("/ui", SPAStaticFiles(directory=UI_DIR, html=True), name="ui")


# -- Global State & Config --
# Single source of truth with palimind.config so the server writes the same
# file load_global_config() reads (tests monkeypatch this module attribute).
GLOBAL_CONFIG_PATH = _palimind_config.GLOBAL_CONFIG_PATH


def _write_global_config(data: dict) -> None:
    """Atomically replace the global config file.

    Written to a temp file in the same directory and swapped in with
    ``os.replace`` so a crash mid-write never leaves a truncated JSON file.
    """
    path = Path(GLOBAL_CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with _os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2))
            fh.flush()
            _os.fsync(fh.fileno())
        _os.replace(tmp, path)
    except BaseException:
        try:
            _os.unlink(tmp)
        except OSError:
            pass
        raise


class AppState:
    active_field: Path | None = None
    active_space_id: str | None = None
    fields: list[str] = []
    loop: asyncio.AbstractEventLoop | None = None
    watcher: Any = None
    maintenance_task: Any = None
    is_indexing: bool = False
    indexing_status: str = ""

    def load(self):
        if GLOBAL_CONFIG_PATH.exists():
            try:
                data = json.loads(GLOBAL_CONFIG_PATH.read_text("utf-8"))
                self.fields = data.get("fields", [])
                self.active_space_id = data.get("active_space_id") or None
                active = data.get("active_field")
                if active and Path(active).exists():
                    self.active_field = Path(active)
            except Exception:
                pass

    def save(self):
        _write_global_config(
            {
                "fields": self.fields,
                "active_field": str(self.active_field) if self.active_field else None,
                "active_space_id": self.active_space_id,
            }
        )


state = AppState()
state.load()


def _agent_chat_root(agent_id: str) -> Path:
    """Per-agent private store (sessions, config) under the agents folder."""
    from palimind.agents.chat import agent_session_root

    return agent_session_root(agent_id)


_agent_sessions_seeded: set[str] = set()


def _ensure_agent_sessions(agent_id: str) -> None:
    """Give each agent its own session store, seeded from its chat log.

    Agents keep their own conversation history. On first use we migrate the
    legacy per-agent chat log into a session so nothing is lost.
    """
    if not agent_id or agent_id in _agent_sessions_seeded:
        return
    _agent_sessions_seeded.add(agent_id)
    root = _agent_chat_root(agent_id)
    try:
        from palimind.memory.session_store import (
            append_message_to_session,
            get_sessions_index_file,
            has_session_data,
            load_sessions,
        )

        if get_sessions_index_file(root).exists() or has_session_data(root):
            return
        from palimind.agents.chat import read_chat

        history = read_chat(agent_id)
        if not history:
            return
        # load_sessions creates the agent's default session on first use.
        data = load_sessions(root)
        session_id = data.get("active_session_id")
        if not session_id:
            return
        for message in history:
            role = "system" if str(message.get("role")) == "agent" else "user"
            content = str(message.get("content", "") or "")
            if content:
                append_message_to_session(root, session_id, role, content)
    except Exception as e:
        print(f"[agents] failed to seed sessions for {agent_id}: {e}")


def _chat_root(scope: str) -> Path | None:
    """Resolve the session/config root for a chat scope.

    ``scope="chat"`` uses a global, knowledge-base-independent store under the
    user's home directory. ``scope="agent:<id>"`` uses that agent's own store
    so its conversations are kept entirely separate from global/field chat.
    ``scope="project:<id>"`` uses the project's private folder, which also holds
    its isolated index and artifacts. ``scope="field"`` (default) uses the
    active knowledge base.
    """
    if scope == "chat":
        return Path.home()
    if scope.startswith("agent:"):
        agent_id = scope.split(":", 1)[1].strip()
        return _agent_chat_root(agent_id) if agent_id else None
    if scope.startswith("project:"):
        project_id = scope.split(":", 1)[1].strip()
        if not project_id:
            return None
        try:
            from palimind.projects import kb
            from palimind.projects.store import get_project

            if get_project(project_id) is None:
                return None
            return kb.ensure_project_storage(project_id)
        except ValueError:
            return None
    return state.active_field


def _global_chat_config() -> dict:
    """Config for global chat scope — merges persisted global settings into defaults."""
    from palimind.config import load_global_config

    return load_global_config()


@app.on_event("startup")
async def startup_event():
    state.loop = asyncio.get_running_loop()

    from palimind.agents.catalog import migrate_field_agents, migrate_field_chats
    from palimind.agents.goals import start_runner
    from palimind.agents.registry import set_registry_field
    from palimind.agents.run_journal import recover_interrupted
    from palimind.agents.runtime import record_run
    from palimind.agents.scheduler import start_scheduler

    # Promote journals left behind by a crash into normal "interrupted" run
    # history instead of silently losing those runs.
    try:
        await asyncio.to_thread(recover_interrupted, record_run)
    except Exception as exc:  # noqa: BLE001
        print(f"[agents] run-journal recovery failed: {exc}")

    # Durable v2 deliveries: anything still starting/running after a restart
    # is interrupted unless its run is genuinely active in this process.
    try:
        from palimind.agent_os.store import deliveries as delivery_store
        from palimind.agent_os.store import runs as agent_run_store

        active = {
            run.id
            for run in agent_run_store.list_runs(status="running,waiting", limit=1000)
        }
        recovered_deliveries = await asyncio.to_thread(
            delivery_store.recover_orphans, active
        )
        if recovered_deliveries:
            print(
                f"[agents] {len(recovered_deliveries)} delivery record(s) marked interrupted"
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[agents] delivery recovery failed: {exc}")

    # Checkpoints written by a previous process are ``running`` but nothing is
    # actually in flight at startup. Mark them resumable so the UI/API can
    # continue them instead of pretending they are still active.
    try:
        from palimind.agents import run_state as run_state_mod

        recovered_states = await asyncio.to_thread(run_state_mod.recover_interrupted)
        if recovered_states:
            print(f"[agents] {len(recovered_states)} run checkpoint(s) marked resumable")
    except Exception as exc:  # noqa: BLE001
        print(f"[agents] run-state recovery failed: {exc}")

    roots = list(state.fields)
    if state.active_field and state.active_field not in roots:
        roots.append(state.active_field)
    try:
        from palimind import spaces as spaces_mod

        adopted = await asyncio.to_thread(spaces_mod.migrate_legacy_fields, roots)
        if adopted:
            print(f"[spaces] adopted {adopted} existing folder(s)")
        active_space = spaces_mod.get_space(state.active_space_id or "")
        if active_space is None:
            active_space = spaces_mod.ensure_active_space()
        elif state.active_field is None:
            spaces_mod.set_active_space(str(active_space["id"]))
        if active_space and state.active_field is None:
            state.active_field = Path(str(active_space["root"]))
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] space migration failed: {exc}")
    migrate_field_agents([Path(r) for r in roots])
    migrate_field_chats([Path(r) for r in roots])

    # Canvas was retired in favour of artifacts; carry any existing documents
    # into the global artifact library once.
    try:
        from palimind.artifacts.registry import migrate_canvas_documents

        await asyncio.to_thread(migrate_canvas_documents)
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] canvas → artifact migration failed: {exc}")

    set_registry_field(state.active_field)
    if state.active_field is not None:
        try:
            from palimind.ask.warm import schedule_warm

            schedule_warm(state.active_field)
        except Exception:  # noqa: BLE001 - warming is optional
            pass
    try:
        from palimind.agents import threads

        created = await asyncio.to_thread(threads.ensure_all_chat_threads)
        if created:
            print(f"[agents] created {created} chat thread(s)")
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] agent thread backfill failed: {exc}")
    try:
        from palimind.agents.schedule_migration import migrate_agent_schedules

        migrated_schedules = await asyncio.to_thread(migrate_agent_schedules)
        if migrated_schedules:
            print(f"[agents] moved {migrated_schedules} agent schedule(s) to routines")
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] agent schedule migration failed: {exc}")
    try:
        from palimind.agents.lifecycle import remove_legacy_presets

        await asyncio.to_thread(remove_legacy_presets)
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] preset cleanup failed: {exc}")
    start_scheduler(state.loop)
    start_runner()
    try:
        from palimind.agent_os.daemon import daemon as agent_os_daemon

        await agent_os_daemon.start()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] agent_os daemon failed: {exc}")
    try:
        from palimind.jobs import start_runner as start_job_runner

        await start_job_runner()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] durable job runner failed: {exc}")
    try:
        from palimind.spaces import maintenance

        state.maintenance_task = maintenance.start_maintenance(state.loop)
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] source maintenance failed: {exc}")
    try:
        from palimind.agents.queue import start_queue_runner

        start_queue_runner()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] queue runner failed: {exc}")
    try:
        from palimind import settings as _settings
        from palimind.agents import automation
        from palimind.agents.registry import get_registry as _get_registry

        if _settings.AGENT_AUTOMATION_ENABLE and any(
            bool(getattr(defn, "allow_automation", False)) for defn in _get_registry().all()
        ):
            automation.start_server()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] automation listener failed: {exc}")

    if state.active_field:
        # Surface embedding/index mismatches at startup instead of letting
        # semantic search silently degrade to keyword-only.
        try:
            from palimind.config import load_config
            from palimind.storage.vector_store import index_compatibility_error

            cfg = load_config(state.active_field)
            problem = index_compatibility_error(
                state.active_field,
                expected_model=cfg.get("embed_model"),
                expected_dim=cfg.get("embed_dim"),
            )
            if problem:
                import logging

                logging.getLogger("palimind.api_server").error(
                    "Vector index incompatible: %s", problem
                )
            # A stale chunk layout is safe to query but misses the newer
            # child-chunk/page/summary improvements until the next Sync.
            from palimind.storage.vector_store import read_stamp

            stamp = read_stamp(state.active_field) or {}
            stamped_chunker = int(stamp.get("chunker") or 1)
            configured_chunker = int(cfg.get("chunker_version") or 1)
            if stamped_chunker != configured_chunker:
                import logging

                logging.getLogger("palimind.api_server").warning(
                    "Chunk layout changed (v%s -> v%s); run Sync to rebuild the index.",
                    stamped_chunker,
                    configured_chunker,
                )
            # Warm the embedding model off the startup critical path so the
            # first RAG query does not pay model-load latency.
            try:
                from palimind.core.embedder import prewarm_model

                asyncio.create_task(
                    asyncio.to_thread(
                        prewarm_model,
                        cfg.get("ollama_base_url", ""),
                        cfg.get("embed_model", ""),
                    )
                )
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            print(f"[startup] index compatibility check failed: {exc}")
        update_watcher(state.active_field)


@app.on_event("shutdown")
async def shutdown_event():
    from palimind.agents.goals import stop_runner
    from palimind.agents.queue import stop_queue_runner
    from palimind.agents.scheduler import stop_scheduler

    task = getattr(state, "maintenance_task", None)
    if task is not None:
        stop_event = getattr(task, "_palimind_stop", None)
        if stop_event is not None:
            stop_event.set()
        task.cancel()
        state.maintenance_task = None
    stop_scheduler()
    stop_runner()
    try:
        from palimind.jobs import stop_runner as stop_job_runner

        await stop_job_runner()
    except Exception:
        pass
    try:
        stop_queue_runner()
    except Exception:
        pass
    try:
        from palimind.agents import automation

        automation.stop_server()
    except Exception:
        pass
    try:
        from palimind.agent_os.daemon import daemon as agent_os_daemon

        await agent_os_daemon.stop()
    except Exception:
        pass
    if state.watcher:
        try:
            state.watcher.stop()
        except Exception:
            pass


@app.get("/")
async def root():
    """Root — points at the UI and health endpoints."""
    return {
        "status": "ok",
        "app": "Palimind",
        "ui": "/ui",
        "health": "/health",
        "ready": "/ready",
    }


@app.get("/health")
async def health_check():
    """Liveness probe (used by the Tauri shell, Docker, and scripts)."""
    return {"status": "ok", "app": "Palimind"}


@app.get("/ready")
async def readiness_check():
    """Readiness probe: reports whether the UI bundle is served."""
    return {"status": "ok" if UI_DIR.exists() else "degraded", "ui_served": UI_DIR.exists()}


def run_server(port: int = 8000, host: str | None = None):
    _detach_stdio()
    _install_parent_watchdog()
    if host is None:
        from palimind.settings import SERVER_HOST

        host = SERVER_HOST
    from palimind.deploy import from_env, validate_or_exit

    validate_or_exit(from_env(host=host, port=port))
    status = 0
    try:
        uvicorn.run(
            "palimind.api_server:app",
            host=host,
            port=port,
            # A stuck index/OCR request must not hold the shutdown forever:
            # closing the app should always win over in-flight work.
            timeout_graceful_shutdown=5,
        )
    except BaseException:
        status = 1
        raise
    finally:
        # Indexing and OCR run in non-daemon worker threads; uvicorn's
        # graceful stop does not wait for them, and native pools can keep the
        # interpreter alive indefinitely. Exit hard so no CPU-spinning,
        # socket-holding process is ever left behind.
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
        _os._exit(status)


if __name__ == "__main__":
    import argparse

    from palimind.settings import SERVER_HOST

    parser = argparse.ArgumentParser(description="Palimind API server")
    parser.add_argument("--host", default=SERVER_HOST)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)
