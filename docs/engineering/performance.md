# Performance budgets

Budgets are release gates, not aspirations. They are measured against the
production build on a clean profile.

| Metric | Budget | How |
|---|---:|---|
| Main JS (gzip) | ≤ 250 KB | `npm run build --prefix packages/frontend` output |
| Main CSS (gzip) | ≤ 60 KB | same |
| Initial payload (gzip) | ≤ 350 KB | main JS + main CSS + `index.html` |
| Backend import time | ≤ 2 s | `/usr/bin/time python -c "import palimind.api_server"` |
| `/ready` cold start | ≤ 3 s | API startup log or `curl` timing |
| Ask p95 (offline fixture) | no >10% regression | `python scripts/ask_bench.py` |
| Bundle total (`dist`) | ≤ 12 MB | `du -sh packages/frontend/dist` |
| Backend line coverage | ≥ 68% | `pytest --cov=palimind` |

## Rules

- Heavy libraries (Mermaid/ELK, vis-network, Leaflet, jsPDF, KaTeX,
  highlight.js language packs) must stay behind dynamic imports.
- Only the main shell and the chat surface may be in the initial bundle.
- CSS for lazy views should be imported by the lazy module, not by the shell.
- Hashed assets are immutable; HTML is `no-store`.
- Any budget increase needs a note in the PR and a measurement.

## Baseline (2026-12-04)

| Metric | Value |
|---|---:|
| Main JS | 628 KB raw / 183 KB gzip |
| Main CSS | 294 KB raw / 46 KB gzip |
| `dist` | ~11 MB |
| Backend import | ~1.1 s / 93 MB RSS |
| Backend tests | 967 tests in ~80 s |
