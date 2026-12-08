# PaliMind

**A local-first AI workspace for your documents, your agents, and your desktop.**

PaliMind is an open-source desktop app that combines chat, retrieval over your own files, autonomous agents, generated documents and slides, voice input, and desktop automation in one place. Models run locally through [Ollama](https://ollama.com) by default, so you can use it without an account, an API key, or a cloud subscription.

Add an OpenCode API key only if you want to route some work to hosted models; local models work without one.



## Contents

- [What PaliMind is](#what-palimind-is)
- [Quick start](#quick-start)
- [Using PaliMind](#using-palimind)
  - [Chat](#chat)
  - [Knowledge](#knowledge)
  - [Agents](#agents)
  - [Projects](#projects)
  - [Artifacts](#artifacts)
  - [Computer use](#computer-use)
  - [Voice, API, and mobile](#voice-api-and-mobile)
- [CLI](#cli)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Privacy and security](#privacy-and-security)
- [Development](#development)
- [Documentation](#documentation)

---

## What PaliMind is

PaliMind is a single desktop workspace built around three ideas:

1. **Your files are the context.** Point PaliMind at a folder and it indexes the documents, code, spreadsheets, slides, and video inside it into a local vector store. Answers cite the files they came from.
2. **Agents do the work.** Create specialised agents that can search, browse, run code, query databases, read and write Office files, and schedule themselves. You approve risky actions.
3. **The desktop is part of the workspace.** On Linux, agents can observe and operate ordinary apps through the accessibility tree with approvals and a global stop.

It is **local-first, not network-isolated**. Web search, URL fetching, optional MQTT/browser tools, and the optional OpenCode provider send data to third parties when you use them. PaliMind sends no telemetry, and nothing leaves the machine unless you invoke one of those features.

### The workspace at a glance

| Area | What it is for |
|---|---|
| **Chat** | Direct model chat with optional web search, tools, files, and agent mentions |
| **Knowledge** | PaliSpace: index a folder and ask questions with citations |
| **Agents** | PalIAgents: create, chat with, schedule, and manage agents |
| **Projects** | Group sessions, knowledge, and artifacts into an isolated workspace |
| **Artifacts** | Saved documents, pages, decks, code, and other generated outputs |
| **Computer use** | Let an agent observe or operate Linux desktop apps |

---

## Quick start

### Prerequisites

| Requirement | Version | Why |
|---|---|---|
| Python | 3.12+ | Backend |
| Node.js | 20+ | Frontend and Tauri CLI |
| Rust | stable | Desktop shell (install via [rustup](https://rustup.rs)) |
| Ollama | latest | Local model inference |
| Linux system libraries | — | `libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev patchelf` |

Node, Rust and the Linux system libraries are only needed to build from source.
Packaged releases bundle the desktop shell, the Python backend and — on Linux —
the native desktop-control sidecar. Ollama and the local models are still
installed on the machine.

### Packaged desktop app

Tag-driven releases build installers for all three desktop platforms:

| Platform | Artifacts |
|---|---|
| Linux (first-class) | AppImage, `.deb` |
| Windows | NSIS installer, MSI |
| macOS | `.app`, DMG |

Download the latest installer from the GitHub Releases page. Linux is the
reference target and the only platform where **Computer use** (desktop
control) is available. Ollama and a local model are still required for
inference; the installer detects Ollama and guides the first model download.
The backend is bundled, so no Python installation is required for packaged
builds. Source checkouts still use the [Quick start](#quick-start) environment.

PaliMind ships a single dark palette across all platforms.

### 1. Install Ollama

```bash
# Linux / macOS
curl -fsSL https://ollama.com/install.sh | sh
```

On Windows, download it from [ollama.com/download](https://ollama.com/download).

### 2. Clone and bootstrap

```bash
git clone https://github.com/PakshalGada/palimind.git
cd palimind
./scripts/bootstrap.sh
```

`bootstrap.sh` (Linux/macOS) checks the toolchain, installs the backend in editable mode plus the frontend and root dependencies, installs the Tauri system libraries where possible, sets up pre-commit hooks, and pulls the default models. Run it from an activated virtual environment if you want an isolated Python install.

### 3. Launch

```bash
make dev
```

This builds the frontend, starts Ollama if needed, starts the local API server, and opens the desktop app. The `pm` command provides the same launcher directly:

```bash
pm ui
pm ui --skip-install      # skip dependency installation
pm ui --keep-backend      # keep Ollama/API running after the app closes
pm ui --port 8001         # use a different backend port
```

### 4. First run

1. Open **Settings** and choose your default chat and embedding models. Local Ollama models are listed automatically.
2. Optional: add an OpenCode API key under **Settings → OpenCode** to use hosted models. Local models continue to work without one.
3. In **Knowledge**, choose **Add folder** and pick a directory to index.
4. Ask a question. The first sync indexes files locally; later syncs only process what changed.

### Manual setup

If you prefer not to use the bootstrap script:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# Base + the common desktop feature packs. Optional packs:
#   [ml]    local sentence-transformer embeddings/reranker (pulls PyTorch)
#   [ocr]   image OCR (easyocr, pulls PyTorch)
#   [voice] Whisper transcription + Kokoro speech
#   [data]  CSV/XLSX/JSON profiling, SQL and charts
pip install -e "packages/backend[dev,voice,data]"
npm install
npm install --prefix packages/frontend
npm run build --prefix packages/frontend

ollama pull nomic-embed-text
ollama pull gemma4:e2b

pm ui
```

On Windows, run `.\dev.ps1` after installing dependencies; it starts the backend and Tauri together. On Linux, the Tauri system libraries listed above are required.

### Verification

```bash
make verify
```

Runs backend tests, ruff, mypy, frontend tests, the production build, oxlint,
the monochrome design guard, version consistency, feature import boundaries,
and the bundle budget.

You can also run the backend without the desktop shell:

```bash
python -m palimind.api_server --host 127.0.0.1 --port 8000
# or
make backend
```

Then open `http://127.0.0.1:8000/ui`.

### Self-hosting

Docker Compose and systemd units are included for headless servers. Both stay
local-only by default, use the shared `/health` probe, and require an explicit
token before any remote exposure:

```bash
docker compose up -d --build     # see .env.example first
```

Full instructions: [`docs/self-hosted.md`](docs/self-hosted.md).

---

## Using PaliMind

### Chat

Chat is a conversation with a model. Unlike a plain chat app, the composer can pull in knowledge, search the web, call agents, attach files, and produce real documents.



#### Chat modes

Pick a mode from the composer before sending a message:

| Mode | What happens |
|---|---|
| **Default** | One model answers. Live web search is available, and citations are included when pages are read. |
| **Mixture of Experts** | A router picks a sparse set of specialists (1 for trivial, 2 for moderate, up to 4 for complex), runs them in parallel, optionally critiques/debates, then an adjudicating synthesizer writes the answer. You can watch the plan and expert lanes as they run. |
| **Deep Research** | PaliMind clarifies, plans non-overlapping sub-questions, runs structured research agents in parallel with gap-driven follow-up rounds, then a separate writer and claim verifier produce a cited report. Completed runs are saved in the chat's **Saved research** panel, together with their findings, sources and timeline. See [the architecture and tuning guide](docs/deep-research.md). |

#### Composer tips

- Type `@` to mention an enabled agent, for example `@researcher find the latest papers`.
- Type `/` to run a skill or switch mode: `/doc`, `/docx`, `/pptx`, `/page`, `/code`, `/default`, `/moe`, `/research`.
- Attach local files with the attachment button. Images go to a vision-capable model; PDFs and text files are extracted as context.
- Use the microphone button for local speech-to-text.
- Use the model switcher to change the model for the current conversation.
- Open saved Deep Research reports, findings and sources from the composer's **+** menu → **Saved research**.
- Press `Ctrl/⌘+K` (or `Mod+K`) to search every action, session, agent, and file from the command palette. `Mod+/` shows all keyboard shortcuts.

#### Mixture-of-Experts pipeline

MoE mode runs a sparse pipeline instead of sending the question to every expert:

1. **Router** — a cheap structured call returns complexity, task types, a small expert set with weights, whether a critic is needed, and which tool capabilities are needed. Invalid JSON gets one repair attempt, then a deterministic fallback. Trivial queries take a single-expert fast path with no critic or synthesizer.
2. **Experts** — selected experts run in parallel and independently, each with a config-driven persona, temperature, model override, tool allowlist and timeout. They return structured JSON (`answer`, `key_points`, `assumptions`, `uncertainties`, `confidence`). One failed/timed-out expert is dropped; only an all-expert failure stops the answer.
3. **Critic** — runs only when the router asks for it. It checks each expert for errors, unsupported claims, conflicts and gaps, and returns structured JSON.
4. **Debate** — optional, one round maximum, and only for complex requests with critic-reported conflicts. Experts may revise; they are told to change position only on concrete evidence.
5. **Synthesizer** — adjudicates rather than concatenating or averaging. It resolves conflicts using the critic report, evidence and calibrated confidence, preserves real uncertainty, and streams the final answer.

**Add or change an expert** without touching Python: edit `packages/backend/palimind/llm/mixture_of_expert/config/experts.json`, point `specialty_file` at a Markdown prompt under `prompts/specialties/`, and set its model, temperature, tools and timeout. A workspace can override the bundled registry by creating `.palimind/moe_experts.json`; entries are merged by `id`.

**Rollback:** set `"moe_pipeline": "legacy"` in a workspace config, or set `PALIMIND_MOE_PIPELINE=legacy`. Real workspaces default to `v2`; direct callers without a workspace stay on the legacy path.

**Read a trace:** each request writes `.palimind/moe_traces/<timestamp>-<request-id>.json` with the router decision, expert latency/tokens/confidence, critic summary, debate flag and stage timings. List or read traces with `GET /api/moe/traces` and `GET /api/moe/traces/<name>`; `GET /api/moe/router-health` reports expert selection shares and a `collapse_suspected` flag. Set `"moe_trace": false` or `PALIMIND_MOE_V2_TRACE=0` to disable trace files.

**Tuning:** `PALIMIND_MOE_V2_MAX_EXPERTS`, `PALIMIND_MOE_V2_EXPERT_RETRIES`, `PALIMIND_MOE_V2_TOTAL_TIMEOUT`, `PALIMIND_MOE_V2_MAX_TOKENS`, `PALIMIND_MOE_V2_DEBATE`, `PALIMIND_MOE_V2_ROUTER_CACHE_TTL`, and `PALIMIND_MOE_V2_ROUTER_EXPLORATION` (0 disables exploration). Evaluate before enabling broadly:

```bash
python scripts/moe_eval.py --chat-model <baseline> \
  --orchestrator-model <orchestrator> --worker-model <worker> --root .
```

The harness runs 24 prompts across coding, reasoning, factual and creative categories and reports rubric quality, latency, tokens and estimated cost for baseline vs MoE.

#### Web search

Search is built into the chat flow rather than being a separate switch. When a question needs current information, PaliMind runs a small research pipeline instead of one literal query:

1. **Understand** — detect intent, entities, freshness and the right source types.
2. **Decompose** — split the question into 2–5 non-overlapping aspects.
3. **Search** — expand each aspect into keyword, year and source-scoped queries; route academic, code, news, medical and finance aspects to specialist sources.
4. **Fuse** — reciprocal-rank fusion across queries, domain-quality scoring and MMR diversity.
5. **Read** — fetch the best pages and extract sentence-level evidence per aspect.
6. **Fill gaps** — one bounded second search round for aspects that found nothing.

The activity panel shows the live search plan: each aspect, how many sources it found, and any gaps. Answers cite the evidence used. For fully offline work, avoid search-dependent questions or use a local-only agent.

Depth is configurable with `PALIMIND_SEARCH_DEPTH` (`quick`, `standard`, `deep`) and can be disabled with `PALIMIND_SEARCH_PIPELINE=false`.

### Knowledge

**Knowledge** is the PaliSpace RAG workspace. A **space** is a container for
everything you want to search: a folder on disk, saved web pages, notes, PDFs
and feeds. You don't need an existing folder — PaliMind can create one anywhere
you choose.

Knowledge has two modes:

- **Ask** — a question answered only from this space, with inline citations.
  **Fast** (default) runs FlashAsk: factual lookups are resolved from the FTS
  lane in a few milliseconds without an embedding call or the model; everything
  else uses one embedding, parallel keyword/summary/vector lanes with a 220 ms
  deadline, query-focused sentence compression, and an instant extractive
  answer when a passage already contains it. **Deep** switches to the agentic
  multi-hop loop.
- **Do** — an instruction that produces a deliverable from the space and saves
  it back as a source. Use `/notes`, `/brief`, `/docx`, `/pptx`, `/timeline`,
  `/compare` or just say what you want ("make a deck about the renewal risks").
  Outputs are tagged `generated` and write into `sources/`, so they are
  searchable next time.

1. Open **Knowledge** and choose **Create a space**. Name it and pick any parent
   folder on disk, or choose **Connect a folder** to index one you already have.
2. In **Sources**, paste one or more links (one per line) or write a note.
   PaliMind fetches the page, extracts the readable article, saves a Markdown
   copy, indexes it and links it into the knowledge graph.
3. Add an RSS/Atom feed, or paste a link to a PDF — the latest items become
   individual sources and PDFs are parsed by the normal document pipeline.
4. Ask questions in natural language. Answers cite the source title, URL and
   the date the page was fetched. Use collections to scope search and the graph.
5. Choose **Sync** after local files change. Only new, modified, and deleted
   files are processed. **Refresh** re-crawls a saved page (ETag /
   Last-Modified aware) and reports what changed.

**Supported content:** PDF, DOCX, PPTX, XLSX, Markdown, plain text, source code, CSV, images with optional OCR, video with local Whisper transcription, plus saved web pages, notes, RSS/Atom feeds and PDFs linked from the web.

**What you get:**

- Spaces stored anywhere on disk; PaliMind can create the folder for you.
- A **Files** library for everything indexed from the folder: live counts,
  index health, type/year/entity/status filters, file summaries, section
  outlines, entities, passages, reindex/remove, sync progress, run history,
  diagnostics and retrieval settings.
- A **Sources** library with status, title, site, author, publish/fetch dates,
  tags, reading state, favourites, collections and a formatted Markdown reader.
  Upload local files or drag them into the panel; failed links can be retried.
- An **Insights** tab with daily digests, entity aliases, agreement and
  contradiction evidence, graph stats/export, saved searches and storage usage.
- **Ask** answers show how they were grounded (“N passages from M files”, depth
  and timing), with a sources drawer that opens the exact saved source.
- Authenticated capture profiles (headers/cookies per domain), per-space domain
  allow/deny lists, robots toggle, retention policy and storage quotas.
- Save answer/link actions in chat, save-all for web sources, saved searches with
  alerts, local-only/redaction badges, and portable backup/restore.
- Web capture with `robots.txt` and SSRF protection, readable-text extraction,
  canonical-URL deduplication, HTML snapshots and offline reading.
- Local vector search with SQLite/FTS5 metadata and FAISS HNSW vectors. No external database.
- Child chunks with context headers and page/slide numbers, reassembled into parent sections for the answer.
- Document-summary index, metadata filters (year, type, entity, section) and embedding-MMR diversity.
- Agentic RAG for complex, multi-hop questions: plan sub-queries, search in parallel, look up exact figures, verify sufficiency, then answer with citations.
- Per-file summaries and knowledge-graph extraction with source provenance on
  file nodes (URL, site, fetched date).
- Persistent sessions and hierarchical chat memory, so follow-up questions keep context.
- Source citations and a source ledger for agent answers.
- Export a space as an Obsidian-friendly Markdown vault, or export the graph as
  JSON/GraphML.

The index and workspace config live in a `.palimind` folder inside the space's
folder. Saved sources live in `sources/web`, `sources/text` and `sources/files`,
so the vault stays readable and portable. Shared app state — agent definitions,
uploads, tokens, and global sessions — lives under `~/.palimind`.

### Agents

**Agents** is the PalIAgents runtime. An agent is a model with instructions, tools, knowledge access, memory, and a schedule.

#### Create an agent

Choose **New agent** and complete the three-step wizard:

1. **Describe** — name, handle, role, an optional template, and how it should behave.
2. **Configure** — Local or OpenCode, a model, and an optional routine schedule.
3. **Review** — confirm the summary, add a first task, and create.

Templates are a fast way to start; a blank agent gives you full control. Every
agent gets the full tool catalogue; risky actions still ask for approval.

Open an agent's profile from the sidebar or chat header to edit instructions,
tools, autonomy, knowledge, schedules and memory. Profiles are full pages, not
modals, and unsaved changes are guarded.

#### Built-in tools

Agents can use tools such as:

- Shell and Python execution (sandboxed, with timeouts and memory limits)
- Web search and URL browsing
- Shared Playwright browser with user takeover (requires the optional `browser` extra)
- arxiv search, RSS feeds, CSV/SQLite/DuckDB queries
- Knowledge-graph queries
- Office documents: DOCX, PPTX, XLSX, and PDF operations
- Chart generation and optional local image generation (ComfyUI or stable-diffusion.cpp)
- Git operations and atomic patching
- MQTT publish/subscribe
- Memory: `remember` and `forget`
- Local MCP servers declared in `~/.palimind/mcp.json`

Tool calls are typed, audited, and routed so the model sees the most relevant tools instead of the entire catalogue. Independent read-only calls run in parallel; writes, shell commands, and approval-gated actions run one at a time.

#### Run an agent

There are four ways to put an agent to work:

- **Agents → Chat** — talk to it directly. Each agent has its own sessions and memory.
- **From normal chat** — mention it with `@handle`.
- **Agent HQ** — run tasks and monitor progress from the dashboard.
- **Automations** — create a routine that runs on demand, on an interval, or on a cron schedule.

**Agent HQ** contains four views:

| Tab | Purpose |
|---|---|
| **Overview** | What needs you, what is running, agent health, recent runs and usage |
| **Activity** | A live, replayable timeline of runs, tools, and checkpoints |
| **Tasks** | One task board with board, list, calendar, timeline and statistics views |
| **Automations** | Recurring routines, their next run and their history |

Each board task can run as an agent execution lane; lane status and results
flow back to the task. Each routine is the single scheduling surface for an
agent — there is no separate per-agent cron field to configure.

#### Teams and channels

- A **team** is a group of agents with a manager and a shared charter. Use one for work that benefits from multiple roles.
- A **channel** is a shared room where a few agents work in one thread. Use one for ongoing coordination.

Both appear in the conversation rail alongside individual agents.

#### Safety

Risky tools are approval-gated by default: file writes, shell and Python execution, browser mutations, and similar actions. Agents run under the strongest OS sandbox available:

- **Linux:** bubblewrap
- **macOS:** deny-by-default `sandbox-exec` profile
- **Windows:** Job Object with memory and process limits

Network access is denied and the workspace is read-only unless the agent has been granted the relevant access. If no sandbox can be built, the tools fail closed. `PALIMIND_ALLOW_UNSANDBOXED_EXEC=1` is an explicit, unsafe opt-out.

### Projects

A **Project** groups a set of sessions, knowledge, and artifacts so work does not leak between contexts. Create one from **Projects**, optionally pointing it at a workspace folder.

Use projects when you want:

- A separate chat history and model configuration for a client or codebase.
- Knowledge and artifacts scoped to one initiative.
- A clean context switch without deleting anything.

Selecting a project makes it the active scope for Chat and Knowledge until you leave it.

### Artifacts

Answers that produce a slide deck, Word document, web page, diagram, or code file stay compact in the transcript. Open the artifact panel to preview, edit, save, and export the result. Markdown answers and tables stay inline in the conversation and never open the artifact panel.

- Browse everything you have saved in **Artifacts**.
- Export to Markdown, HTML, PDF, DOCX, or PPTX.
- Use the composer commands for a guided pipeline:
  - `/doc` — structured Markdown document
  - `/docx` — real Word document download
  - `/pptx` — designed slide deck download
  - `/page` — self-contained HTML page
  - `/code` — complete source file

Office exports are built as real OOXML files, not renamed text. PPTX output includes cover, section, KPI, and bullet layouts.

### Computer use

On Linux, agents can observe and operate ordinary desktop apps through the AT-SPI2 accessibility tree. They act on stable element references rather than pixel coordinates, capture screenshots only on demand, and fall back to physical input only when no semantic action exists.

On Wayland, physical clicks use the compositor's RemoteDesktop session, Unicode typing uses clipboard paste with restore, and a one-time xdg-desktop-portal ScreenCast approval enables persistent full-screen capture without prompting again. None of these paths requires `/dev/uinput`; the kernel backend remains an opt-in alternative.

It is **on by default** and works with any app, with several layers of control:

- Global enable switch, plus per-agent `desktop_access` and `desktop_control` flags
- Optional app allowlist
- Approval for every mutating action
- Protected-process refusal list and a rate limit
- Append-only audit log that never stores typed text
- A Stop that immediately releases held input

**How to use it:**

1. Click **Computer Use** in the sidebar, use the tray menu, or press `Super+Shift+C`.
2. Pick any open window, or drag a screen area.
3. Choose **Ask** for read-only questions, or **Act** to perform a task. Each mutating step shows an **Approve / Deny** card.
4. Press `Ctrl+Shift+Escape`, use the popup's Stop button, or choose the tray's **Stop desktop control** to release input immediately.

Settings → Computer use shows live status, a walkthrough, recent audit entries, and the ghost-cursor toggle.

To restrict the agent to specific apps, set an allowlist and restart the backend:

```bash
export PALIMIND_DESKTOP_ALLOWED_APPS=gnome-calculator,gnome-text-editor
```

Kernel-level input is opt-in and requires a udev rule plus membership in the `input` group:

```bash
sudo scripts/install-uinput-udev.sh
# sign out and back in afterwards
```

See [docs/computer-use.md](docs/computer-use.md) for the threat model and platform details. Computer use is Linux-only.

### Voice, API, and mobile

- **Voice input** — the composer microphone records audio, transcribes it locally with Faster-Whisper, and inserts the text. Speech output is available through the local voice API.
- **OpenAI-compatible API** — use PaliMind from editors, scripts, or other tools:

  ```bash
  curl -H "Authorization: Bearer $(cat ~/.palimind/api_token)" \
    http://127.0.0.1:8000/v1/models
  ```

  Supported endpoints: `GET /v1/models`, `POST /v1/chat/completions`, and `POST /v1/embeddings`. Tool calling and streaming are supported.

- **Mobile / thin client** — open `http://127.0.0.1:8000/client` on a phone or tablet on the same LAN, paste the token from `~/.palimind/api_token`, and chat through the local API. The token is stored only in that browser.

- **Local MCP tools** — declare trusted stdio servers in `~/.palimind/mcp.json`:

  ```json
  {
    "servers": {
      "filesystem": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/docs"],
        "trusted": true
      }
    }
  }
  ```

  Reload them with `POST /api/mcp/reload`. Read-only MCP tools are tier 1; destructive tools stay behind approval.

---

### Contributing

1. Fork the repository.
2. Create a feature branch: `git checkout -b feature/your-feature`.
3. Commit with a clear message. Pre-commit hooks run Ruff, whitespace checks, and gitleaks.
4. Push and open a pull request. CI re-runs the same gates on a clean runner.

Core backend changes should degrade gracefully when Ollama is not running.

---
