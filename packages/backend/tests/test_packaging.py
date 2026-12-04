"""Packaging and deployment contract checks.

These tests stay deterministic: they parse the committed Docker, Compose and
systemd files and exercise the deployment validator; they never start a
container or bind a port.
"""

from __future__ import annotations

import configparser
import urllib.request
from pathlib import Path

import yaml

from palimind import healthcheck
from palimind.deploy import from_env, validate

ROOT = Path(__file__).resolve().parents[3]


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_dockerfile_is_multistage_nonroot_and_healthchecked() -> None:
    text = _text("Dockerfile")
    assert "AS ui" in text
    assert "AS deps" in text
    assert "AS runtime" in text
    assert "npm run build --prefix packages/frontend" in text
    assert "PALIMIND_UI_DIR=/app/ui" in text
    assert "PALIMIND_ALLOW_REMOTE=false" in text
    assert "USER palimind" in text
    assert "EXPOSE 8000" in text
    assert "HEALTHCHECK" in text
    assert "python\", \"-m\", \"palimind.healthcheck\"" in text
    assert "ENTRYPOINT [\"/usr/bin/tini\", \"--\"]" in text


def test_compose_is_loopback_by_default_and_requires_a_token() -> None:
    data = yaml.safe_load(_text("compose.yaml"))
    service = data["services"]["palimind"]
    assert service["restart"] == "unless-stopped"
    assert service["ports"] == ["127.0.0.1:${PALIMIND_PORT:-8000}:8000"]
    env = service["environment"]
    assert env["PALIMIND_ALLOW_REMOTE"] == "true"
    assert ":?" in env["PALIMIND_API_TOKEN"]
    assert env["PALIMIND_HOME"] == "/data"
    assert service["volumes"] == ["palimind-data:/data"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert "ALL" in service["cap_drop"]
    assert "palimind.healthcheck" in service["healthcheck"]["test"]
    ollama = data["services"]["ollama"]
    assert ollama["ports"] == ["127.0.0.1:11434:11434"]
    assert set(data["volumes"]) == {"palimind-data", "ollama-models"}


def test_systemd_unit_is_local_only_and_hardened() -> None:
    text = _text("deploy/systemd/palimind.service")
    parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
    parser.read_string(text)
    service = parser["Service"]
    assert service["User"] == "palimind"
    assert "Environment=PALIMIND_HOME=/var/lib/palimind" in text
    assert "Environment=PALIMIND_ALLOW_REMOTE=false" in text
    assert "palimind.api_server" in service["ExecStart"]
    assert "--host 127.0.0.1" in service["ExecStart"]
    assert "palimind.healthcheck" in service["ExecStartPost"]
    assert service["Restart"] == "on-failure"
    assert service["NoNewPrivileges"] == "yes"
    assert service["ProtectSystem"] == "strict"
    assert service["ReadWritePaths"] == "/var/lib/palimind"
    assert service["UMask"] == "0077"


def test_systemd_env_example_is_local_and_optional() -> None:
    text = _text("deploy/systemd/palimind.env.example")
    assert "PALIMIND_ALLOW_REMOTE=false" in text
    assert "# PALIMIND_ALLOW_REMOTE=true" in text
    assert "# PALIMIND_API_TOKEN=replace-me" in text


def test_container_env_example_has_placeholders_not_secrets() -> None:
    text = _text(".env.example")
    assert "PALIMIND_PORT=8000" in text
    assert "PALIMIND_API_TOKEN=replace-me" in text
    assert len("replace-me-with-a-long-random-token") >= 24


def test_healthcheck_probe_accepts_2xx_and_rejects_failures(monkeypatch) -> None:
    class Response:
        status = 200

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Response())
    assert healthcheck.check("http://127.0.0.1:8000/health") is True

    def fail(*args: object, **kwargs: object) -> object:
        raise OSError("unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    assert healthcheck.check("http://127.0.0.1:8000/health") is False


def test_deployment_validation_local_defaults_are_safe() -> None:
    config = from_env({}, host="127.0.0.1", port=8000)
    assert validate(config) == []
    assert from_env({}, host="localhost").allow_remote is False


def test_deployment_validation_requires_token_for_remote() -> None:
    missing = from_env({"PALIMIND_ALLOW_REMOTE": "true"}, host="0.0.0.0")
    assert any("PALIMIND_API_TOKEN is required" in item for item in validate(missing))

    short = from_env(
        {"PALIMIND_ALLOW_REMOTE": "true", "PALIMIND_API_TOKEN": "too-short"},
        host="0.0.0.0",
    )
    assert any("at least 24" in item for item in validate(short))

    placeholder = from_env(
        {
            "PALIMIND_ALLOW_REMOTE": "true",
            "PALIMIND_API_TOKEN": "replace-me-with-a-long-random-token",
        },
        host="0.0.0.0",
    )
    assert any("placeholder" in item for item in validate(placeholder))

    good = from_env(
        {
            "PALIMIND_ALLOW_REMOTE": "true",
            "PALIMIND_API_TOKEN": "x" * 24,
        },
        host="0.0.0.0",
    )
    assert validate(good) == []


def test_deployment_validation_rejects_unsafe_combinations() -> None:
    exposed = from_env({}, host="0.0.0.0")
    assert any("not loopback" in item for item in validate(exposed))

    disabled = from_env(
        {
            "PALIMIND_ALLOW_REMOTE": "true",
            "PALIMIND_AUTH_DISABLED": "true",
            "PALIMIND_API_TOKEN": "x" * 32,
        },
        host="0.0.0.0",
    )
    assert any("AUTH_DISABLED" in item for item in validate(disabled))

    bad_port = from_env({}, host="127.0.0.1", port=0)
    assert any("port 0" in item for item in validate(bad_port))
