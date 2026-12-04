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

### 7. Context and usage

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

- v2 uses `AgentModel.fallback` when the primary provider is not installed, but
  it does not yet retry a turn after a runtime provider error.
- v2 groups are collaboration records; deterministic channel routing and
  agent-to-agent reply aggregation still live in the legacy runtime.
- v2 hidden-agent semantics, sections and side questions are legacy-only.
- The mobile app is out of scope.
