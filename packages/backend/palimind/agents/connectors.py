"""Connector boundary for GitHub, 1Password and Bitwarden.

Each connector reports capabilities and status without leaking credentials.
Secrets stay in the connector's own store or CLI session; agent-facing reads
return metadata only.  Transports are injectable so the contract is tested
without the network or a real CLI.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class ConnectorError(RuntimeError):
    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = int(status)


_SECRET_PATTERNS = (
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{10,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{10,})"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{10,}"),
)


def redact(text: Any) -> str:
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub(lambda match: match.group(1)[:4] + "…", value)
    return value[:500]


def _home() -> Path:
    return Path(os.environ.get("PALIMIND_HOME", str(Path.home() / ".palimind"))).expanduser()


def _connector_dir() -> Path:
    path = _home() / "connectors"
    path.mkdir(parents=True, exist_ok=True)
    return path


class HTTPTransport(Protocol):
    def post(self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]: ...

    def post_form(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]: ...

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]: ...


class HttpxTransport:
    def post(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        import httpx

        response = httpx.post(
            url,
            json=payload,
            headers={"Accept": "application/json", **(headers or {})},
            timeout=15.0,
        )
        return self._decode(response)

    def post_form(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        import httpx

        response = httpx.post(
            url,
            data=payload,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
                **(headers or {}),
            },
            timeout=15.0,
        )
        return self._decode(response)

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        import httpx

        response = httpx.get(
            url,
            headers={"Accept": "application/json", **(headers or {})},
            timeout=15.0,
        )
        return self._decode(response)

    @staticmethod
    def _decode(response: Any) -> dict[str, Any]:
        try:
            data = response.json()
        except Exception:  # noqa: BLE001
            raise ConnectorError(redact(response.text), status=response.status_code) from None
        if response.status_code >= 400:
            raise ConnectorError(
                redact(data.get("error_description") or data.get("message") or "request failed"),
                status=response.status_code,
            )
        return data if isinstance(data, dict) else {}


class FakeHTTPTransport:
    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def post(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append(("POST", url, dict(payload)))
        for fragment, data in self.responses.items():
            if fragment in url:
                return dict(data)
        raise ConnectorError("unexpected HTTP call", status=500)

    def post_form(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append(("FORM", url, dict(payload)))
        for fragment, data in self.responses.items():
            if fragment in url:
                return dict(data)
        raise ConnectorError("unexpected HTTP call", status=500)

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        self.calls.append(("GET", url, {}))
        for fragment, data in self.responses.items():
            if fragment in url:
                return dict(data)
        raise ConnectorError("unexpected HTTP call", status=500)


class GitHubConnector:
    id = "github"
    label = "GitHub"

    def __init__(self, *, transport: HTTPTransport | None = None, client_id: str = "") -> None:
        self.transport = transport or HttpxTransport()
        self.client_id = client_id or os.environ.get("PALIMIND_GITHUB_CLIENT_ID", "").strip()

    def _token_path(self) -> Path:
        return _connector_dir() / "github.json"

    def token(self) -> str:
        path = self._token_path()
        if path.exists():
            try:
                data = json.loads(path.read_text("utf-8"))
                return str(data.get("access_token") or "")
            except (OSError, json.JSONDecodeError):
                return ""
        return os.environ.get("GITHUB_TOKEN", "").strip()

    def _save_token(self, token: str, extra: dict[str, Any] | None = None) -> None:
        if not token:
            return
        path = self._token_path()
        path.write_text(
            json.dumps({"access_token": token, **(extra or {})}, separators=(",", ":")),
            "utf-8",
        )
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def capabilities(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "device_flow": bool(self.client_id),
            "installation_tokens": True,
            "repo_search": True,
        }

    def status(self) -> dict[str, Any]:
        token = self.token()
        return {
            **self.capabilities(),
            "configured": bool(self.client_id),
            "connected": bool(token),
            "token_hint": f"…{token[-4:]}" if token else "",
        }

    def device_start(self, scope: str = "repo") -> dict[str, Any]:
        if not self.client_id:
            raise ConnectorError("PALIMIND_GITHUB_CLIENT_ID is not configured", status=503)
        data = self.transport.post(
            "https://github.com/login/device/code",
            {"client_id": self.client_id, "scope": scope},
        )
        return {
            "device_code": data.get("device_code"),
            "user_code": data.get("user_code"),
            "verification_uri": data.get("verification_uri") or data.get("verification_url"),
            "expires_in": int(data.get("expires_in") or 900),
            "interval": int(data.get("interval") or 5),
        }

    def device_poll(self, device_code: str) -> dict[str, Any]:
        if not self.client_id:
            raise ConnectorError("PALIMIND_GITHUB_CLIENT_ID is not configured", status=503)
        data = self.transport.post(
            "https://github.com/login/oauth/access_token",
            {
                "client_id": self.client_id,
                "device_code": str(device_code or ""),
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        )
        if data.get("error"):
            return {
                "connected": False,
                "pending": data.get("error") == "authorization_pending",
                "error": redact(data.get("error_description") or data.get("error")),
            }
        token = str(data.get("access_token") or "")
        if token:
            self._save_token(token, {"scope": data.get("scope"), "saved_at": time.time()})
        return {"connected": bool(token), "pending": False}

    def installation_token(self, installation_id: int, jwt: str) -> dict[str, Any]:
        if not str(jwt or "").strip():
            raise ConnectorError("a GitHub App JWT is required")
        data = self.transport.post(
            f"https://api.github.com/app/installations/{int(installation_id)}/access_tokens",
            {},
            headers={"Authorization": f"Bearer {jwt}", "Accept": "application/vnd.github+json"},
        )
        return {
            "token": data.get("token"),
            "expires_at": data.get("expires_at"),
            "permissions": data.get("permissions") or {},
        }

    def search_repositories(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        token = self.token()
        if not token:
            raise ConnectorError("GitHub is not connected", status=401)
        data = self.transport.get(
            "https://api.github.com/search/repositories?q=" + str(query or "").replace(" ", "+"),
            headers={"Authorization": f"Bearer {token}"},
        )
        return [
            {
                "full_name": item.get("full_name"),
                "html_url": item.get("html_url"),
                "description": item.get("description"),
                "stars": item.get("stargazers_count"),
            }
            for item in (data.get("items") or [])[: max(1, int(limit or 5))]
        ]


class CLITransport(Protocol):
    def run(self, args: list[str], *, input_text: str = "") -> dict[str, Any]: ...


class SubprocessCLITransport:
    def run(self, args: list[str], *, input_text: str = "") -> dict[str, Any]:
        try:
            result = subprocess.run(
                args,
                input=input_text or None,
                capture_output=True,
                text=True,
                timeout=20.0,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ConnectorError(f"{args[0]} is not installed", status=503) from exc
        except subprocess.TimeoutExpired as exc:
            raise ConnectorError(f"{args[0]} timed out", status=504) from exc
        if result.returncode != 0:
            raise ConnectorError(redact(result.stderr or result.stdout), status=400)
        text = result.stdout.strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
            return data if isinstance(data, dict) else {"items": data}
        except json.JSONDecodeError:
            return {"text": text}


class FakeCLITransport:
    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[list[str]] = []

    def run(self, args: list[str], *, input_text: str = "") -> dict[str, Any]:
        self.calls.append(list(args))
        key = " ".join(args[:2])
        for fragment, value in self.responses.items():
            if fragment in key or fragment in " ".join(args):
                return value if isinstance(value, dict) else {"items": value}
        raise ConnectorError(f"unexpected CLI call: {key}", status=500)


class OnePasswordConnector:
    id = "onepassword"
    label = "1Password"

    def __init__(self, *, transport: CLITransport | None = None) -> None:
        self.transport = transport or SubprocessCLITransport()

    def capabilities(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "logins": True, "cards": False}

    def status(self) -> dict[str, Any]:
        try:
            version = self.transport.run(["op", "--version"])
            accounts = self.transport.run(["op", "account", "list", "--format", "json"])
            count = len(accounts.get("items") or [])
        except ConnectorError as exc:
            return {**self.capabilities(), "available": False, "error": redact(str(exc))}
        return {
            **self.capabilities(),
            "available": True,
            "version": str(version.get("text") or "").strip(),
            "accounts": count,
        }

    def list_logins(self, site: str = "") -> list[dict[str, Any]]:
        data = self.transport.run(["op", "item", "list", "--format", "json"])
        items = data.get("items") if isinstance(data, dict) else data
        out: list[dict[str, Any]] = []
        needle = str(site or "").lower().rstrip("/")
        for item in items or []:
            if not isinstance(item, dict):
                continue
            urls = [
                str(url.get("href") or url.get("url") or "")
                for url in (item.get("urls") or [])
                if isinstance(url, dict)
            ]
            if needle and not any(needle in url.lower() for url in urls):
                continue
            out.append(
                {
                    "id": item.get("id"),
                    "title": item.get("title"),
                    "username": item.get("username") or "",
                    "site": urls[0] if urls else "",
                }
            )
        return out

    def get_password(self, item_id: str) -> str:
        """Internal use only; caller must never return the value to a model."""
        data = self.transport.run(["op", "item", "get", str(item_id), "--format", "json"])
        for field in data.get("fields") or []:
            if str(field.get("id") or field.get("label") or "").lower() in ("password", "pass"):
                return str(field.get("value") or "")
        return ""


class BitwardenConnector:
    id = "bitwarden"
    label = "Bitwarden"

    def __init__(self, *, transport: CLITransport | None = None) -> None:
        self.transport = transport or SubprocessCLITransport()

    def capabilities(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "logins": True, "cards": False}

    def status(self) -> dict[str, Any]:
        try:
            data = self.transport.run(["bw", "status"])
        except ConnectorError as exc:
            return {**self.capabilities(), "available": False, "error": redact(str(exc))}
        state = str(data.get("status") or "unknown")
        return {
            **self.capabilities(),
            "available": state in ("unlocked", "locked"),
            "state": state,
            "connected": state == "unlocked",
        }

    def list_logins(self, site: str = "") -> list[dict[str, Any]]:
        args = ["bw", "list", "items"]
        if site:
            args.extend(["--search", str(site)])
        data = self.transport.run(args)
        items = data.get("items") if isinstance(data, dict) else data
        out: list[dict[str, Any]] = []
        for item in items or []:
            if not isinstance(item, dict) or item.get("type") not in (1, "1", "login", None):
                continue
            login = item.get("login") or {}
            out.append(
                {
                    "id": item.get("id"),
                    "title": item.get("name"),
                    "username": login.get("username") or "",
                    "site": (login.get("uris") or [{}])[0].get("uri", "")
                    if isinstance(login.get("uris"), list)
                    else "",
                }
            )
        return out

    def get_password(self, item_id: str) -> str:
        data = self.transport.run(["bw", "get", "password", str(item_id)])
        return str(data.get("text") or "")


@dataclass
class ConnectorRegistry:
    github: GitHubConnector
    onepassword: OnePasswordConnector
    bitwarden: BitwardenConnector

    def capabilities(self) -> list[dict[str, Any]]:
        return [
            self.github.capabilities(),
            self.onepassword.capabilities(),
            self.bitwarden.capabilities(),
        ]

    def status(self) -> list[dict[str, Any]]:
        return [
            self.github.status(),
            self.onepassword.status(),
            self.bitwarden.status(),
        ]


def default_registry() -> ConnectorRegistry:
    return ConnectorRegistry(
        github=GitHubConnector(),
        onepassword=OnePasswordConnector(),
        bitwarden=BitwardenConnector(),
    )


registry = default_registry()


__all__ = [
    "BitwardenConnector",
    "CLITransport",
    "ConnectorError",
    "ConnectorRegistry",
    "FakeCLITransport",
    "FakeHTTPTransport",
    "GitHubConnector",
    "HTTPTransport",
    "HttpxTransport",
    "OnePasswordConnector",
    "SubprocessCLITransport",
    "default_registry",
    "redact",
    "registry",
]
