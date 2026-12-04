# Agent intelligence layer

This document records the work that closes the behavioural gap between
PaliMind agents and OpenBot-style teammates. It is deliberately about the
harness, not the model: the same local model behaves noticeably better when it
gets a small tool surface, a precise conduct contract, skills it can read on
demand, stable memory, and bounded context.

## What changed

### 1. One tool surface for both runtimes

- `packages/backend/palimind/agents/tools/legacy_bridge.py` adapts every
  legacy `TOOL_REGISTRY` entry to the typed `Tool` contract and merges it into
  `agents.tools.get_registry()`.
- Agent OS v2 no longer resolves packs against a 12-tool registry. Measured
  coverage after the change:

  | Pack | Tools |
  |---|---:|
  | research | 19 |
  | code | 16 |
  | data | 12 |
  | web | 12 |
  | office | 9 |
  | media | 6 |
  | desktop | 9 |
  | auto | 151 |

- Execution stays single-path: the adapter calls the legacy `call_tool`
  entrypoint, so argument coercion, sandboxing, timeouts, audit and MCP/user
  tools are unchanged.
- `PALIMIND_TOOL_BRIDGE=0` disables the merge for a frozen instance.

### 2. A product-level conduct contract

`packages/backend/palimind/agents/conduct.py` is the shared instruction block
for the legacy runtime and Agent OS v2. It covers:

- shortest complete answer, lead with the result, no filler or recaps;
- evidence before "done", and honest drafted/waiting/blocked states;
- ask before irreversible actions; one clear question when blocked;
- untrusted content and secret handling;
- early delegation, standalone briefs, and the
  `Status / Result / Evidence / Unblock` reply format;
- waits and routines instead of polling; quiet completion;
- stop/cancel behaviour.

### 3. Collaboration tools in every pack

`list_agents_compact`, `read_agent`, `send_message`, `start_task`,
`interrupt_agent`, `attach_files_to_response` and `react_to_user_message` are
now available in every tool pack. Agent OS v2 agents appear in the agent list,
and a message or task aimed at a v2 agent becomes a durable v2 task instead of
silently failing. When the task finishes, its result is delivered back into the
caller's thread as a teammate message, so the requester can act on it in a
later turn. `interrupt_agent` stops the target's running v2 runs when it is a
v2 agent.

### 4. Progressive skills

- `agents/skills.py` now has `skill_index()` and `read_skill()`.
- The prompt carries only `id — name — description`.
- A new `read_skill` tool loads the body when the task matches.
- A skill can still contribute tools; v2 now expands `capabilities.skills`
  through `skill_tools()`.

Full skill instructions are no longer concatenated into every prompt.

### 5. Essential vs searchable memory

- `append_memory(..., essential=True)` and `essential_memories()` split stable
  context from recall.
- Essential entries get an 8 KB prompt budget; searchable entries are recalled
  per request and de-duplicated.
- Agent OS v2 agents (which live in the state database, not the legacy catalog)
  now get a stable per-agent memory file instead of silently having no memory.

### 6. Tool discovery and guidance

- v2 exposes `tool_search`, `tool_describe`, `tool_call` and `read_skill` as
  virtual tools.
- The legacy registry gains `tool_describe` and `read_skill`; `tool_search` now
  points at direct invocation.
- `agents/tool_guidance.py` holds short operational guidance for browser,
  shell, files, memory, skills, tasks, delegation and desktop tools. It is
  loaded only by `tool_describe`.
- v2 caps the visible schema set at `PALIMIND_AGENT_SCHEMA_LIMIT` (default 24)
  and selects by the current request. Discovery still reaches the rest.

### 7. Groups, hidden agents, sections and side questions

- `POST /api/v2/groups/{id}/route` selects one owner deterministically:
  explicit recipient, existing task, reply author, the sole open task, the sole
  available member, then the lead. Only the lead case needs a model decision.
