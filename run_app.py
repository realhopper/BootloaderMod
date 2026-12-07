#!/usr/bin/env python3
"""Entry point for BootloaderMod (native desktop GUI + CLI)."""

from __future__ import annotations

import atexit
import os
import platform
import sys
from pathlib import Path


def _maybe_reexec_venv() -> None:
    """When run via system python3 without PySide6, auto-use local .venv if present."""
    if getattr(sys, "frozen", False):
        return
    if os.environ.get("BOOTLOADER_APP_NO_REEXEC"):
        return
    try:
        import PySide6  # noqa: F401
        return
    except ImportError:
        pass

    root = Path(__file__).resolve().parent
    is_win = platform.system().lower() == "windows"
    candidates = [
        root / ".venv" / ("Scripts" if is_win else "bin") / ("python.exe" if is_win else "python"),
        root / ".build-venv" / ("Scripts" if is_win else "bin") / ("python.exe" if is_win else "python"),
    ]
    cur = Path(sys.executable).resolve()
    for py in candidates:
        if py.is_file() and py.resolve() != cur:
            env = dict(os.environ)
            env["BOOTLOADER_APP_NO_REEXEC"] = "1"
            os.execve(str(py), [str(py), str(Path(__file__).resolve()), *sys.argv[1:]], env)


def _ensure_std_streams() -> None:
    """Prevent AttributeError when Windows PyInstaller (console=False) sets stdout/stderr to None."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


if __name__ == "__main__":
    _ensure_std_streams()
    _maybe_reexec_venv()
    from app.cli import main
    from app.device import stop_bundled_adb_server

    atexit.register(stop_bundled_adb_server)
    raise SystemExit(main())
