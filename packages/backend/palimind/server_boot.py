"""Process bootstrap helpers: stdio detachment and parent-death watchdog."""

from __future__ import annotations

import os as _os
import sys as _sys
import threading
import time


def detach_stdio() -> None:
    """
    Redirect OS-level file descriptors 1 (stdout) and 2 (stderr) to /dev/null.

    When Tauri spawns this server without explicitly redirecting its child
    stdio, the server inherits Tauri's PTY.  If that PTY later disconnects
    (window hide, resize, close) any write to fd 1 or fd 2 raises
    [Errno 5] EIO / [Errno 9] EBADF, which propagates as an unhandled
    OSError through the SSE generators and appears in the UI as
    "Stream error: [Errno 5] Input/output error".

    Using os.dup2() operates at the C level, so it protects every codepath:
    Python print(), sys.stdout.write(), C-extensions, uvicorn's logger, etc.
    The redirect is intentionally permanent for the life of the server process.
    """
    try:
        devnull_fd = _os.open(_os.devnull, _os.O_WRONLY)
        try:
            _os.dup2(devnull_fd, 1)  # stdout → /dev/null
            _os.dup2(devnull_fd, 2)  # stderr → /dev/null
        finally:
            _os.close(devnull_fd)
        # Also redirect the Python-level objects so sys.stdout.write() is safe
        _sys.stdout = open(_os.devnull, "w", encoding="utf-8")
        _sys.stderr = open(_os.devnull, "w", encoding="utf-8")
    except Exception:
        pass  # never crash the server over a logging redirect


def install_parent_watchdog() -> None:
    """Terminate this server as soon as the launcher that spawned it dies.

    Closing the terminal (SIGHUP), closing the Tauri window, or a launcher
    crash used to leave the backend orphaned: it survived with its CPU-bound
    index workers, several GB of RSS, open sockets and nothing left to serve.
    Bind the server's lifetime to its parent instead of trusting every launcher
    to run its own cleanup.

    Linux gets a kernel ``PDEATHSIG`` for an immediate signal; every platform
    also gets a small polling thread as a backstop (and for Windows/macOS).

    Opt out with ``PALIMIND_NO_PARENT_WATCHDOG=1`` — used by
    ``pm ui --keep-backend`` and safe for systemd-style supervisors where the
    parent is already PID 1.
    """
    if _os.environ.get("PALIMIND_NO_PARENT_WATCHDOG", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return
    try:
        parent_pid = _os.getppid()
    except OSError:
        return
    # Already detached/reparented to init or a service manager: nothing to watch.
    if parent_pid <= 1:
        return

    if _sys.platform.startswith("linux"):
        try:
            import ctypes
            import signal as _signal

            libc = ctypes.CDLL("libc.so.6", use_errno=True)
            PR_SET_PDEATHSIG = 1
            if libc.prctl(PR_SET_PDEATHSIG, int(_signal.SIGTERM), 0, 0, 0) == 0:
                # The parent can die between getppid() and prctl(); in that
                # case PDEATHSIG was armed too late, so signal ourselves.
                if _os.getppid() != parent_pid:
                    _os.kill(_os.getpid(), _signal.SIGTERM)
                    return
        except Exception:
            pass  # fall through to the polling thread

    def _watch(parent: int) -> None:
        import signal as _signal

        try:
            import psutil as _psutil
        except ImportError:
            _psutil = None  # type: ignore[assignment]

        def _parent_gone() -> bool:
            try:
                # Unix reparents us to init/a subreaper, so this changes.
                if _os.getppid() != parent:
                    return True
            except OSError:
                return True
            # Windows keeps the original parent PID after it exits, so confirm
            # the process is still alive. (os.kill(pid, 0) would terminate it.)
            if _psutil is not None:
                try:
                    return not _psutil.pid_exists(parent)
                except Exception:
                    return False
            return False

        while True:
            time.sleep(2.0)
            if not _parent_gone():
                continue
            # Launcher is gone. Ask uvicorn to shut down cleanly, then force
            # the process down if a native worker thread refuses to unwind.
            try:
                _os.kill(_os.getpid(), _signal.SIGTERM)
            except OSError:
                _os._exit(1)
            time.sleep(5.0)
            _os._exit(1)

    threading.Thread(
        target=_watch, args=(parent_pid,), name="palimind-parent-watchdog", daemon=True
    ).start()