- `POST /api/v2/groups/{id}/dispatch` posts a channel message, routes it, and
  creates one queued task for the owner. The task result is posted back to the
  channel; sibling tasks sharing a `request_id` are aggregated into one reply.
- Group commands accept `operation_id`; a message or task is created once and
  a retry returns the first result.
- Task metadata carries a `revision`. Reassignment increments it, `assign`
  rejects a stale `expected_revision`, and a run from the old owner cannot
  finalize the corrected task.
- Agents have `hidden_at` and `section_id`. Hidden agents disappear from the
  roster, refuse chat/task/side-question work, and keep their data until
  unhidden. Sections support list/create/rename/delete and assignment.
- `POST /api/v2/agents/{id}/side-questions` answers from the profile and the
  recent chat with no tools and no transcript write.

### 8. Local credential vault

- `security/vault.py` stores logins, contacts, notes and payment cards in one
  AES-GCM envelope under `~/.palimind/vault.json`, with a `0600` key file.
- Cards are Luhn-validated, derive brand/last4/expiry, and are masked in every
  list/get response. `browser_fill_card` types number, expiry, CVV and name and
  returns only the last four digits.
- `vault_list` returns labels, sites and usernames only; a password is never a
  tool result.
- `browser_fill_login` types a saved username/password into refs from a fresh
  snapshot and returns only a success line.
- `POST/GET/PATCH/DELETE /api/vault/items` let the user add or change a login;
  the API never returns the password.
- Payment cards are deliberately out of scope for this pass.

### 9. Visual replies in v2

- `html_render` is available to every agent. Its result is parsed by the engine
  and stored as a `kind: "visual"` attachment on the assistant message with the
  title, height and tokenized `/api/visuals/...` URL.
- The v2 chat renders the visual in the same opaque-origin sandbox as the
  legacy shell (`allow-scripts allow-forms`), with a clamped height and caption.
- An answer that only contains a visual still saves a message, using the visual
  title as content.

### 10. Provider accounts and model catalog

- `agents/providers/accounts.py` stores account metadata in
  `~/.palimind/provider_accounts.json` and each key in a `0600` file.
- `AgentModel.account_id` selects an account per agent; the engine activates it
  in a run-scoped context so concurrent runs do not mutate environment.
- Ollama and OpenAI-compatible adapters read the account endpoint/key from that
  context.
