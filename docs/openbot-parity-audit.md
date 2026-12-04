# OpenBot parity audit

Fresh audit after the agent-intelligence, channel, vault and wait work.
Reference: [`openbot-feature-inventory.md`](openbot-feature-inventory.md).

Status legend: **Done**, **Partial**, **Deferred**, **Rejected** (deliberately
outside PaliMind's local-first product boundary).

| Inventory area | Status | Notes |
|---|---|---|
| OB-01/02/04 desktop, web, self-hosted | Done | Tauri desktop, `/client` web shell, multi-stage Dockerfile with UI + backend, loopback-only compose with token requirement and health checks, hardened systemd unit, startup deployment validation and packaging tests |
| OB-03/224/225 mobile and remote clients | Deferred | Mobile explicitly out of scope |
| OB-05/06/07 accounts, billing, hosted sites | Rejected | Local-first, no account service |
| OB-08 status page/webhooks | Rejected | Project operations, not a product feature |
| OB-09 usage analytics | Done | Per-run token/cost usage plus CPU milliseconds and peak RSS, surfaced in the usage summary, run timeline and settings |
| OB-10 i18n | Deferred | English UI |
| OB-11 release/update | Done | Tauri release flow plus provider-runtime detection, version/minimum checks, health probes, dry-run planning and opt-in fixed update commands for Codex, Claude, OpenCode and Gemini |
| OB-20 persistent agents | Done | Legacy + v2 agents, threads, workspaces, memory |
| OB-21 prompt-driven profiles | Done | Legacy tools + v2 `agent_list/read/create/update`, restriction-only |
| OB-22 sections | Done | v2 section CRUD/assignment |
| OB-23 hidden agents | Done | v2 `hidden_at`, roster/refusal/unhide |
| OB-24 per-agent settings | Done | model, effort, packs, policy, browser profile, budgets |
| OB-25 context management | Done | Legacy compaction; v2 bounded compaction |
| OB-26/27/28 templates/import/transfer | Done | v2 versioned zip export/templates, import preview, conflict handling, secret stripping and rollback; pull/push between instances via validated remote URLs with token auth and a settings transfer panel |
| OB-29 deletion lifecycle | Done | Agent delete removes v2 goals/tasks/runs/threads/messages/memory, triggers/fires/receipts/flows, deliveries/batches/meta, waits, desk/teach/audit, subagents, group membership, imports, browser tabs/controls/takeovers, shared tables it owns and legacy artifacts |
| OB-30 subagents | Done | v2 `spawn_subagent` in-turn child runs with parent/child links, depth/fan-out limits, capability checks and result delivery; legacy teams/orchestrator remain |
| OB-31 shared agent data tables | Done | Owner-scoped shared SQLite tables with validated identifiers, structured read/write tools, approval-gated mutations and legacy-table adoption |
| OB-32 memories | Done | Essential/searchable split, editor, recall |
| OB-40–56 providers, accounts, failover | Done | v2 adapters, per-provider accounts, agent account selection, merged model catalog, start/runtime fallback, isolated CLI config dirs/env for Codex/Claude/ACP |
| OB-60–67 queue/mailbox/tasks/holds/recovery | Done | Legacy mailbox/lanes plus v2 durable deliveries: idempotency, holds, task deliveries, retry, crash recovery and multi-recipient reply batching |
| OB-80–85 agent messages/reactions/side questions | Done | Side questions, delegation relay, v2 per-message reactions with add/remove/aggregate API, shared event updates, v2 chat chips and agent `react_to_user_message` bridging both v2 and legacy messages |
| OB-90–97 channels | Done | Routing, dispatch, transcript, aggregation, tasks, revisions, receipts, stop/resume/archive/restore, read positions |
| OB-110–121 routines/flows/waits/automation/webhooks/calendar | Done | v2 routines with run history and sources, handoff flows, signed webhook receipts, loopback automation API, private iCalendar feed and calendar occurrences; v2 waits are agent tools |
| OB-140–147 embedded browser | Done | Persistent Playwright host with durable tab sync, profiles, takeover, remote JPEG/WebSocket live view and per-tab remote claim/action control |
| OB-160–163 computer use/remote desktop | Done | Cross-platform drivers, sessions, JPEG/WebP frames, binary WebSocket backpressure, VP8/H.264 track, a real aiortc DTLS/SRTP peer and a multi-viewer SFU with per-viewer backpressure |
| OB-180–187 skills/MCP/plugins/connectors | Done | Skills/MCP/plugins, GitHub device-flow/installation-token, 1Password/Bitwarden boundaries, browser autofill and a bundled public-client OAuth authorization-code + PKCE flow (Google, Microsoft, generic OIDC) with a local callback and 0600 token storage |
| OB-200–204 visual replies/attachments | Done | `html_render` output travels as a visual attachment on the v2 answer and renders in a sandboxed iframe; attachments reach the model as paths/metadata |
| OB-220–223/226 Team API/remote roles | Done | `/api/remote/v1` contract, filtered SSE, per-agent roles, WebRTC signaling, local account service (invite/redeem/session/revoke)/HTTP account boundary, plus a bundled in-process MJPEG video + PCM/WAV audio engine for sessions without aiortc/PyAV |
| OB-240–246 security/ops | Done/Adapted | Approval gate, sandbox, redaction, audit; no telemetry |
| — native Vault | Done | AES-GCM local vault for logins, contacts and cards; masked reads; login/card fill never returns secrets |
| — turn traces | Done | Ordered per-turn timeline (thoughts, tools, memory/skills, durations, usage) exposed at `/runs/{id}/timeline` and `/threads/{id}/turns`, rendered as a collapsible steps row in v2 chat |

## Next highest-priority gap

1. **Mobile** (OB-224): explicitly out of scope for this goal.
2. **Remote desktop media transport** (OB-163): sessions and PNG frame
   polling exist; Moonlight/WebRTC-style low-latency streaming does not.

## Verification

```bash
cd packages/backend
python -m pytest tests -q
npm run check:mono -- --strict
```
