# Engineering notes

- [Repository structure](./structure.md) — target feature layout and boundaries.
- [Performance budgets](./performance.md) — bundle, startup and latency gates.
- [Distribution](./distribution.md) — desktop builds, platform bundles and the
  backend runtime.

The local release gate is `make verify`. CI runs the same checks plus the
desktop-native Rust tests and clippy.
