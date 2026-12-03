# Repository structure

The rule is simple: group by product domain, not by file type. A feature owns
its components, hooks, styles and tests.

## Target layout

```
apps/
  desktop/                # Tauri shell (Rust)
  desktop-native/         # Linux AT-SPI2 sidecar (Rust)
  browser-extension/
packages/
  backend/
    palimind/
      app.py              # create_app(), lifespan, middleware
      api/
        routers/          # HTTP routes, one domain per file
        schemas/          # Pydantic request/response models
        errors.py
      domains/
        chat/
        knowledge/        # spaces, RAG, Ask, ingestion, graph
        agents/
        artifacts/
        projects/
        desktop/
      platform/           # config, LLM, storage, events, security, retrieval
      cli/
  frontend/
    src/
      app/                # App shell, routing, providers, layout
      features/
        chat/             # ChatArea, InputArea, dialogs, attachments
        knowledge/
        agents/
        artifacts/
        projects/
        desktop/
        settings/
        activity/
      ui/                 # design-system primitives and icons
      api/                # fetch client + generated contract types
      lib/                # shared utilities and hooks
third_party/
  agent-desktop/          # vendored engine with patches
docs/
site/                     # static marketing/docs site
```

## Current migration state

- `src/components/` has been removed. Chat surfaces live in `src/app/chat/`;
  shared activity, sources, workbench, layout and the command palette live in
  `src/app/`; feature-specific code lives in `src/features/`.
- `src/features/chat/` owns the chat tool dialogs.
- Backend `api_server.py` is now a composition root (~870 lines). Workspace,
  sessions, events, chat streaming and settings routes live in
  `palimind/api_routers/routers/`; startup/shutdown and app wiring remain in
  `api_server.py`.

## Boundaries to enforce

- Frontend: a feature may import `ui/`, `api/` and `lib/`, but not another
  feature's internals.
- Backend: `api → domains → platform`; no reverse imports.
- No new file over 800 lines outside generated code or vendored sources.

## Adding a feature

1. Create `features/<name>/` with its components, hooks and CSS.
2. Put shared primitives in `ui/`, not in the feature.
3. Add the route to `api/routers/` (or the existing router) with a Pydantic
   request model.
4. Add a focused test next to the existing test suite.
