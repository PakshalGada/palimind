"""Entrypoint for the bundled (PyInstaller) Palimind API server."""

from __future__ import annotations

import argparse

from palimind.api_server import run_server
from palimind.settings import SERVER_HOST


def main() -> None:
    parser = argparse.ArgumentParser(description="Palimind API server")
    parser.add_argument("--host", default=SERVER_HOST)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
