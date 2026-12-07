"""Single-file overwrite CLI execution logger (<app_root>/last_run.log)."""

from __future__ import annotations

import datetime
import threading
from pathlib import Path
from typing import Optional

from . import __app_name__, __version__
from .config import get_app_root


def get_last_log_path(root: Optional[Path] = None) -> Path:
    return (root or get_app_root()) / "last_run.log"


class SingleFileRunLogger:
    """Thread-safe logger that overwrites a single log file per execution run."""

    def __init__(self, log_path: Optional[Path] = None):
        self.path = log_path or get_last_log_path()
        self._lock = threading.Lock()
        self._fh = None

    def start_run(self, action_name: str, *, dry_run: bool = False) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._close_unlocked()
            self._fh = self.path.open("w", encoding="utf-8", buffering=1)
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._fh.write(
                f"============================================================\n"
                f"{__app_name__} v{__version__} - CLI Execution Log\n"
                f"Action : {action_name}\n"
                f"Started: {now}\n"
                f"DryRun : {dry_run}\n"
                f"AppRoot: {get_app_root()}\n"
                f"============================================================\n"
            )
            self._fh.flush()
        return self.path

    def write(self, msg: str) -> str:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        lines = [f"[{ts}] {line}" for line in str(msg).splitlines()] or [f"[{ts}] "]
        joined = "\n".join(lines)
        with self._lock:
            if self._fh is not None:
                self._fh.write(joined + "\n")
                self._fh.flush()
        return joined

    def finish(self, ok: bool, summary: str = "") -> None:
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status = "SUCCESS" if ok else "FAILED"
        with self._lock:
            if self._fh is not None:
                self._fh.write(
                    f"------------------------------------------------------------\n"
                    f"Finished: {now} | Status: {status}\n"
                )
                if summary:
                    self._fh.write(f"Summary : {summary}\n")
                self._fh.flush()
            self._close_unlocked()

    def _close_unlocked(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None
