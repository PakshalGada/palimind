#!/usr/bin/env python3
"""Build a self-contained Palimind API server and stage it for Tauri.

The bundle is a single-file PyInstaller executable. Tauri copies it into the app's
resources directory; the shell launches `palimind-server --port ...` instead
of relying on a system Python.

Heavy optional runtimes that pull CUDA/PyTorch are excluded. The base app,
voice transcription/synthesis, data mode and Office/PDF export are included;
OCR and sentence-transformer embeddings remain opt-in packs for source
installs.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "packages" / "backend"
# A venv built from a shared-library CPython is required by PyInstaller.
# Local dev machines often have a statically linked system Python, so prefer
# the dedicated bundle venv when it exists.
BUNDLE_PYTHON = ROOT / ".venv-bundle" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if (
    BUNDLE_PYTHON.exists()
    and not os.environ.get("PALIMIND_BUNDLE_REEXEC")
    and Path(sys.executable).resolve() != BUNDLE_PYTHON.resolve()
):
    env = dict(os.environ, PALIMIND_BUNDLE_REEXEC="1")
    os.execve(str(BUNDLE_PYTHON), [str(BUNDLE_PYTHON), __file__, *sys.argv[1:]], env)
FRONTEND_DIST = ROOT / "packages" / "frontend" / "dist"
BUILD_DIR = ROOT / "build" / "backend-bundle"
STAGE_DIR = ROOT / "apps" / "desktop" / "src-tauri" / "resources" / "backend"

EXCLUDES = [
    "torch",
    "torchvision",
    "torchaudio",
    "sentence_transformers",
    "easyocr",
    "transformers",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "IPython",
    "pytest",
]

HIDDEN_IMPORTS = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
]


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("[bundle-backend]", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        run([sys.executable, "-m", "pip", "install", "pyinstaller>=6.6"])


def build() -> None:
    ensure_pyinstaller()
    if not FRONTEND_DIST.exists():
        run(["npm", "run", "build", "--prefix", "packages/frontend"], cwd=ROOT)

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    BUILD_DIR.mkdir(parents=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "palimind-server",
        "--distpath",
        str(BUILD_DIR / "dist"),
        "--workpath",
        str(BUILD_DIR / "work"),
        "--specpath",
        str(BUILD_DIR),
        "--paths",
        str(BACKEND),
        "--collect-submodules",
        "palimind",
        "--collect-data",
        "palimind",
        "--collect-all",
        "faiss",
        "--collect-all",
        "pymupdf",
        *[f"--hidden-import={name}" for name in HIDDEN_IMPORTS],
        *[f"--exclude-module={name}" for name in EXCLUDES],
        str(ROOT / "scripts" / "palimind_server_entry.py"),
    ]
    run(cmd, cwd=ROOT)

    source = BUILD_DIR / "dist" / "palimind-server"
    if not source.exists():
        raise SystemExit(f"PyInstaller output missing: {source}")

    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    target_binary = STAGE_DIR / ("palimind-server.exe" if os.name == "nt" else "palimind-server")
    shutil.copy2(source, target_binary)
    if os.name != "nt":
        target_binary.chmod(0o755)

    # The bundled server serves the SPA from its own resources.
    ui_target = STAGE_DIR / "ui"
    if UI_TARGET := os.environ.get("PALIMIND_UI_DIR"):
        ui_source = Path(UI_TARGET)
    else:
        ui_source = FRONTEND_DIST
    if ui_source.exists():
        if ui_target.exists():
            shutil.rmtree(ui_target)
        shutil.copytree(ui_source, ui_target)

    print(f"[bundle-backend] staged {STAGE_DIR}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip", action="store_true", help="Skip when no bundle is wanted")
    args = parser.parse_args()
    if args.skip:
        print("[bundle-backend] skipped")
    else:
        build()
