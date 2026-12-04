"""Detect and update optional provider runtimes.

PaliMind does not bundle provider CLIs.  This service reports what is installed,
checks versions and health with the runtime's own ``--version`` command, and
offers an explicit update path.  Updates are disabled by default; enabling them
requires ``PALIMIND_ALLOW_RUNTIME_UPDATES=1`` and the command comes from a
fixed per-runtime table or an explicit environment override (never from the
request body).
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Runner = Callable[..., dict[str, Any]]
Which = Callable[[str], str | None]

_VERSION_RE = re.compile(r"\bv?(\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.-]+)?)\b")


@dataclass(frozen=True)
class RuntimeSpec:
    provider_id: str
    command_env: str
    default_command: tuple[str, ...] = ()
    version_args: tuple[str, ...] = ("--version",)
    update_command: tuple[str, ...] | None = None
    min_version_env: str = ""


SPECS: dict[str, RuntimeSpec] = {
    "codex": RuntimeSpec(
        "codex",
        "PALIMIND_CODEX_COMMAND",
        ("codex",),
        update_command=("npm", "install", "-g", "@openai/codex@latest"),
        min_version_env="PALIMIND_CODEX_MIN_VERSION",
    ),
    "claude": RuntimeSpec(
        "claude",
        "PALIMIND_CLAUDE_COMMAND",
        ("claude",),
        update_command=("npm", "install", "-g", "@anthropic-ai/claude-code@latest"),
        min_version_env="PALIMIND_CLAUDE_MIN_VERSION",
    ),
    "opencode": RuntimeSpec(
        "opencode",
        "PALIMIND_OPENCODE_COMMAND",
        ("opencode",),
        update_command=("npm", "install", "-g", "opencode-ai@latest"),
        min_version_env="PALIMIND_OPENCODE_MIN_VERSION",
    ),
    "gemini": RuntimeSpec(
        "gemini",
        "PALIMIND_GEMINI_COMMAND",
        ("gemini",),
        update_command=("npm", "install", "-g", "@google/gemini-cli@latest"),
        min_version_env="PALIMIND_GEMINI_MIN_VERSION",
    ),
    "ollama": RuntimeSpec(
        "ollama",
        "PALIMIND_OLLAMA_COMMAND",
        ("ollama",),
        min_version_env="PALIMIND_OLLAMA_MIN_VERSION",
    ),
    "grok": RuntimeSpec("grok", "PALIMIND_GROK_COMMAND"),
    "cursor": RuntimeSpec("cursor", "PALIMIND_CURSOR_COMMAND"),
    "cline": RuntimeSpec("cline", "PALIMIND_CLINE_COMMAND"),
    "pi": RuntimeSpec("pi", "PALIMIND_PI_COMMAND"),
    "muse": RuntimeSpec("muse", "PALIMIND_MUSE_COMMAND"),
    "inception": RuntimeSpec("inception", "PALIMIND_INCEPTION_COMMAND"),
    "custom-acp": RuntimeSpec("custom-acp", "PALIMIND_CUSTOM_ACP_COMMAND"),
    "acp": RuntimeSpec("acp", "PALIMIND_ACP_COMMAND"),
}


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _command(spec: RuntimeSpec, env: Mapping[str, str]) -> list[str]:
    raw = str(env.get(spec.command_env) or "").strip()
    if raw:
        try:
            return shlex.split(raw)
        except ValueError:
            return [raw]
    return list(spec.default_command)


def _default_runner(args: list[str], *, timeout: float = 60.0) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=max(1.0, timeout),
            check=False,
        )
    except FileNotFoundError:
        return {"code": 127, "stdout": "", "stderr": "command not found"}
    except subprocess.TimeoutExpired:
        return {"code": 124, "stdout": "", "stderr": "timed out"}
    except OSError as exc:
        return {"code": 126, "stdout": "", "stderr": str(exc)}
    return {
        "code": int(proc.returncode),
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
    }


def _resolve(command: list[str], which: Which) -> str | None:
    if not command:
        return None
    first = command[0]
    if Path(first).is_file():
        return first
    return which(first)


def _version(text: str) -> str:
    match = _VERSION_RE.search(text or "")
    return match.group(1) if match else ""


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = [int(part) for part in re.findall(r"\d+", value or "")[:4]]
    return tuple(parts + [0] * (4 - len(parts)))


def _version_ok(version: str, minimum: str) -> bool:
    if not minimum:
        return True
    if not version:
        return False
    return _version_tuple(version) >= _version_tuple(minimum)


def _tail(text: str, limit: int = 2000) -> str:
    return (text or "").strip()[-limit:]


def probe(
    provider_id: str,
    *,
    which: Which | None = None,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    spec = SPECS.get(str(provider_id))
    if spec is None:
        raise KeyError(f"Unknown provider runtime: {provider_id}")
    env = _env(env)
    command = _command(spec, env)
    update_command = _update_command(spec, env)
    base: dict[str, Any] = {
        "id": spec.provider_id,
        "command": " ".join(shlex.quote(part) for part in command),
        "installed": False,
        "path": "",
        "version": "",
        "healthy": False,
        "version_ok": False,
        "minimum_version": str(env.get(spec.min_version_env) or ""),
        "update_supported": update_command is not None,
        "update_command": (
            " ".join(shlex.quote(part) for part in update_command) if update_command else ""
        ),
        "error": "",
    }
    if not command:
        base["error"] = f"set {spec.command_env} to the runtime executable"
        return base
    path = _resolve(command, which or shutil.which)
    if not path:
        base["error"] = f"not found: {command[0]}"
        return base
    run = (runner or _default_runner)(
        [path, *command[1:], *spec.version_args], timeout=15.0
    )
    output = f"{run.get('stdout') or ''}\n{run.get('stderr') or ''}".strip()
    version = _version(output)
    base.update(
        {
            "installed": True,
            "path": path,
            "version": version,
            "healthy": int(run.get("code") or 0) == 0 and bool(output),
            "version_ok": _version_ok(version, str(base["minimum_version"])),
        }
    )
    if int(run.get("code") or 0) != 0:
        base["error"] = _tail(output) or f"exit code {run.get('code')}"
    elif not output:
        base["error"] = "version command produced no output"
    elif not base["version_ok"]:
        base["error"] = (
            f"version {version or 'unknown'} is below required {base['minimum_version']}"
        )
    return base


def status(
    *,
    which: Which | None = None,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    return [
        probe(provider_id, which=which, runner=runner, env=env)
        for provider_id in SPECS
    ]


def _update_command(spec: RuntimeSpec, env: Mapping[str, str]) -> list[str] | None:
    override = str(env.get(f"PALIMIND_{spec.provider_id.upper().replace('-', '_')}_UPDATE_COMMAND") or "").strip()
    if override:
        try:
            return shlex.split(override)
        except ValueError:
            return [override]
    return list(spec.update_command) if spec.update_command else None


def update(
    provider_id: str,
    *,
    dry_run: bool = True,
    which: Which | None = None,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    allow: bool | None = None,
) -> dict[str, Any]:
    spec = SPECS.get(str(provider_id))
    if spec is None:
        raise KeyError(f"Unknown provider runtime: {provider_id}")
    env = _env(env)
    before = probe(provider_id, which=which, runner=runner, env=env)
    command = _update_command(spec, env)
    if command is None:
        return {
            "id": spec.provider_id,
            "status": "manual",
            "before": before,
            "after": None,
            "command": "",
            "instructions": (
                f"{spec.provider_id} has no built-in updater. Update it with its "
                "own installer, or set "
                f"PALIMIND_{spec.provider_id.upper().replace('-', '_')}_UPDATE_COMMAND."
            ),
            "output": "",
        }
    rendered = " ".join(shlex.quote(part) for part in command)
    if dry_run:
        return {
            "id": spec.provider_id,
            "status": "planned",
            "before": before,
            "after": None,
            "command": rendered,
            "instructions": "Set dry_run=false to run this command.",
            "output": "",
        }
    allowed = (
        _truthy(env.get("PALIMIND_ALLOW_RUNTIME_UPDATES"))
        if allow is None
        else bool(allow)
    )
    if not allowed:
        raise PermissionError(
            "Runtime updates are disabled. Set PALIMIND_ALLOW_RUNTIME_UPDATES=1 "
            "to allow the fixed update commands."
        )
    result = (runner or _default_runner)(command, timeout=600.0)
    output = f"{result.get('stdout') or ''}\n{result.get('stderr') or ''}".strip()
    after = probe(provider_id, which=which, runner=runner, env=env)
    healthy = bool(after.get("healthy")) and bool(after.get("version_ok"))
    changed = bool(after.get("version")) and after.get("version") != before.get("version")
    status_text = "updated" if int(result.get("code") or 0) == 0 and healthy else "failed"
    if status_text == "updated" and not changed and before.get("installed"):
        status_text = "up-to-date"
    return {
        "id": spec.provider_id,
        "status": status_text,
        "before": before,
        "after": after,
        "command": rendered,
        "instructions": "",
        "output": _tail(output),
        "exit_code": int(result.get("code") or 0),
    }


__all__ = ["SPECS", "RuntimeSpec", "probe", "status", "update"]
