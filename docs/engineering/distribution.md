# Building and shipping the desktop app

Palimind ships as a Tauri desktop app. Linux is the first-class target; the
same shell builds on Windows and macOS.

## Local build

```bash
npm ci
npm ci --prefix packages/frontend
npm run build --prefix apps/desktop
```

`apps/desktop/src-tauri/tauri.conf.json` runs
`scripts/prepare-desktop.mjs`, which:

1. builds the React bundle,
2. builds a self-contained Python backend with
   `scripts/bundle_backend.py` (PyInstaller onefile) and stages it under
   `src-tauri/resources/backend`, and
3. on Linux, builds and stages the `palimind-desktop` sidecar.

Set `PALIMIND_SKIP_BACKEND_BUNDLE=1` for a fast UI-only build. The bundled
server is launched directly by the Tauri shell; `PALIMIND_BACKEND_ROOT` is
only the source-checkout fallback.

Artifacts land in `apps/desktop/src-tauri/target/release/bundle/` (or the
`CARGO_TARGET_DIR` equivalent).

## Platform bundles

| Platform | Config | Targets |
|---|---|---|
| Linux | `tauri.linux.conf.json` | AppImage, deb + sidecar |
| Windows | `tauri.windows.conf.json` | NSIS, MSI |
| macOS | `tauri.macos.conf.json` | app, DMG |

The Linux config is the only one with `bundle.externalBin`, because desktop
control (AT-SPI2) is Linux-only. Windows and macOS builds skip the sidecar.

### Linux build prerequisites

The AppImage bundler expects `pkg-config --libs-only-L ayatana-appindicator3-0.1`
to resolve. On Debian/Ubuntu install the development package:

```bash
sudo apt-get install libayatana-appindicator3-dev
```

Without it, Tauri compiles the app but aborts while copying tray libraries.

## Releases

`.github/workflows/release.yml` builds all three platforms on a `v*` tag and
attaches a draft GitHub Release. Version numbers are checked by
`node scripts/check-versions.mjs`; bump every manifest together.

## Updates and signing

The updater is configured in `tauri.conf.json` and points at:

```
https://github.com/PakshalGada/palimind/releases/latest/download/latest.json
```

The public signing key is committed. The private key used by
`tauri signer generate` must be added to the repository as the
`TAURI_SIGNING_PRIVATE_KEY` Actions secret (and
`TAURI_SIGNING_PRIVATE_KEY_PASSWORD` when one is set). Without it, tagged
release builds cannot sign updater artifacts.

`createUpdaterArtifacts` is enabled, so a local `tauri build` needs:

```bash
export TAURI_SIGNING_PRIVATE_KEY_PATH="$HOME/.tauri/palimind.key"
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD=""
```

Settings → Updates checks for a signed release and installs it in place.

## Backend runtime

In packaged builds the Tauri shell launches the bundled
`resources/backend/palimind-server` binary. In a source checkout it falls back
to `python -m palimind.api_server` from one of:

1. `PALIMIND_BACKEND_ROOT`,
2. `<project-root>/packages/backend`.

The base Python install is deliberately lean. Heavy runtimes are opt-in:

| Extra | Adds |
|---|---|
| `[ml]` | sentence-transformers / PyTorch embeddings |
| `[ocr]` | easyocr image OCR |
| `[voice]` | Faster-Whisper transcription, Kokoro speech |
| `[data]` | pandas, DuckDB, Matplotlib for Data Mode |

The app detects a missing pack and reports the exact install command. A future
release can bundle a Python runtime as a sidecar; the `PALIMIND_BACKEND_ROOT`
hook is the boundary for that work.
