"""Transfer agent archives between PaliMind instances.

The remote side uses the same archive format and import path as a local
upload, so validation, secret stripping and rollback apply unchanged.  Only the
instance URL and token are supplied by the caller; the archive itself is
validated locally before any agent is created.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from palimind.agents import agent_archive

MAX_RESPONSE_BYTES = agent_archive.MAX_ARCHIVE_BYTES
DEFAULT_TIMEOUT = 60.0
_METADATA_HOSTS = {
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
    "instance-data",
}
_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
}


class TransferError(ValueError):
    pass


def _api_base(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        raise TransferError("remote instance URL is required")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        raise TransferError("remote instance URL must use http or https")
    if not parts.hostname:
        raise TransferError("remote instance URL needs a host")
    if parts.username or parts.password:
        raise TransferError("put the token in the token field, not in the URL")
    host = parts.hostname.lower().rstrip(".")
    if host in _METADATA_HOSTS:
        raise TransferError("refusing to contact a cloud metadata host")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
    except OSError as exc:
        raise TransferError(f"could not resolve remote host: {host}") from exc
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            continue
        if address in _METADATA_IPS or address.is_link_local:
            raise TransferError("refusing to contact a link-local or metadata address")
        if address.is_multicast or address.is_unspecified:
            raise TransferError("refusing to contact a multicast or unspecified address")
    path = parts.path.rstrip("/")
    if path.endswith("/api/v2"):
        pass
    elif path.endswith("/api"):
        path = f"{path}/v2"
    else:
        path = f"{path}/api/v2"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _headers(token: str) -> dict[str, str]:
    token = str(token or "").strip()
    if not token:
        raise TransferError("an API token is required for remote transfer")
    return {"Authorization": f"Bearer {token}"}


def _client(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    return httpx.Client(timeout=DEFAULT_TIMEOUT, follow_redirects=False, trust_env=False), True


def _fetch_archive(base: str, token: str, agent_ids: list[str], client: httpx.Client) -> bytes:
    params = {"ids": ",".join(agent_ids)} if agent_ids else {}
    chunks: list[bytes] = []
    total = 0
    with client.stream(
        "GET",
        f"{base}/agents/export",
        params=params,
        headers=_headers(token),
    ) as response:
        if response.status_code != 200:
            detail = response.read().decode("utf-8", "replace")[:500]
            raise TransferError(
                f"remote export failed ({response.status_code}): {detail or 'no detail'}"
            )
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise TransferError("remote archive is too large")
            chunks.append(chunk)
    if not chunks:
        raise TransferError("remote export returned an empty archive")
    return b"".join(chunks)


def pull(
    url: str,
    token: str,
    *,
    agent_ids: list[str] | None = None,
    conflict: str = "rename",
    dry_run: bool = True,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch an archive from another instance; validate before importing."""
    base = _api_base(url)
    ids = [str(item) for item in (agent_ids or []) if str(item)]
    http, owned = _client(client)
    try:
        data = _fetch_archive(base, token, ids, http)
    finally:
        if owned:
            http.close()
    preview = agent_archive.preview_import(data, conflict=conflict)
    if dry_run:
        return {"status": "preview", "remote": base, "preview": preview}
    result = agent_archive.import_agents(data, conflict=conflict)
    return {
        "status": "imported",
        "remote": base,
        "preview": preview,
        "result": result,
    }


def push(
    url: str,
    token: str,
    *,
    agent_ids: list[str] | None = None,
    conflict: str = "rename",
    include_memories: bool = True,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Export locally and POST the archive to another instance's import route."""
    base = _api_base(url)
    ids = [str(item) for item in (agent_ids or []) if str(item)]
    if not ids:
        raise TransferError("choose at least one agent to push")
    payload = agent_archive.export_agents(ids, include_memories=include_memories)
    http, owned = _client(client)
    try:
        response = http.post(
            f"{base}/agents/import",
            params={"conflict": conflict},
            content=payload,
            headers={
                **_headers(token),
                "Content-Type": "application/zip",
            },
        )
        text = response.text[:2000]
        if response.status_code >= 400:
            raise TransferError(
                f"remote import failed ({response.status_code}): {text or 'no detail'}"
            )
        try:
            remote = json.loads(text or "{}")
        except json.JSONDecodeError:
            remote = {"raw": text}
    finally:
        if owned:
            http.close()
    return {
        "status": "pushed",
        "remote": base,
        "bytes": len(payload),
        "result": remote,
    }


__all__ = ["TransferError", "pull", "push"]
