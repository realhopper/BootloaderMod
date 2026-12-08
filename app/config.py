"""Configuration, portable directory layout, and OS-aware bundled tool auto-discovery."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


def get_app_root() -> Path:
    """Return the directory where the executable (.exe/ELF) or run_app.py lives."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_bundle_root() -> Optional[Path]:
    """Return PyInstaller _MEIPASS directory when running as a frozen binary."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None


def get_default_backups_dir(root: Optional[Path] = None) -> Path:
    return (root or get_app_root()) / "backups"


def get_config_path(root: Optional[Path] = None) -> Path:
    return (root or get_app_root()) / "config.json"


def ensure_app_directories(root: Optional[Path] = None) -> dict[str, Path]:
    """Ensure portable user-facing directories exist next to the executable/script."""
    base = root or get_app_root()
    is_win = platform.system().lower() == "windows"
    dirs = {
        "app_root": base,
        "backups": base / "backups",
        "firmware": base / "firmware",
        "log": base / "log",
    }
    if is_win:
        dirs["qfil"] = base / "tools" / "windows" / "qfil"
    for p in dirs.values():
        p.mkdir(mode=0o755, parents=True, exist_ok=True)
    return dirs


def _first_existing(candidates: list[Optional[Path]]) -> str:
    for c in candidates:
        if c and c.is_file():
            return str(c)
    return ""


def _which(name: str) -> Optional[Path]:
    found = shutil.which(name)
    return Path(found) if found else None


@dataclass
class ToolConfig:
    adb_path: str = ""
    fastboot_path: str = ""
    edl_backend: str = "auto"  # "auto" | "fh_loader" | "qdl" | "bkerler_edl"
    # Windows native Qualcomm Firehose tools (from ZUI QFIL package tool/)
    qsahara_path: str = ""
    fh_loader_path: str = ""
    # Single-binary Qualcomm qdl (https://github.com/qualcomm/qdl)
    qdl_path: str = ""
    # Cross-platform bkerler/edl
    edl_python_path: str = ""
    edl_script_path: str = ""
    # Firehose programmer (prog_firehose_ddr.elf)
    loader_path: str = ""
    # Per-device Lenovo unlock token (sn.img) - required for Unlock
    sn_img_path: str = ""
    # Storage directory for device backup sessions (default: <app_root>/backups)
    backups_dir: str = ""
    # Optional reference stock getprop for vbmeta.digest comparison
    stock_getprop_path: str = ""
    # Safety mode
    dry_run: bool = False

    def resolve_effective_backend(self) -> str:
        if self.edl_backend in ("fh_loader", "qdl", "bkerler_edl"):
            return self.edl_backend
        is_win = platform.system().lower() == "windows"
        if is_win and self.qsahara_path and self.fh_loader_path:
            if Path(self.qsahara_path).is_file() and Path(self.fh_loader_path).is_file():
                return "fh_loader"
        if self.qdl_path and Path(self.qdl_path).is_file():
            return "qdl"
        if self.edl_python_path and self.edl_script_path:
            if Path(self.edl_python_path).is_file() and Path(self.edl_script_path).is_file():
                return "bkerler_edl"
        return "fh_loader" if is_win else "qdl"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["effective_edl_backend"] = self.resolve_effective_backend()
        data["platform"] = platform.system()
        data["app_root"] = str(get_app_root())
        return data


def auto_detect_config(root: Optional[Path] = None) -> ToolConfig:
    base = root or get_app_root()
    bundle = get_bundle_root()
    is_win = platform.system().lower() == "windows"
    os_tag = "windows" if is_win else "linux"
    ext = ".exe" if is_win else ""

    tools_dir = base / "tools"
    os_tools = tools_dir / os_tag
    bundle_os_tools = (bundle / "tools" / os_tag) if bundle else None
    fw_dir = base / "firmware"
    unlock_dir = base / "unlock"
    env_tools = Path(os.environ["TB371FC_TOOLS_DIR"]) if os.environ.get("TB371FC_TOOLS_DIR") else None

    adb = _first_existing(
        [
            os_tools / "platform-tools" / f"adb{ext}",
            tools_dir / "platform-tools" / f"adb{ext}",
            tools_dir / f"adb{ext}",
            base / f"adb{ext}",
            (bundle_os_tools / "platform-tools" / f"adb{ext}") if bundle_os_tools else None,
            (env_tools / "platform-tools" / f"adb{ext}") if env_tools else None,
            Path(r"C:\adb\adb.exe") if is_win else None,
            _which(f"adb{ext}") or _which("adb"),
        ]
    )
    fastboot = _first_existing(
        [
            os_tools / "platform-tools" / f"fastboot{ext}",
            tools_dir / "platform-tools" / f"fastboot{ext}",
            tools_dir / f"fastboot{ext}",
            base / f"fastboot{ext}",
            (bundle_os_tools / "platform-tools" / f"fastboot{ext}") if bundle_os_tools else None,
            (env_tools / "platform-tools" / f"fastboot{ext}") if env_tools else None,
            Path(r"C:\adb\fastboot.exe") if is_win else None,
            _which(f"fastboot{ext}") or _which("fastboot"),
        ]
    )
    qsahara = _first_existing(
        [
            os_tools / "qfil" / "QSaharaServer.exe",
            tools_dir / "qfil" / "QSaharaServer.exe",
            tools_dir / "QSaharaServer.exe",
            base / "QSaharaServer.exe",
            (env_tools / "qfil" / "QSaharaServer.exe") if env_tools else None,
            (env_tools / "QSaharaServer.exe") if env_tools else None,
        ]
    )
    fh_loader = _first_existing(
        [
            os_tools / "qfil" / "fh_loader.exe",
            tools_dir / "qfil" / "fh_loader.exe",
            tools_dir / "fh_loader.exe",
            base / "fh_loader.exe",
            (env_tools / "qfil" / "fh_loader.exe") if env_tools else None,
            (env_tools / "fh_loader.exe") if env_tools else None,
        ]
    )
    qdl_bin = _first_existing(
        [
            os_tools / "qdl" / f"qdl{ext}",
            tools_dir / "qdl" / f"qdl{ext}",
            tools_dir / f"qdl{ext}",
            base / f"qdl{ext}",
            (bundle_os_tools / "qdl" / f"qdl{ext}") if bundle_os_tools else None,
            (env_tools / "qdl" / f"qdl{ext}") if env_tools else None,
            (env_tools / f"qdl{ext}") if env_tools else None,
            _which(f"qdl{ext}") or _which("qdl"),
        ]
    )
    edl_python = _first_existing(
        [
            tools_dir / "edl-venv" / ("Scripts" if is_win else "bin") / f"python{ext}",
            (env_tools / "edl-venv" / ("Scripts" if is_win else "bin") / f"python{ext}")
            if env_tools
            else None,
        ]
    )
    edl_script = _first_existing(
        [
            tools_dir / "edl" / "edl.py",
            base / "edl.py",
            (env_tools / "edl" / "edl.py") if env_tools else None,
        ]
    )
    loader = _first_existing(
        [
            fw_dir / "prog_firehose_ddr.elf",
            base / "prog_firehose_ddr.elf",
            tools_dir / "prog_firehose_ddr.elf",
            (env_tools / "prog_firehose_ddr.elf") if env_tools else None,
        ]
    )
    sn_img = _first_existing(
        [
            base / "sn.img",
            unlock_dir / "sn.img",
            fw_dir / "sn.img",
            tools_dir / "sn.img",
        ]
    )
    stock_getprop = _first_existing(
        [
            fw_dir / "getprop-stock-zui16.0.474.txt",
            base / "getprop-stock-zui16.0.474.txt",
            (env_tools / "getprop-stock-zui16.0.474.txt") if env_tools else None,
        ]
    )

    return ToolConfig(
        adb_path=adb,
        fastboot_path=fastboot,
        edl_backend="auto",
        qsahara_path=qsahara,
        fh_loader_path=fh_loader,
        qdl_path=qdl_bin,
        edl_python_path=edl_python,
        edl_script_path=edl_script,
        loader_path=loader,
        sn_img_path=sn_img,
        backups_dir=str(get_default_backups_dir(base)),
        stock_getprop_path=stock_getprop,
        dry_run=False,
    )


def refresh_missing_paths(cfg: ToolConfig, root: Optional[Path] = None) -> ToolConfig:
    """Re-scan app & bundled directories for any unset or missing file paths."""
    detected = auto_detect_config(root)
    path_fields = (
        "adb_path",
        "fastboot_path",
        "qsahara_path",
        "fh_loader_path",
        "qdl_path",
        "edl_python_path",
        "edl_script_path",
        "loader_path",
        "sn_img_path",
        "stock_getprop_path",
    )
    for field_name in path_fields:
        cur = getattr(cfg, field_name, "")
        if not cur or not Path(cur).is_file():
            det_val = getattr(detected, field_name, "")
            if det_val:
                setattr(cfg, field_name, det_val)
    if not cfg.backups_dir:
        cfg.backups_dir = str(get_default_backups_dir(root))
    return cfg


def check_required_files(cfg: ToolConfig, root: Optional[Path] = None) -> list[dict]:
    """Return readiness status of all required files anchored to the app execution directory."""
    base = root or get_app_root()
    bundle = get_bundle_root()
    is_win = platform.system().lower() == "windows"
    os_tag = "windows" if is_win else "linux"
    ext = ".exe" if is_win else ""
    eff_backend = cfg.resolve_effective_backend()

    def _entry(
        key: str,
        label: str,
        scope: str,
        expected_rel: str,
        current_path: str,
        note: str,
    ) -> dict:
        present = bool(current_path and Path(current_path).is_file())
        size_bytes = Path(current_path).stat().st_size if present else 0
        bundled = bool(
            present
            and (
                (bundle and str(Path(current_path).resolve()).startswith(str(bundle.resolve())))
                or str(Path(current_path).resolve()).startswith(str((base / "tools" / os_tag).resolve()))
            )
        )
        return {
            "key": key,
            "label": label,
            "scope": scope,  # "common" | "unlock"
            "required_for": "Unlock 전용 필수" if scope == "unlock" else "공통 필수",
            "expected_rel": expected_rel,
            "expected_abs": str(base / expected_rel),
            "path": current_path if present else "",
            "present": present,
            "bundled": bundled,
            "size_bytes": size_bytes,
            "note": note,
        }

    items = [
        _entry(
            "adb",
            f"adb{ext}",
            "common",
            f"tools/{os_tag}/platform-tools/adb{ext}",
            cfg.adb_path,
            "Google Android Platform-Tools (Apache 2.0, 앱 내장/동봉 지원)",
        ),
        _entry(
            "fastboot",
            f"fastboot{ext}",
            "common",
            f"tools/{os_tag}/platform-tools/fastboot{ext}",
            cfg.fastboot_path,
            "Google Android Platform-Tools (Apache 2.0, 앱 내장/동봉 지원)",
        ),
        _entry(
            "loader",
            "prog_firehose_ddr.elf",
            "common",
            "firmware/prog_firehose_ddr.elf",
            cfg.loader_path,
            "TB371FC용 SM8250 Firehose 로더 (사용자 배치: firmware/ 또는 실행 폴더)",
        ),
    ]

    if eff_backend == "fh_loader":
        items.append(
            _entry(
                "qsahara",
                "QSaharaServer.exe",
                "common",
                "tools/windows/qfil/QSaharaServer.exe",
                cfg.qsahara_path,
                "Windows EDL용 (순정 ZUI QFIL 패키지의 tool/ 폴더에서 복사)",
            )
        )
        items.append(
            _entry(
                "fh_loader",
                "fh_loader.exe",
                "common",
                "tools/windows/qfil/fh_loader.exe",
                cfg.fh_loader_path,
                "Windows EDL용 (순정 ZUI QFIL 패키지의 tool/ 폴더에서 복사)",
            )
        )
    elif eff_backend == "qdl":
        items.append(
            _entry(
                "qdl",
                f"qdl{ext}",
                "common",
                f"tools/{os_tag}/qdl/qdl{ext}",
                cfg.qdl_path,
                "qualcomm/qdl v2.9.1 (BSD-3-Clause 오픈소스, 앱 내장/동봉 지원)",
            )
        )
    else:
        items.append(
            _entry(
                "edl_script",
                "edl.py (bkerler/edl)",
                "common",
                "tools/edl/edl.py",
                cfg.edl_script_path,
                "bkerler/edl 스크립트 (선택 대안 — 실행 폴더 tools/edl/edl.py 배치 시 사용)",
            )
        )

    items.append(
        _entry(
            "sn_img",
            "sn.img",
            "unlock",
            "sn.img",
            cfg.sn_img_path,
            "본인 기기 시리얼로 레노버에서 발급받은 전용 언락 토큰 (실행 폴더 바로 아래 배치)",
        )
    )
    return items


def load_config(root: Optional[Path] = None) -> ToolConfig:
    cfg = auto_detect_config(root)
    path = get_config_path(root)
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for key in asdict(cfg).keys():
                if key in saved and saved[key] is not None:
                    setattr(cfg, key, saved[key])
        except Exception:
            pass
    refresh_missing_paths(cfg, root)
    return cfg


def save_config(cfg: ToolConfig, root: Optional[Path] = None) -> Path:
    path = get_config_path(root)
    bundle = get_bundle_root()
    bundle_prefix = str(bundle.resolve()) if bundle else ""
    data = {}
    for k in asdict(cfg).keys():
        val = getattr(cfg, k)
        # Never persist ephemeral PyInstaller _MEIPASS paths into config.json
        if bundle_prefix and isinstance(val, str) and val and val.startswith(bundle_prefix):
            data[k] = ""
        else:
            data[k] = val
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
