"""Localhost Web UI & REST API server for Bootloader Test App (stdlib only)."""

from __future__ import annotations

import dataclasses
import json
import mimetypes
import socket
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import __app_name__, __version__
from .abl import verify_abl_proinfo_mechanism
from .backup import list_backup_sessions
from .config import (
    ToolConfig,
    check_required_files,
    ensure_app_directories,
    get_app_root,
    load_config,
    refresh_missing_paths,
    save_config,
)
from .device import AdbFastbootClient, detect_edl_devices
from .workflows import BootloaderWorkflows, JobManager


def _get_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "app" / "static"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _get_static_dir()


class AppState:
    def __init__(self, cfg: ToolConfig, *, initial_probe: bool = True):
        self.cfg = cfg
        self.jobs = JobManager()
        if initial_probe:
            self.last_device: dict = dataclasses.asdict(AdbFastbootClient(cfg).probe_device())
            self.last_edl_devices: list[dict] = detect_edl_devices()
        else:
            self.last_device = {"mode": "disconnected", "warnings": []}
            self.last_edl_devices = []
        self.shutdown_event = threading.Event()


def _make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal quiet unless needed
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            body = self.rfile.read(length)
            return json.loads(body.decode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "index.html"
            rel_path = rel_path.lstrip("/")
            target = (STATIC_DIR / rel_path).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/state":
                self._send_json(
                    {
                        "app_name": __app_name__,
                        "version": __version__,
                        "app_root": str(get_app_root()),
                        "config": state.cfg.to_dict(),
                        "required_files": check_required_files(state.cfg),
                        "device": state.last_device,
                        "edl_devices": state.last_edl_devices,
                        "sessions": list_backup_sessions(Path(state.cfg.backups_dir)),
                        "job": state.jobs.snapshot(),
                    }
                )
                return
            self._serve_static(parsed.path)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/config":
                for k, v in body.items():
                    if hasattr(state.cfg, k):
                        setattr(state.cfg, k, v)
                save_config(state.cfg)
                self._send_json({"ok": True, "config": state.cfg.to_dict()})
                return

            if parsed.path == "/api/probe":
                refresh_missing_paths(state.cfg)
                snap = AdbFastbootClient(state.cfg).probe_device()
                state.last_device = dataclasses.asdict(snap)
                state.last_edl_devices = detect_edl_devices()
                self._send_json(
                    {
                        "ok": True,
                        "app_root": str(get_app_root()),
                        "config": state.cfg.to_dict(),
                        "required_files": check_required_files(state.cfg),
                        "device": state.last_device,
                        "edl_devices": state.last_edl_devices,
                        "sessions": list_backup_sessions(Path(state.cfg.backups_dir)),
                    }
                )
                return

            if parsed.path == "/api/logs/clear":
                state.jobs.clear_logs()
                self._send_json({"ok": True})
                return

            if parsed.path == "/api/shutdown":
                self._send_json({"ok": True})
                state.shutdown_event.set()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if parsed.path.startswith("/api/action/"):
                action = parsed.path[len("/api/action/") :]
                try:
                    self._dispatch_action(action, body)
                    self._send_json({"ok": True, "job": state.jobs.snapshot()})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            self._send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)

        def _dispatch_action(self, action: str, body: dict) -> None:
            cfg = state.cfg

            if action == "unlock_backup":
                state.jobs.start(
                    "unlock_backup",
                    lambda log: BootloaderWorkflows(cfg, log=log).unlock_backup(
                        port_override=body.get("edl_port", ""),
                        slot_override=body.get("slot", ""),
                        sn_img_path=body.get("sn_img_path", ""),
                    ),
                )
            elif action == "unlock_execute":
                sn_img = body.get("sn_img_path", "").strip()
                state.jobs.start(
                    "unlock_execute",
                    lambda log: BootloaderWorkflows(cfg, log=log).unlock_execute(
                        sn_img_path=sn_img,
                        session_dir=body.get("session_dir", ""),
                    ),
                )
            elif action == "relock_prepare":
                state.jobs.start(
                    "relock_prepare",
                    lambda log: BootloaderWorkflows(cfg, log=log).relock_prepare(
                        session_dir=body.get("session_dir", ""),
                        port_override=body.get("edl_port", ""),
                        slot_override=body.get("slot", ""),
                        allow_digest_mismatch=bool(body.get("allow_digest_mismatch", False)),
                    ),
                )
            elif action == "relock_lock":
                state.jobs.start(
                    "relock_lock",
                    lambda log: BootloaderWorkflows(cfg, log=log).relock_lock(),
                )
            elif action == "relock_restore":
                sdir = body.get("session_dir", "").strip()
                if not sdir:
                    raise ValueError("복원할 백업 세션을 선택해 주세요.")
                state.jobs.start(
                    "relock_restore",
                    lambda log: BootloaderWorkflows(cfg, log=log).relock_restore(
                        session_dir=sdir,
                        port_override=body.get("edl_port", ""),
                    ),
                )
            elif action == "verify":
                state.jobs.start(
                    "verify",
                    lambda log: BootloaderWorkflows(cfg, log=log).verify_device(),
                )
            elif action == "check_abl":
                abl_path = body.get("abl_path", "").strip()
                if not abl_path:
                    raise ValueError("검증할 abl.elf 파일 경로를 입력해 주세요.")

                def _run_abl(log):
                    log(f"=== ABL 호환성 단독 검증: {abl_path} ===")
                    res = verify_abl_proinfo_mechanism(Path(abl_path))
                    log(json.dumps(res, indent=2, ensure_ascii=False))
                    log("[OK] TB371FC proinfo 리락 메커니즘과 호환됩니다!")
                    return res

                state.jobs.start("check_abl", _run_abl)
            elif action == "reboot_edl":
                state.jobs.start(
                    "reboot_edl",
                    lambda log: AdbFastbootClient(cfg, log=log).adb_reboot("edl"),
                )
            elif action == "reboot_bootloader":
                state.jobs.start(
                    "reboot_bootloader",
                    lambda log: AdbFastbootClient(cfg, log=log).adb_reboot("bootloader"),
                )
            elif action == "fastboot_reboot":
                state.jobs.start(
                    "fastboot_reboot",
                    lambda log: AdbFastbootClient(cfg, log=log).fastboot_reboot(),
                )
            else:
                raise ValueError(f"알 수 없는 작업입니다: {action}")

    return Handler


def find_free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def create_server(
    cfg: ToolConfig,
    port: int = 0,
    *,
    initial_probe: bool = True,
) -> tuple[ThreadingHTTPServer, AppState, str]:
    bind_port = port if port > 0 else find_free_port(8765)
    state = AppState(cfg, initial_probe=initial_probe)
    srv = ThreadingHTTPServer(("127.0.0.1", bind_port), _make_handler(state))
    actual_port = srv.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"
    return srv, state, url


def launch_ui(port: int = 0, open_browser: bool = True, dry_run: bool = False) -> int:
    ensure_app_directories()
    cfg = load_config()
    if dry_run:
        cfg.dry_run = True
    srv, _state, url = create_server(cfg, port=port)
    print(f"{__app_name__} v{__version__} running at {url}")
    print(f"Working directory (files & backups): {get_app_root()}")
    print("Press Ctrl+C (or click 종료 in the app) to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
