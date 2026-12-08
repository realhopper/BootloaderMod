"""CLI execution logger (<app_root>/last_run.log) with tab/feature metadata and exit archiving to log/."""

from __future__ import annotations

import datetime
import threading
from pathlib import Path
from typing import Optional

from . import __app_name__, __version__
from .config import get_app_root


def get_last_log_path(root: Optional[Path] = None) -> Path:
    return (root or get_app_root()) / "last_run.log"


def get_log_archive_dir(root: Optional[Path] = None) -> Path:
    return (root or get_app_root()) / "log"


class SingleFileRunLogger:
    """Thread-safe CLI logger supporting continuous session logging and exit archiving.

    - During a GUI session (`append=True`), every action appends to `<app_root>/last_run.log`
      with explicit Tab name and Feature/Action metadata.
    - When the app closes (`archive_and_clear()`), `last_run.log` is archived into
      `<app_root>/log/BootloaderMod_YYYYMMDD-HHMMSS.log` and `last_run.log` is cleared.
    - For standalone CLI runs (`append=False`), overwrites `last_run.log` per invocation.
    """

    def __init__(self, log_path: Optional[Path] = None, archive_dir: Optional[Path] = None):
        self.path = log_path or get_last_log_path()
        self.archive_dir = archive_dir or (self.path.parent / "log")
        self._lock = threading.Lock()
        self._fh = None

    def start_run(
        self,
        action_name: str,
        *,
        dry_run: bool = False,
        tab_name: str = "",
        feature_name: str = "",
        append: bool = False,
    ) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._close_unlocked()
            mode = "a" if append else "w"
            self._fh = self.path.open(mode, encoding="utf-8", buffering=1)
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            prefix = "\n" if (append and self.path.is_file() and self.path.stat().st_size > 0) else ""
            header_lines = [
                f"{prefix}============================================================",
                f"{__app_name__} v{__version__} - CLI Execution Log",
            ]
            if tab_name:
                header_lines.append(f"Tab    : {tab_name}")
            if feature_name:
                header_lines.append(f"Feature: {feature_name}")
            header_lines.extend(
                [
                    f"Action : {action_name}",
                    f"Started: {now}",
                    f"DryRun : {dry_run}",
                    f"AppRoot: {get_app_root()}",
                    "============================================================",
                ]
            )
            self._fh.write("\n".join(header_lines) + "\n")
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

    def archive_and_clear(self, archive_dir: Optional[Path] = None) -> Optional[Path]:
        """Archive non-empty last_run.log into log/ and clear last_run.log on app exit."""
        target_dir = archive_dir or self.archive_dir
        with self._lock:
            self._close_unlocked()
            if not self.path.is_file():
                return None
            content = self.path.read_text(encoding="utf-8", errors="replace")
            if not content.strip():
                return None
            target_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            out = target_dir / f"BootloaderMod_{ts}.log"
            suffix = 1
            while out.exists():
                out = target_dir / f"BootloaderMod_{ts}_{suffix}.log"
                suffix += 1
            out.write_text(content, encoding="utf-8")
            self.path.write_text("", encoding="utf-8")
            return out

    def _close_unlocked(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None
