"""Cross-platform Computer Use driver boundary.

The Linux AT-SPI client, a macOS AppleScript driver and a Windows PowerShell
driver sit behind one protocol so the tool layer does not care which desktop it
drives.  The protocol keeps observation and action separate; policy, approvals
and audit stay in ``tool.py``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class DesktopDriver(Protocol):
    backend: str

    def status(self) -> dict[str, Any]: ...

    def list_apps(self) -> list[dict[str, Any]]: ...

    def snapshot(self, app: str = "", window_id: str = "", **kwargs: Any) -> dict[str, Any]: ...

    def find(
        self,
        app: str = "",
        window_id: str = "",
        *,
        role: str = "",
        name: str = "",
        text: str = "",
        limit: int = 20,
        **kwargs: Any,
    ) -> dict[str, Any]: ...

    def act(self, action: str, **kwargs: Any) -> dict[str, Any]: ...

    def screenshot(self, path: str = "", **kwargs: Any) -> dict[str, Any]: ...

    def launch(self, app: str) -> dict[str, Any]: ...

    def close(self, app: str) -> dict[str, Any]: ...

    def release_input(self) -> None: ...


class NativeDesktopDriver:
    """Adapter over the existing ``palimind-desktop`` Linux client."""

    backend = "linux-atspi"

    def __init__(self) -> None:
        from .client import get_client

        self.client = get_client()

    def status(self) -> dict[str, Any]:
        return {"backend": self.backend, "available": True, "platform": sys.platform}

    @staticmethod
    def _data(result: dict[str, Any]) -> dict[str, Any]:
        if isinstance(result, dict) and isinstance(result.get("data"), dict):
            return result["data"]
        return result if isinstance(result, dict) else {}

    def list_apps(self) -> list[dict[str, Any]]:
        result = self._data(self.client.apps(kind="apps"))
        return list(result.get("apps") or [])

    def snapshot(self, app: str = "", window_id: str = "", **kwargs: Any) -> dict[str, Any]:
        return self._data(self.client.snapshot(app=app, window_id=window_id, **kwargs))

    def find(
        self,
        app: str = "",
        window_id: str = "",
        *,
        role: str = "",
        name: str = "",
        text: str = "",
        limit: int = 20,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self._data(
            self.client.find(
                app=app,
                window_id=window_id,
                role=role,
                name=name,
                text=text,
                limit=limit,
                **kwargs,
            )
        )

    def act(self, action: str, **kwargs: Any) -> dict[str, Any]:
        return self._data(self.client.act(action=action, **kwargs))

    def screenshot(self, path: str = "", **kwargs: Any) -> dict[str, Any]:
        return self._data(
            self.client.screenshot(path=path) if path else self.client.screenshot()
        )

    def launch(self, app: str) -> dict[str, Any]:
        return self._data(self.client.act(action="launch", app=app))

    def close(self, app: str) -> dict[str, Any]:
        return self._data(self.client.act(action="close", app=app))

    def release_input(self) -> None:
        self.client.stop()


class CommandDriver:
    """Shared helper for command-backed drivers (macOS/Windows)."""

    backend = "command"

    def _run(self, args: list[str], *, timeout: float = 20.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _available(self) -> bool:
        return False

    def status(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "available": self._available(),
            "platform": sys.platform,
        }

    def release_input(self) -> None:
        return None


class MacOSDriver(CommandDriver):
    backend = "macos-ax"

    def _available(self) -> bool:
        return sys.platform == "darwin" and bool(shutil.which("osascript"))

    def _script(self, script: str, *, timeout: float = 20.0) -> str:
        result = self._run(["osascript", "-e", script], timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "osascript failed")
        return result.stdout.strip()

    def list_apps(self) -> list[dict[str, Any]]:
        try:
            names = self._script(
                'tell application "System Events" to get name of every process '
                "whose background only is false"
            )
        except Exception:  # noqa: BLE001 - permission or AppleScript missing
            return []
        return [{"name": name.strip(), "app": name.strip()} for name in names.split(",") if name.strip()]

    def snapshot(self, app: str = "", window_id: str = "", **_: Any) -> dict[str, Any]:
        if not app:
            return {"backend": self.backend, "windows": [], "nodes": []}
        try:
            titles = self._script(
                f'tell application "System Events" to tell process "{app}" '
                "to get name of every window"
            )
        except Exception as exc:  # noqa: BLE001
            return {"backend": self.backend, "app": app, "windows": [], "error": str(exc)}
        windows = [
            {"id": str(index + 1), "title": title.strip(), "app": app}
            for index, title in enumerate(titles.split(","))
            if title.strip()
        ]
        return {"backend": self.backend, "app": app, "windows": windows, "nodes": windows}

    def find(
        self,
        app: str = "",
        window_id: str = "",
        *,
        role: str = "",
        name: str = "",
        text: str = "",
        limit: int = 20,
        **_: Any,
    ) -> dict[str, Any]:
        snap = self.snapshot(app=app, window_id=window_id)
        needle = (name or text).lower()
        nodes = [
            node
            for node in snap.get("nodes") or []
            if (not needle or needle in str(node.get("title") or "").lower())
        ]
        return {"nodes": nodes[: max(1, int(limit or 20))], "backend": self.backend}

    def act(self, action: str, **kwargs: Any) -> dict[str, Any]:
        action = str(action or "").lower()
        try:
            if action in ("type_text", "type") and kwargs.get("text") is not None:
                self._script(
                    'tell application "System Events" to keystroke '
                    + json.dumps(str(kwargs.get("text")))
                )
                return {"ok": True, "action": action}
            if action == "press_key" and kwargs.get("key"):
                key = str(kwargs["key"]).split("+")[-1]
                self._script(
                    f'tell application "System Events" to key code '
                    f'"{_mac_keycode(key)}"'
                )
                return {"ok": True, "action": action}
            if action in ("launch", "close") and kwargs.get("app"):
                return self.launch(str(kwargs["app"])) if action == "launch" else self.close(str(kwargs["app"]))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": action, "error": str(exc)}
        return {"ok": False, "action": action, "error": "unsupported on macOS driver"}

    def screenshot(self, path: str = "", **_: Any) -> dict[str, Any]:
        target = path or os.path.join(os.environ.get("TMPDIR", "/tmp"), "palimind-screen.png")
        result = self._run(["screencapture", "-x", target])
        if result.returncode != 0:
            return {"ok": False, "error": result.stderr.strip() or "screencapture failed"}
        return {"ok": True, "path": target}

    def launch(self, app: str) -> dict[str, Any]:
        result = self._run(["open", "-a", str(app)])
        return {"ok": result.returncode == 0, "app": app, "error": result.stderr.strip()}

    def close(self, app: str) -> dict[str, Any]:
        try:
            self._script(f'tell application "{app}" to quit')
            return {"ok": True, "app": app}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "app": app, "error": str(exc)}


def _mac_keycode(key: str) -> int:
    mapping = {"enter": 36, "return": 36, "tab": 48, "escape": 53, "space": 49}
    return mapping.get(key.lower(), 36)


class WindowsDriver(CommandDriver):
    backend = "windows-uia"

    def _available(self) -> bool:
        return sys.platform.startswith("win") and bool(shutil.which("powershell"))

    def _powershell(self, script: str, *, timeout: float = 20.0) -> str:
        result = self._run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=timeout,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "powershell failed")
        return result.stdout.strip()

    def list_apps(self) -> list[dict[str, Any]]:
        try:
            out = self._powershell(
                "Get-Process | Where-Object { $_.MainWindowTitle } | "
                "Select-Object -ExpandProperty ProcessName"
            )
        except Exception:  # noqa: BLE001
            return []
        return [{"name": name, "app": name} for name in out.splitlines() if name.strip()]

    def snapshot(self, app: str = "", window_id: str = "", **_: Any) -> dict[str, Any]:
        try:
            out = self._powershell(
                "Get-Process | Where-Object { $_.MainWindowTitle } | "
                "ForEach-Object { \"$($_.Id)|$($_.ProcessName)|$($_.MainWindowTitle)\" }"
            )
        except Exception as exc:  # noqa: BLE001
            return {"backend": self.backend, "windows": [], "error": str(exc)}
        windows = []
        for line in out.splitlines():
            parts = line.split("|", 2)
            if len(parts) != 3:
                continue
            process_id, process_name, title = parts
            windows.append(
                {"id": process_id, "app": process_name, "title": title, "name": title}
            )
        if app:
            windows = [item for item in windows if str(item.get("app")).lower() == app.lower()]
        return {"backend": self.backend, "app": app, "windows": windows, "nodes": windows}

    def find(
        self,
        app: str = "",
        window_id: str = "",
        *,
        role: str = "",
        name: str = "",
        text: str = "",
        limit: int = 20,
        **_: Any,
    ) -> dict[str, Any]:
        snap = self.snapshot(app=app, window_id=window_id)
        needle = (name or text).lower()
        nodes = [
            node
            for node in snap.get("nodes") or []
            if (not needle or needle in str(node.get("title") or "").lower())
        ]
        return {"nodes": nodes[: max(1, int(limit or 20))], "backend": self.backend}

    def act(self, action: str, **kwargs: Any) -> dict[str, Any]:
        action = str(action or "").lower()
        try:
            if action in ("type_text", "type") and kwargs.get("text") is not None:
                text = str(kwargs["text"]).replace("'", "''")
                self._powershell(
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    f"[System.Windows.Forms.SendKeys]::SendWait('{text}')"
                )
                return {"ok": True, "action": action}
            if action == "press_key" and kwargs.get("key"):
                key = str(kwargs["key"]).split("+")[-1]
                self._powershell(
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    f"[System.Windows.Forms.SendKeys]::SendWait('{{{key}}}')"
                )
                return {"ok": True, "action": action}
            if action in ("launch", "close") and kwargs.get("app"):
                return self.launch(str(kwargs["app"])) if action == "launch" else self.close(str(kwargs["app"]))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": action, "error": str(exc)}
        return {"ok": False, "action": action, "error": "unsupported on Windows driver"}

    def screenshot(self, path: str = "", **_: Any) -> dict[str, Any]:
        target = path or os.path.join(os.environ.get("TEMP", "."), "palimind-screen.png")
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$bounds=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp=New-Object System.Drawing.Bitmap $bounds.Width,$bounds.Height; "
            "$g=[System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($bounds.Location,[System.Drawing.Point]::Empty,$bounds.Size); "
            f"$bmp.Save('{target}');"
        )
        result = self._run(["powershell", "-NoProfile", "-Command", script])
        if result.returncode != 0:
            return {"ok": False, "error": result.stderr.strip() or "screenshot failed"}
        return {"ok": True, "path": target}

    def launch(self, app: str) -> dict[str, Any]:
        result = self._run(["powershell", "-NoProfile", "-Command", f"Start-Process '{app}'"])
        return {"ok": result.returncode == 0, "app": app, "error": result.stderr.strip()}

    def close(self, app: str) -> dict[str, Any]:
        result = self._run(
            ["powershell", "-NoProfile", "-Command", f"Stop-Process -Name '{app}' -ErrorAction SilentlyContinue"]
        )
        return {"ok": result.returncode == 0, "app": app, "error": result.stderr.strip()}


class UnavailableDriver(CommandDriver):
    backend = "unavailable"

    def _available(self) -> bool:
        return False

    def list_apps(self) -> list[dict[str, Any]]:
        return []

    def snapshot(self, app: str = "", window_id: str = "", **_: Any) -> dict[str, Any]:
        return {"backend": self.backend, "windows": [], "nodes": [], "error": "no driver for this platform"}

    def find(self, app: str = "", window_id: str = "", **_: Any) -> dict[str, Any]:
        return {"backend": self.backend, "nodes": [], "error": "no driver for this platform"}

    def act(self, action: str, **_: Any) -> dict[str, Any]:
        return {"ok": False, "action": action, "error": "no driver for this platform"}

    def screenshot(self, path: str = "", **_: Any) -> dict[str, Any]:
        return {"ok": False, "error": "no driver for this platform"}

    def launch(self, app: str) -> dict[str, Any]:
        return {"ok": False, "app": app, "error": "no driver for this platform"}

    def close(self, app: str) -> dict[str, Any]:
        return {"ok": False, "app": app, "error": "no driver for this platform"}


class FakeDesktopDriver:
    """Deterministic driver for tests and for ``PALIMIND_DESKTOP_DRIVER=fake``."""

    backend = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.apps = [{"name": "Editor", "app": "Editor"}]
        self.nodes = [{"id": "1", "title": "Main", "name": "Main", "role": "window"}]
        self.released = False

    def status(self) -> dict[str, Any]:
        return {"backend": self.backend, "available": True, "platform": "fake"}

    def list_apps(self) -> list[dict[str, Any]]:
        self.calls.append(("list_apps", {}))
        return list(self.apps)

    def snapshot(self, app: str = "", window_id: str = "", **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("snapshot", {"app": app, "window_id": window_id, **kwargs}))
        return {"backend": self.backend, "app": app, "nodes": list(self.nodes)}

    def find(
        self,
        app: str = "",
        window_id: str = "",
        *,
        role: str = "",
        name: str = "",
        text: str = "",
        limit: int = 20,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "find",
                {"app": app, "window_id": window_id, "role": role, "name": name, "text": text},
            )
        )
        needle = (name or text).lower()
        nodes = [node for node in self.nodes if not needle or needle in str(node.get("title", "")).lower()]
        return {"backend": self.backend, "nodes": nodes[:limit]}

    def act(self, action: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("act", {"action": action, **kwargs}))
        return {"ok": True, "action": action}

    def screenshot(self, path: str = "", **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("screenshot", {"path": path, **kwargs}))
        return {"ok": True, "path": path or "/tmp/fake-screen.png"}

    def launch(self, app: str) -> dict[str, Any]:
        self.calls.append(("launch", {"app": app}))
        return {"ok": True, "app": app}

    def close(self, app: str) -> dict[str, Any]:
        self.calls.append(("close", {"app": app}))
        return {"ok": True, "app": app}

    def release_input(self) -> None:
        self.released = True


_driver: DesktopDriver | None = None


def _from_environment() -> DesktopDriver | None:
    choice = os.environ.get("PALIMIND_DESKTOP_DRIVER", "").strip().lower()
    if choice == "fake":
        return FakeDesktopDriver()
    if choice == "macos":
        return MacOSDriver()
    if choice == "windows":
        return WindowsDriver()
    if choice == "linux":
        return NativeDesktopDriver()
    if choice == "unavailable":
        return UnavailableDriver()
    return None


def get_driver() -> DesktopDriver:
    global _driver
    if _driver is None:
        _driver = _from_environment()
        if _driver is None:
            if sys.platform == "darwin":
                _driver = MacOSDriver()
            elif sys.platform.startswith("win"):
                _driver = WindowsDriver()
            elif sys.platform.startswith("linux"):
                _driver = NativeDesktopDriver()
            else:
                _driver = UnavailableDriver()
    return _driver


def set_driver(driver: DesktopDriver | None) -> None:
    """Test seam: install a fake driver."""
    global _driver
    _driver = driver


__all__ = [
    "DesktopDriver",
    "FakeDesktopDriver",
    "MacOSDriver",
    "NativeDesktopDriver",
    "UnavailableDriver",
    "WindowsDriver",
    "get_driver",
    "set_driver",
]