- CLI accounts are isolated: each account gets a `0700` config directory, and
  the adapter environment receives `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, or
  `XDG_CONFIG_HOME` plus `PALIMIND_PROVIDER_ACCOUNT` and any account env.
  Account-backed providers are instantiated fresh instead of sharing a cached
  process.
- `GET /api/v2/models` merges live models from every available adapter with
  account-declared models.
- `GET/POST/PATCH/DELETE /api/v2/provider-accounts` manage accounts; responses
  never include the key.
- The agent settings UI has an Account selector next to provider/model/effort.

### 11. Remote host contract

- `/api/remote/v1/capabilities` advertises `palimind-remote` version 1.0 and the
  supported capabilities; a client can request a subset and an unsupported
  major version gets a 400.
- The contract covers agent status, sessions, messages (with `wait=true`),
  SSE events with replay, tasks and review approvals/questions.
- Per-agent roles are `none`, `view`, `chat`, `manage`. A request with
  `X-PaliMind-Member` (or `?member=`) gets that role; no member means owner.
  View reads, chat writes sessions/messages, manage resolves reviews; only the
  owner can change roles. Agent lists, tasks, reviews and SSE events are
  filtered to visible agents.
- It uses the existing per-install bearer auth and loopback/remote policy; no
  separate account service or telemetry.

### 12. Cross-platform Computer Use

- `agents/tools/desktop/driver.py` defines one `DesktopDriver` protocol:
  `status`, `list_apps`, `snapshot`, `find`, `act`, `screenshot`, `launch`,
  `close`, `release_input`.
- Backends: Linux AT-SPI (existing native client), macOS `osascript` +
  `screencapture`, Windows PowerShell + `System.Windows.Forms`, and a fake
  driver for deterministic tests.
- `PALIMIND_DESKTOP_DRIVER=fake|linux|macos|windows|unavailable` overrides
  discovery; otherwise the platform chooses.
- The desktop tools use the driver for status/apps/observe/act/launch/close/
  screenshot when the active backend is not Linux, keeping the same policy,
  approval and disabled checks.

### 13. Remote desktop streaming

- `agents/remote_desktop.py` owns ephemeral sessions: start, stop, status,
  per-agent stop, and frame capture.
- `/api/remote/v1/agents/{id}/desktop/stream` starts one session (manage),
  `/desktop/stream/{id}/frame` returns a PNG (view), and DELETE stops it.
- `/desktop/stream/{id}/ws?mode=host|viewer` is the binary transport: a host
  publishes frames, viewers subscribe, and each viewer has a bounded queue
  (oldest frame dropped under backpressure). `mode=host` needs `manage`;
  `mode=viewer` needs `view`.
- Frames are compressed to JPEG by default (WebP optional) and paced at
  `PALIMIND_DESKTOP_FRAME_FPS` (default 10) with
  `PALIMIND_DESKTOP_FRAME_FORMAT` and `PALIMIND_DESKTOP_FRAME_QUALITY`. The
  binary socket and `/frame` endpoint advertise the codec via the session
  `format` and `Content-Type`.
- Computer Use must be enabled; the frame transport is the active driver's
  screenshot path. Tests inject `FakeStreamTransport` and use the fake driver.

### 14. Remote relay and accounts

- `agents/remote_relay.py` selects an `http` or `webrtc` transport. WebRTC is
  available when `PALIMIND_WEBRTC_RELAY_URL` is set and returns signaling URL,
  ICE/TURN servers and a short-lived signed session token.
- Signaling: `POST /relay/session/{id}/offer|answer|ice|frame` and the matching
  GET/poll routes, plus a WebSocket at `/relay/session/{id}/ws` that broadcasts
  offers, answers, ICE candidates and base64 media frames between peers.
- HTTP relay sessions point at the existing `/api/remote/v1` API and SSE feed.
- `/api/remote/v1/relay/session` requires `view` on the agent; closing is
  limited to the session's member.
- Account service: `PALIMIND_ACCOUNT_SERVICE=local` uses a bundled local store
  with one-time invites, member sessions, expiry and revocation. Set
  `PALIMIND_ACCOUNT_SERVICE_URL` for a pluggable HTTP boundary instead. Neither
  receives chat, files or workspace paths.
- Local API: `POST /accounts/invite`, `POST /accounts/redeem`,
  `POST /accounts/validate`, `POST /accounts/revoke`, `GET /accounts`.
  Only hashes of invite codes and session tokens are stored (`0600` file).
  `FakeAccountTransport` keeps the HTTP boundary deterministic.

### 15. Connectors

- `agents/connectors.py` is one provider boundary for:
  - **GitHub**: device-flow start/poll, 0600 token store, repository search,
    installation-token helper.
  - **1Password**: `op` CLI status, login metadata, internal password read.
  - **Bitwarden**: `bw` CLI status, login metadata, internal password read.
- Agent/API reads return metadata only; secrets stay in the connector store or
  CLI session. `redact()` scrubs GitHub tokens and bearer values from errors.
- `browser_fill_connector_login` reads the password internally and types it into
  refs from a fresh snapshot; the tool result never contains the secret.
  `browser_list_connector_logins` returns only id/title/username/site.
- `GET /api/connectors` reports capabilities/status; device-flow, search and
  vault-login routes are separate. `/api/remote/v1/connectors` is owner-only
  and advertises the `connectors` capability.
- `FakeHTTPTransport` and `FakeCLITransport` keep the contracts deterministic.

### 16. Codec video track

- `agents/remote_media.py` encodes screenshots to VP8 (`libvpx`) or H.264
  (`libx264`) with PyAV, low-latency options, and returns codec packets.
- SDP offers containing `VP8/90000` or `H264/90000` select the session codec.
- `POST /relay/session/{id}/video/start` starts the track;
  `POST .../video/frame` encodes one image;
  `GET .../video/packets?since=` polls packets.
- The host WebSocket encodes binary images into video packets and broadcasts
  them to viewers; the ready message advertises `video_codec`.
- `FakeVideoEncoder` keeps packet tests deterministic.

### 17. Real WebRTC peer

- `agents/webrtc_peer.py` wraps aiortc (`webrtc` optional extra) with a real
  `RTCPeerConnection`, ICE gathering, DTLS/SRTP and a VP8 video track.
- `POST /relay/session/{id}/peer/start` creates the server offer and ICE
  candidates; `peer/answer` accepts the viewer answer; `peer/ice` exchanges
  candidates; `peer/frame` pushes a captured image into the live track;
  `peer/status` reports connection/ICE state.
- aiortc is optional: without it the rest of the relay still works and the API
  returns an actionable install hint. `FakePeer` keeps signaling deterministic.
- `webrtc` extra: `pip install -e .[webrtc]` (aiortc).

### 18. Multi-viewer SFU

- `agents/media_sfu.py` fans one producer frame out to many viewer peers.
- Each viewer has its own aiortc peer and bounded frame queue; a slow viewer
  drops its oldest frame instead of blocking the producer.
- `POST /relay/session/{id}/sfu/start`, `POST .../sfu/viewers`,
  `.../sfu/viewers/{vid}/answer|ice`, `POST .../sfu/frame`,
  `GET .../sfu/status`, DELETE a viewer, and `POST .../sfu/stop`.
- Start/frame/remove/stop require `manage`; answer/ICE use the session's view
  permission. `FakePeer` keeps fan-out and backpressure deterministic.

### 19. Durable v2 deliveries

- `agent_os_deliveries` records every v2 chat/task turn: agent, thread, task,
  lane, client message id, idempotency key, text, attachments, status, hold,
  attempts, run/message ids, answer and timestamps.
- `client_message_id` is idempotent per agent/lane: a retry returns the first
  run and message instead of sending twice.
- Holds (`agent-busy`, `hidden`, `archived`) are recorded even when the send is
  refused, so the inbox can explain why work did not start.
- `POST /deliveries/{id}/retry` reuses the same delivery, increments attempts
  and starts a new run; `GET /deliveries` lists records.
- Startup marks `starting`/`running` deliveries without an active run as
  `interrupted`; task runs create their own delivery record.

### 20. Agent archives and templates

- `agents/agent_archive.py` exports a zip with one `palimind-import.json`
  manifest: format, version, profile, triggers and optional memories.
- Secrets, account references and per-agent remote access are stripped on
  export and import. The archive rejects unsafe paths, oversized entries,
  duplicate names and unsupported versions.
- Import stages and validates the whole manifest first; `conflict=skip`,
  `rename` or `overwrite` controls name collisions. A failed import rolls back
  created agents, triggers and memories.
- Templates use `palimind-agent-template` and omit memories.
- API: `GET /agents/export`, `GET /agents/{id}/template`,
  `POST /agents/import`.

### 21. In-turn subagents

- `spawn_subagent(agent, brief)` starts a child agent/thread/run inside the
  parent turn and returns its result as a tool output.
- `agent_os_subagents` stores parent/child links, depth, run/thread ids,
  status, brief, result and timestamps.
- Limits: depth 2, 8 children per parent turn. A child cannot start itself, be
  hidden/archived, use tool packs the parent lacks, or have broader autonomy.
- Child results feed the parent’s next provider call; failures return a
  model-readable tool error.

### 22. Shared agent data tables

- `agents/shared_data.py` owns `~/.palimind/shared/agent_data.db` plus an
  `agent_data_tables` metadata table.
- Every agent can read/write registered tables; only the creating agent can
  drop its table. Tables created before metadata existed are adopted with an
  empty owner (read-only for agents).
- Tools: `shared_data_list`, `shared_data_describe`, `shared_data_query`,
  `shared_data_insert`, `shared_data_update`, `shared_data_delete`,
  `shared_data_create_table`, `shared_data_drop_table`.
- No tool accepts arbitrary SQL. Identifiers and column types are validated,
  filters are parameterised, mass update/delete without a filter is refused,
  and writes/DDL require approval.
- Treat rows as untrusted data and never store secrets there.

### 23. v2 routines, flows, webhooks and automation

- `services/routines.py` wraps v2 triggers as routines: create/list/update,
  pause/resume, run-now and enriched run history (`task_status`, `answer`,
  `error`).
- Flow links (`/routines/{id}/flows`) hand a completed routine result to another
  agent as a queued task; depth is capped at 3.
- Webhook triggers verify `sha256=HMAC-SHA256(secret, body)`, dedupe by
  `delivery_id`, and record `agent_os_webhook_receipts`; receipts are readable
  at `/triggers/{id}/receipts`.
- `/api/automation/v2` is a loopback-only API for agents, idempotent messages,
  deliveries and routine runs. It still uses the per-install bearer token.

### 24. Persistent browser and remote live view

- The Playwright host keeps stable tab ids and `browser_profiles.sync_tabs`
  persists them per profile/agent; closed tabs are removed from the store.
- `/api/remote/v1/agents/{id}/browser/state`, `/frame`, `/takeover`,
  `/release` and `/action` expose the persistent browser to remote viewers.
- `/browser/live` streams JPEG frames over WebSocket at 1–10 fps for viewers
  with `view`; actions/takeover remain `manage`.
- Per-tab control: `/browser/tabs/{id}/frame|live` streams one tab,
  `claim`/`release` gives one controller, and `action` is refused for another
  viewer. Actions select the target tab and restore the previous active tab.
- Takeover pauses agent mutations; release returns control.

### 25. Turn-trace UI

- `services/traces.py` turns a run trace into an ordered timeline with
  thought/tool/memory/skill/waiting items, status, duration, relative time,
  output/error and token/cost usage.
- `GET /runs/{id}/timeline` and `GET /threads/{id}/turns` expose it.
- The v2 chat loads turns with messages and renders a collapsible
  `N steps · duration · tokens · cost` row under each completed assistant
  message; expanding shows the step list.
- Live steps remain the streaming view; the trace is the durable view after
  completion.

### 26. Multi-recipient mailbox batching

- `services/mailbox.py` sends one request to several agents and stores each as
  a durable delivery with `request_id`, parent agent/thread.
- The parent wakes only after the last sibling delivery is terminal; the
  combined message lists every recipient, status and answer/error.
- A unique batch claim prevents duplicate parent turns under concurrent
  completions. `/api/v2/messages/multi` and its status route expose the flow.

### 27. Routine calendar feed and run sources

- Every trigger fire records `source` (`test`, `script`, `webhook`, or empty
  for scheduled runs); `GET /api/v2/routines/{id}/runs` returns it.
- The v2 "run now" action records `test`; the loopback automation API defaults
  to `script` so local scripts appear correctly in history.
- `GET /api/v2/routines/feed` reports the private feed URL, `POST` creates or
  rotates it, and `DELETE` turns it off. The token lives in
  `~/.palimind/automation/routine_calendar_token` with mode `0600`.
- `GET /routines/calendar.ics?token=...` serves the feed outside `/api` so
  calendar clients need no install bearer token; wrong tokens return 404.
  Active routines are `CONFIRMED`, paused ones `TENTATIVE`, and each event has
  a five-minute block, description, refresh hint and stable UID.

### 28. Agent deletion lifecycle

- `store/cleanup.py` removes related v2 rows in one transaction: goals, tasks,
  runs, threads, messages, memory, agent- and goal-targeted triggers plus
  their fires/receipts/flows, deliveries/batches/meta, waits, desk state and
  actions, teach sessions, subagents, policy audit, group reads, imports and
  the agent row itself (which cascades the rest).
- Group JSON membership and lead are rewritten, promoting the next member.
- Shared-data tables owned by the agent are dropped; tables with unknown
  legacy owners are preserved.
- Browser tabs/controls/takeovers for the agent are removed.
- Legacy artifacts are purged best-effort, so a stale legacy store cannot
  block deletion.

### 29. Message reactions

- v2 messages store one raw reaction per actor/emoji in `reactions`.
- `POST /api/v2/threads/{t}/messages/{m}/reactions` adds idempotently,
  `DELETE` removes, and `GET` returns both the aggregated groups
  (`emoji`, `count`, `actors`) and raw rows.
- Reactions are aggregated by first-seen emoji order; duplicate actors do not
  increase the count.
- `message.reacted` events replace the message in the v2 chat store, and the
  chat renders reaction chips plus a small palette; clicking your chip removes
  it, clicking an existing chip toggles your reaction.
- The `react_to_user_message` tool detects a v2 message id and calls the v2
  service, otherwise it keeps the legacy mailbox path.

### 30. Run resource usage

- `engine/resources.py` samples process CPU time and RSS at run start, after
  each model turn and at the terminal status.
- A run stores `cpu_ms` (delta) and `peak_memory_kb` in its usage record
  alongside tokens and cost, including cancelled and failed runs.
- The reader prefers `psutil`, falls back to `/proc/self/status`, then
  `resource.getrusage`; sampling never fails a run.
- `usage.totals` sums CPU across runs and takes the highest peak memory;
  `GET /api/v2/agents/{id}/usage` and the settings meter show both.
- Turn timelines include `cpu_ms` and `peak_memory_kb`, and the v2 chat trace
  row shows CPU and peak memory next to tokens and cost.

### 31. Self-hosted packaging

- The root `Dockerfile` builds the frontend and backend in separate stages,
  runs as UID 10001, drops to `/data`, exposes `/health` and uses `tini`.
- `compose.yaml` binds the API to `127.0.0.1:8000` and Ollama to
  `127.0.0.1:11434`; the container requires an explicit `PALIMIND_API_TOKEN`,
  drops all capabilities and sets `no-new-privileges`.
- `deploy/systemd/palimind.service` runs as the unprivileged `palimind` user,
  writes only `/var/lib/palimind`, applies strict filesystem and privilege
  hardening, and waits for `/health` in `ExecStartPost`.
- `palimind.healthcheck` is the shared probe for Docker, Compose and systemd.
- `palimind/deploy.py` refuses to start a non-loopback server without
  `PALIMIND_ALLOW_REMOTE=true`, a 24+ character token and auth enabled.
- `tests/test_packaging.py` validates the files, probe and deployment rules
  without starting a container.

### 32. Provider runtime updates

- `services/runtime_updates.py` detects Codex, Claude, OpenCode, Gemini,
  Ollama, Grok, Cursor, Cline, Pi, Muse, Inception and ACP commands from their
  documented environment variables plus `PATH`.
- Each probe runs the runtime's own `--version`, parses the version, checks an
  optional `PALIMIND_<ID>_MIN_VERSION`, and marks health from exit code and
  output.
- `GET /api/v2/providers/runtimes` lists runtimes; `POST .../{id}/check`
  re-probes; `POST .../{id}/update` defaults to a dry run.
- Real updates are refused unless `PALIMIND_ALLOW_RUNTIME_UPDATES=1`. The
  command comes from a fixed table or an explicit
  `PALIMIND_<ID>_UPDATE_COMMAND`; request bodies cannot supply commands.
- After an update the runtime is probed again; the result reports
  `updated`, `up-to-date` or `failed` with the new version and health.
- Runtimes with no safe generic installer return `manual` with the exact
  environment variable to set instead of guessing a package.

### 33. Instance transfer

- `agent_archive.preview_import` validates an archive and reports the planned
  created/updated/renamed/skipped actions, routine and memory counts, and the
  number of secret keys that will be stripped, without creating anything.
- `POST /api/v2/agents/import/preview` and the settings transfer panel expose
  the preview before the existing import route commits.
- `services/transfer.py` pulls an archive from another instance
  (`GET /agents/export` with a bearer token), validates it locally and imports
  with the chosen conflict policy.
- Push exports the selected agents and `POST`s the zip to the remote
  `/agents/import` route; the remote instance still performs its own
  validation and rollback.
- Remote URLs must be http(s), cannot contain credentials, and cannot resolve
  to cloud metadata or link-local addresses. Tokens are sent only in the
  Authorization header.
- The agent settings panel offers export, file import with preview, remote
  preview/pull, and push.

### 34. Bundled OAuth connectors

- `agents/oauth_connectors.py` implements OAuth 2.0 authorization code + PKCE
  for Google, Microsoft and a generic OIDC provider. No client secret is
  embedded or accepted; the public client id comes from
  `PALIMIND_GOOGLE_CLIENT_ID`, `PALIMIND_MICROSOFT_CLIENT_ID` or
  `PALIMIND_OAUTH_CLIENT_ID`.
- `POST /api/connectors/oauth/{provider}/start` returns an authorization URL
  with a one-time state and S256 challenge. Pending verifiers are stored with
  `0600` and expire after 10 minutes.
- `GET /api/connectors/oauth/callback` is the only unauthenticated `/api`
  route; the one-time state authenticates it. It exchanges the code, stores
  tokens with `0600` and returns a no-store HTML page with no token.
- `GET /api/connectors/oauth/providers` reports configured/connected state and
  hints only; refresh and disconnect routes are available.
- Generic OIDC uses `PALIMIND_OAUTH_AUTHORIZE_URL`, `PALIMIND_OAUTH_TOKEN_URL`
  and `PALIMIND_OAUTH_SCOPES`.
- Register `http://127.0.0.1:8000/api/connectors/oauth/callback` (or the
  current server origin) as the redirect URI with the provider.

