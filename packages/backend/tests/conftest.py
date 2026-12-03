"""Shared test configuration.

Tests exercise the ASGI app in-process and are not a deployed service, so the
bearer-token gate is disabled here. Production defaults remain authenticated.
"""

from __future__ import annotations

import os

os.environ.setdefault("PALIMIND_AUTH_DISABLED", "1")
# The trigger engine's wall-clock loop must not fire during unit tests; tests
# call trigger_service.tick() with an explicit clock.
os.environ.setdefault("PALIMIND_TRIGGERS", "0")
