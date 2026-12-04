"""Deployment configuration validation for packaged installs.

PaliMind is local-first: the API binds to loopback and generates its own
bearer token.  A container or reverse-proxy deployment must opt into remote
access explicitly and supply a strong token, otherwise the process refuses to
start rather than silently exposing an unauthenticated API.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
MIN_REMOTE_TOKEN_LENGTH = 24
PLACEHOLDER_TOKENS = frozenset(
    {
        "replace-me",
        "replace-me-with-a-long-random-token",
        "changeme",
        "change-me",
        "change-me-with-a-long-random-token",
    }
)


@dataclass(frozen=True)
class DeploymentConfig:
    host: str
    port: int
    allow_remote: bool
    auth_disabled: bool
    api_token: str
    home: str


def _truthy(value: str) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def from_env(
    env: Mapping[str, str] | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
) -> DeploymentConfig:
    env = dict(os.environ if env is None else env)
    return DeploymentConfig(
        host=str(host or env.get("PALIMIND_HOST") or "127.0.0.1").strip(),
        port=int(port if port is not None else env.get("PALIMIND_PORT") or 8000),
        allow_remote=_truthy(env.get("PALIMIND_ALLOW_REMOTE", "")),
        auth_disabled=_truthy(env.get("PALIMIND_AUTH_DISABLED", "")),
        api_token=str(env.get("PALIMIND_API_TOKEN") or "").strip(),
        home=str(env.get("PALIMIND_HOME") or "~/.palimind").strip(),
    )


def validate(config: DeploymentConfig) -> list[str]:
    errors: list[str] = []
    if not config.host:
        errors.append("host is required")
    elif not config.allow_remote and config.host not in LOOPBACK_HOSTS:
        errors.append(
            f"host {config.host!r} is not loopback; set PALIMIND_ALLOW_REMOTE=true "
            "and PALIMIND_API_TOKEN explicitly to expose the API"
        )
    if not 1 <= int(config.port) <= 65535:
        errors.append(f"port {config.port} is outside 1..65535")
    if not config.home:
        errors.append("PALIMIND_HOME is required")
    if config.allow_remote:
        if config.auth_disabled:
            errors.append("PALIMIND_AUTH_DISABLED must not be set when remote access is enabled")
        if not config.api_token:
            errors.append("PALIMIND_API_TOKEN is required when PALIMIND_ALLOW_REMOTE=true")
        elif config.api_token.lower() in PLACEHOLDER_TOKENS:
            errors.append("PALIMIND_API_TOKEN still contains the example placeholder")
        elif len(config.api_token) < MIN_REMOTE_TOKEN_LENGTH:
            errors.append(
                f"PALIMIND_API_TOKEN must be at least {MIN_REMOTE_TOKEN_LENGTH} characters "
                "when remote access is enabled"
            )
    return errors


def validate_or_exit(config: DeploymentConfig) -> None:
    errors = validate(config)
    if errors:
        raise SystemExit("Invalid PaliMind deployment: " + "; ".join(errors))


__all__ = [
    "DeploymentConfig",
    "LOOPBACK_HOSTS",
    "MIN_REMOTE_TOKEN_LENGTH",
    "PLACEHOLDER_TOKENS",
    "from_env",
    "validate",
    "validate_or_exit",
]