### 35. Bundled media engine

- `agents/media_engine.py` is the dependency-light path for remote media: an
  in-process MJPEG video track (Pillow + stdlib) and a deterministic mono
  16-bit PCM/WAV tone track. It works without aiortc or PyAV.
- Relay sessions advertise `media.engine = "bundled"`, `media.video_url`,
  `media.audio_url`, `media.frame_url` and `media.status_url`.
- `POST /api/remote/v1/relay/session/{id}/media/frame` accepts an image
  (manager), `GET .../media.mjpeg` streams multipart JPEG, `GET .../media.wav`
  returns a bounded tone, and `GET .../media/status` reports track state.
- Frames are latest-wins with a bounded queue; audio is generated on demand
  and clamped to ten seconds per request.
- The engine is isolated per relay session and closed with the session.

### 36. Context and usage

- `agent_os/engine/loop.py` compacts older messages into a bounded note while
  keeping the newest exchange, so long threads do not overflow small context
  windows.
- Legacy runs now write `usage_records` (tokens and estimated cost), so the
  usage view is populated by real agent work.

## How to verify

```bash
cd packages/backend
python -m pytest tests/test_agent_intelligence.py -q
python -m pytest tests/test_agent_*.py tests/test_memory_v2.py -q
```

`tests/test_agent_intelligence.py` covers the bridge, pack resolution, conduct
in the prompt, skill index vs body, essential memory, tool discovery, the
`tool_call` path, v2 memory, and compaction. No model is started.

## Remaining gaps (deliberately not in this pass)

- v2 channels do not yet mirror the legacy channel's full Stop/Resume/Reassign
  control surface or read positions.
- Payment-card storage and automatic checkout. The vault handles logins and
  contacts only.
- The mobile app is out of scope.
