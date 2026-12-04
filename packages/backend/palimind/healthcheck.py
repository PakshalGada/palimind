"""Readiness probe for Docker and systemd deployments.

The ``/health`` endpoint is public and loopback-only inside the process, so
both the container and the unit can call this without a bearer token.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8000/health"


def check(url: str = DEFAULT_URL, timeout: float = 4.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= int(getattr(response, "status", 200)) < 300
    except Exception:  # noqa: BLE001 - unreachable is simply not ready
        return False


def wait(url: str = DEFAULT_URL, seconds: float = 60.0, interval: float = 1.0) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if check(url):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(max(0.1, interval))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the PaliMind health endpoint")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=4.0)
    parser.add_argument("--wait", type=float, default=0.0)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args(argv)
    ok = (
        wait(args.url, args.wait, args.interval)
        if args.wait > 0
        else check(args.url, args.timeout)
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
