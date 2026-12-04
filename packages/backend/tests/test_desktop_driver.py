"""Cross-platform Computer Use driver contracts."""

from __future__ import annotations

import subprocess

import pytest

from palimind.agents.tools.desktop import driver as driver_module
from palimind.agents.tools.desktop import tool as desktop_tool
from palimind.agents.tools.desktop.driver import (
    DesktopDriver,
    FakeDesktopDriver,
    MacOSDriver,
    UnavailableDriver,
    WindowsDriver,
)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("PALIMIND_DESKTOP_DRIVER", raising=False)
    driver_module.set_driver(None)
    monkeypatch.setattr("palimind.settings.DESKTOP_ENABLE", True)
    yield
    driver_module.set_driver(None)


def _fake(monkeypatch) -> FakeDesktopDriver:
    fake = FakeDesktopDriver()
    driver_module.set_driver(fake)
    return fake


def test_fake_driver_satisfies_the_protocol() -> None:
    assert isinstance(FakeDesktopDriver(), DesktopDriver)


def test_tool_layer_uses_the_driver_for_status_observe_and_act(monkeypatch) -> None:
    fake = _fake(monkeypatch)
    assert '"backend": "fake"' in desktop_tool.desktop_status()

    apps = desktop_tool.desktop_apps("apps")
    assert "Editor" in apps
    assert fake.calls[0][0] == "list_apps"

    snapshot = desktop_tool.desktop_snapshot(app="Editor")
    assert "Main" in snapshot
    assert fake.calls[-1][0] == "snapshot"

    found = desktop_tool.desktop_find(app="Editor", text="Main")
    assert "Main" in found

    acted = desktop_tool.desktop_act(action="type_text", text="hello")
    assert '"ok": true' in acted
    assert fake.calls[-1][0] == "act"
    assert fake.calls[-1][1]["action"] == "type_text"

    launched = desktop_tool.desktop_launch(app="Editor", action="launch")
    assert '"ok": true' in launched
    assert fake.calls[-1] == ("launch", {"app": "Editor"})
    closed = desktop_tool.desktop_launch(app="Editor", action="close")
    assert '"ok": true' in closed
    assert fake.calls[-1] == ("close", {"app": "Editor"})

    shot = desktop_tool.desktop_screenshot(app="Editor")
    assert "fake-screen" in shot


def test_driver_selection_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_DESKTOP_DRIVER", "fake")
    driver_module.set_driver(None)
    assert isinstance(driver_module.get_driver(), FakeDesktopDriver)

    monkeypatch.setenv("PALIMIND_DESKTOP_DRIVER", "macos")
    driver_module.set_driver(None)
    assert isinstance(driver_module.get_driver(), MacOSDriver)

    monkeypatch.setenv("PALIMIND_DESKTOP_DRIVER", "windows")
    driver_module.set_driver(None)
    assert isinstance(driver_module.get_driver(), WindowsDriver)

    monkeypatch.setenv("PALIMIND_DESKTOP_DRIVER", "unavailable")
    driver_module.set_driver(None)
    assert isinstance(driver_module.get_driver(), UnavailableDriver)


def _completed(args: list[str], stdout: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=args, returncode=0, stdout=stdout, stderr="")


def test_macos_driver_builds_applescript_commands(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(self, args, *, timeout=20.0):
        calls.append(list(args))
        if "System Events" in " ".join(args):
            return _completed(args, "Safari, Finder")
        return _completed(args)

    monkeypatch.setattr(MacOSDriver, "_run", fake_run)
    driver = MacOSDriver()
    apps = driver.list_apps()
    assert [item["name"] for item in apps] == ["Safari", "Finder"]
    assert calls[0][0] == "osascript"

    driver.launch("Safari")
    assert calls[-1][:3] == ["open", "-a", "Safari"]
    result = driver.screenshot("/tmp/screen.png")
    assert result["ok"] is True
    assert calls[-1][:3] == ["screencapture", "-x", "/tmp/screen.png"]


def test_windows_driver_builds_powershell_commands(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(self, args, *, timeout=20.0):
        calls.append(list(args))
        if "Get-Process" in " ".join(args):
            return _completed(args, "chrome\nnotepad\n")
        return _completed(args)

    monkeypatch.setattr(WindowsDriver, "_run", fake_run)
    driver = WindowsDriver()
    apps = driver.list_apps()
    assert [item["name"] for item in apps] == ["chrome", "notepad"]
    assert calls[0][0] == "powershell"

    driver.launch("notepad")
    assert "Start-Process" in " ".join(calls[-1])
    result = driver.screenshot("/tmp/screen.png")
    assert result["ok"] is True
    assert "CopyFromScreen" in " ".join(calls[-1])
