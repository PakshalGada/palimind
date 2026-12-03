# Release documentation

This folder holds the release gate evidence and user-facing notes for the
current hardening cycle.

- [Phase 11 hardening](./phase-11-hardening.md)
- [Phase 11 release notes](./phase-11-release-notes.md)
- [Agents v2 release notes](./agents-v2-release.md)

## Release gate

A release candidate must pass:

1. `make verify` (backend tests + ruff + mypy + frontend tests + build +
   oxlint + monochrome guard + version check + bundle budget)
2. `make coverage` (backend coverage ≥ 68%)
3. `cargo check --manifest-path apps/desktop/src-tauri/Cargo.toml`
3. `npm audit --omit=dev --prefix packages/frontend`
4. `npm run build --prefix apps/desktop` on Linux, Windows and macOS
5. Responsive QA at 390 / 768 / 1024 / 1440 px
6. Accessibility audit across Chat, Workbench, Chat dialogs, Skill Manager,
   Data Mode and Quick Ask
7. Multimodal path checks for image, audio and video tools

The release workflow itself (tagging, installers, signing) is documented in
`skills/release/SKILL.md` and `.github/workflows/release.yml`.
