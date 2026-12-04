# Agents v2 — release notes

The Agents section has been rebuilt as Agent OS: a local-first work system built
around **Goal → Task → Run → Review**.

## What shipped

- **Agent domain and turn engine** — durable agents, threads, runs, provider
  adapters, typed tool boundary, cancellation and replayable events.
- **Control plane** — one Control Room, one inbox, Agent Home, live SSE status.
- **Work graph** — goals, tasks, task runs, outcome reviews, review decisions,
  work board/list/calendar/timeline and task detail.
- **Policy and autonomy** — action classes, protected paths, hard blocks,
  allow/ask/block matrix, scopes, edit-before-run, audit and budgets.
- **Proactive work** — schedule, watcher, webhook, event and manual triggers;
  standing goals; quiet hours; missed-run policies; daemon lifecycle contract.
- **Desk and Teach** — workspace/browser/desktop frame, action log, artifacts,
  takeover and stop; workflow recording, draft inference, dry-run, save and
  replay.
- **Groups and memory** — teams/channels, shared timelines, task ownership,
  parent/child handoff with evidence, memory editor and learned-preference
  confirmation queue.
- **Agent intelligence** — one tool surface shared with the legacy runtime,
  a product-level conduct contract, progressive skills, essential vs searchable
  memory, tool discovery with per-tool guidance, bounded context, and real
  usage records. See [`agent-intelligence.md`](../agent-intelligence.md).

## Feature flags

| Flag | Default | Meaning |
|---|---|---|
| `VITE_PALIMIND_AGENTS_V2` | `1` | Frontend uses the v2 Agents shell. Set `0` for the legacy escape hatch. |
| `PALIMIND_AGENTS_V2` | `1` | Reported by `/api/v2/health` and `/api/v2/compat/status`. |
| `PALIMIND_AGENTS_V1` | `1` | Legacy `/api/agents` routes remain available during cutover. |
| `PALIMIND_TRIGGERS` | `1` | Background trigger loop. Set `0` for tests or frozen instances. |

## Migration

Dry run first:

```bash
curl -X POST http://127.0.0.1:8000/api/v2/agents/import-legacy \
  -H 'Content-Type: application/json' \
  -d '{"dry_run": true}'
```

The importer covers agents, chats, runs, goals, tasks, queue items, routines,
teams, channels, messages and memory. A real import:

1. takes a consistent SQLite backup under `~/.palimind/backups/`;
2. imports inside the existing state database;
3. records idempotency markers in `agent_os_imports`;
4. restores the backup automatically if anything fails.

Re-running is safe. Migration status is available at
`GET /api/v2/migration/status`.

## Compatibility

- `/api/agents` remains mounted for one release.
- `/api/v2` is the new contract.
- `compat/v1_adapter.py` provides a v1-shaped agent record and flag state.
- The main Chat `@agent` mention path and OpenAI-compatible `/v1` endpoints are
  unchanged.

## Benchmarks

Deterministic scenarios live in
`packages/backend/tests/test_agent_os_benchmark.py`:

```bash
cd packages/backend
python -m pytest tests/test_agent_os_benchmark.py -q
```

Covered: standing goal, inbox triage, policy safety, desk research, teach and
replay, multi-agent handoff, offline execution. A live-provider run should be a
separate integration job.

## Release gate

```bash
npm run build --prefix packages/frontend
npm test --prefix packages/frontend
cd packages/backend && python -m pytest tests/test_agent_os_*.py tests/test_agent_api.py tests/test_event_replay.py -q
npm run check:mono
```

The legacy UI can be disabled after one release and a successful migration
report.
