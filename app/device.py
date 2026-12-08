"""ADB, Fastboot, and Qualcomm EDL 9008 device detection & command helpers."""

from __future__ import annotations

import os
import platform
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .config import ToolConfig, get_bundle_root

LogFn = Callable[[str], None]


def _noop_log(_msg: str) -> None:
    pass


def _creationflags() -> int:
    if platform.system().lower() == "windows":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def build_clean_subprocess_env(extra_lib_dir: Optional[Path] = None) -> dict[str, str]:
    """Build a clean environment for child binaries (avoiding PyInstaller LD_LIBRARY_PATH clashes)."""
    env = dict(os.environ)
    if platform.system().lower() == "windows":
        if extra_lib_dir:
            existing = env.get("PATH", "")
            env["PATH"] = f"{extra_lib_dir};{existing}" if existing else str(extra_lib_dir)
    else:
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        elif "_MEIPASS" in str(env.get("LD_LIBRARY_PATH", "")) or getattr(__import__("sys"), "frozen", False):
            env.pop("LD_LIBRARY_PATH", None)
        if extra_lib_dir:
            existing = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = f"{extra_lib_dir}:{existing}" if existing else str(extra_lib_dir)
    return env


def run_process(
    cmd: list[str],
    *,
    cwd: Optional[Path] = None,
    timeout: int = 120,
    check: bool = True,
    extra_lib_dir: Optional[Path] = None,
    log: LogFn = _noop_log,
) -> subprocess.CompletedProcess:
    log(f"$ {' '.join(str(c) for c in cmd)}")
    res = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        env=build_clean_subprocess_env(extra_lib_dir=extra_lib_dir),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        creationflags=_creationflags(),
    )
    if res.stdout.strip():
        for line in res.stdout.strip().splitlines()[:40]:
            log(f"  {line}")
    if res.stderr.strip():
        for line in res.stderr.strip().splitlines()[:40]:
            log(f"  [stderr] {line}")
    if check and res.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {res.returncode}): {' '.join(str(c) for c in cmd)}\n"
            f"{(res.stdout + res.stderr).strip()}"
        )
    return res


def detect_edl_windows_ports() -> list[dict]:
    """Detect Qualcomm HS-USB QDLoader 9008 COM ports on Windows without external deps."""
    if platform.system().lower() != "windows":
        return []
    ps_cmd = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_PnPEntity | "
        "Where-Object { $_.Name -match '9008' -or $_.DeviceID -match 'VID_05C6&PID_9008' } | "
        "ForEach-Object { $_.Name + '|' + $_.DeviceID }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            creationflags=_creationflags(),
        )
    except Exception:
        return []
    ports = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, dev_id = line.partition("|")
        m = re.search(r"\((COM\d+)\)", name, re.IGNORECASE)
        ports.append(
            {
                "port": m.group(1).upper() if m else "",
                "name": name,
                "device_id": dev_id,
            }
        )
    return ports


def detect_edl_linux() -> list[dict]:
    if platform.system().lower() == "windows":
        return []
    try:
        res = subprocess.run(["lsusb"], text=True, capture_output=True, timeout=5)
    except Exception:
        return []
    found = []
    for line in res.stdout.splitlines():
        if "05c6:9008" in line.lower():
            found.append({"port": "usb:05c6:9008", "name": line.strip(), "device_id": "05c6:9008"})
    return found


def detect_edl_devices() -> list[dict]:
    if platform.system().lower() == "windows":
        return detect_edl_windows_ports()
    return detect_edl_linux()


def detect_unrecognized_usb_linux() -> list[str]:
    """Detect connected Lenovo/Qualcomm/Android USB devices not yet visible as ADB/Fastboot/EDL."""
    if platform.system().lower() == "windows":
        return []
    try:
        res = subprocess.run(["lsusb"], text=True, capture_output=True, timeout=5)
    except Exception:
        return []
    found: list[str] = []
    # 17ef = Lenovo, 05c6 = Qualcomm (non-9008), 18d1 = Google Android
    for line in res.stdout.splitlines():
        low = line.lower()
        if "05c6:9008" in low:
            continue
        if any(vid in low for vid in ("id 17ef:", "id 05c6:", "id 18d1:")):
            # Ignore generic Lenovo input/dock peripherals if clearly labeled mouse/keyboard/hub
            if any(skip in low for skip in ("hub", "keyboard", "mouse", "ethernet", "camera", "webcam")):
                continue
            found.append(line.strip())
    return found


def stop_bundled_adb_server(cfg: Optional[ToolConfig] = None) -> None:
    """Stop bundled adb daemon before PyInstaller exits so _MEI temp dir cleans up cleanly on Windows."""
    bundle = get_bundle_root()
    if not bundle:
        return
    is_win = platform.system().lower() == "windows"
    os_tag = "windows" if is_win else "linux"
    ext = ".exe" if is_win else ""

    candidates: list[Path] = []
    if cfg and cfg.adb_path:
        p = Path(cfg.adb_path)
        try:
            if p.is_file() and str(p.resolve()).startswith(str(bundle.resolve())):
                candidates.append(p)
        except Exception:
            pass
    bundled_adb = bundle / "tools" / os_tag / "platform-tools" / f"adb{ext}"
    if bundled_adb.is_file() and bundled_adb not in candidates:
        candidates.append(bundled_adb)

    for adb_bin in candidates:
        try:
            subprocess.run(
                [str(adb_bin), "kill-server"],
                env=build_clean_subprocess_env(),
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=3,
                creationflags=_creationflags(),
            )
        except Exception:
            pass
    if candidates and is_win:
        # Give Windows a brief moment to release file handles on adb.exe / AdbWinApi.dll inside _MEI*
        time.sleep(0.25)


@dataclass
class DeviceSnapshot:
    mode: str = "disconnected"  # "adb" | "adb_unready" | "fastboot" | "edl" | "usb_unready" | "disconnected"
    adb_state: str = ""
    usb_name: str = ""
    serial: str = ""
    model: str = ""
    product: str = ""
    slot_suffix: str = ""
    flash_locked: str = ""
    device_state: str = ""
    verified_boot_state: str = ""
    verity_mode: str = ""
    vbmeta_digest: str = ""
    build_fingerprint: str = ""
    secure_boot: str = ""
    efuse: str = ""
    fastboot_unlocked: str = ""
    fastboot_secure: str = ""
    edl_port: str = ""
    edl_name: str = ""
    is_tb371fc: bool = False
    warnings: list[str] = field(default_factory=list)


class AdbFastbootClient:
    def __init__(self, cfg: ToolConfig, log: LogFn = _noop_log):
        self.cfg = cfg
        self.log = log

    def _require_adb(self) -> str:
        if not self.cfg.adb_path or not Path(self.cfg.adb_path).is_file():
            raise FileNotFoundError(
                "adb 실행 파일을 찾을 수 없습니다. 설정에서 platform-tools 경로를 지정해 주세요."
            )
        return self.cfg.adb_path

    def _require_fastboot(self) -> str:
        if not self.cfg.fastboot_path or not Path(self.cfg.fastboot_path).is_file():
            raise FileNotFoundError(
                "fastboot 실행 파일을 찾을 수 없습니다. 설정에서 platform-tools 경로를 지정해 주세요."
            )
        return self.cfg.fastboot_path

    def list_adb_devices(self) -> list[dict]:
        if not self.cfg.adb_path or not Path(self.cfg.adb_path).is_file():
            return []
        res = subprocess.run(
            [self.cfg.adb_path, "devices", "-l"],
            env=build_clean_subprocess_env(),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            creationflags=_creationflags(),
        )
        out = []
        for line in res.stdout.splitlines()[1:]:
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                state = parts[1]
                # Handle "no permissions (...)" two-word state
                if state == "no" and len(parts) >= 3 and parts[2].startswith("permissions"):
                    state = "no_permissions"
                info = {"serial": parts[0], "state": state, "raw": line}
                for tok in parts[2:]:
                    if ":" in tok:
                        k, v = tok.split(":", 1)
                        info[k] = v
                out.append(info)
        # Prioritize ready "device" entries first
        out.sort(key=lambda d: 0 if d["state"] == "device" else 1)
        return out

    def list_fastboot_devices(self) -> list[str]:
        if not self.cfg.fastboot_path or not Path(self.cfg.fastboot_path).is_file():
            return []
        res = subprocess.run(
            [self.cfg.fastboot_path, "devices"],
            env=build_clean_subprocess_env(),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            creationflags=_creationflags(),
        )
        out = []
        for line in res.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and "fastboot" in parts[1].lower():
                out.append(parts[0])
        return out

    def get_adb_props(self) -> dict[str, str]:
        adb = self._require_adb()
        res = subprocess.run(
            [adb, "shell", "getprop"],
            env=build_clean_subprocess_env(),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=15,
            check=True,
            creationflags=_creationflags(),
        )
        props: dict[str, str] = {}
        for line in res.stdout.splitlines():
            m = re.match(r"^\[([^\]]+)\]:\s*\[([^\]]*)\]$", line.strip())
            if m:
                props[m.group(1)] = m.group(2)
        return props

    def get_fastboot_var(self, name: str) -> str:
        fb = self._require_fastboot()
        res = subprocess.run(
            [fb, "getvar", name],
            env=build_clean_subprocess_env(),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            creationflags=_creationflags(),
        )
        combined = res.stdout + "\n" + res.stderr
        m = re.search(rf"^{re.escape(name)}:\s*(.+)$", combined, re.MULTILINE)
        return m.group(1).strip() if m else ""

    def get_fastboot_device_info(self) -> str:
        fb = self._require_fastboot()
        res = run_process([fb, "oem", "device-info"], check=False, log=self.log)
        return (res.stdout + "\n" + res.stderr).strip()

    def probe_device(self) -> DeviceSnapshot:
        snap = DeviceSnapshot()

        adb_devs = self.list_adb_devices()
        if adb_devs:
            first = adb_devs[0]
            snap.serial = first["serial"]
            snap.adb_state = first.get("state", "device")
            if snap.adb_state != "device":
                snap.mode = "adb_unready"
                return snap

            snap.mode = "adb"
            try:
                props = self.get_adb_props()
                snap.model = props.get("ro.product.vendor.model") or props.get("ro.product.model", "")
                snap.product = props.get("ro.product.vendor.name") or props.get("ro.product.name", "")
                snap.slot_suffix = props.get("ro.boot.slot_suffix", "")
                snap.flash_locked = props.get("ro.boot.flash.locked", "")
                snap.device_state = props.get("ro.boot.vbmeta.device_state", "")
                snap.verified_boot_state = props.get("ro.boot.verifiedbootstate", "")
                snap.verity_mode = props.get("ro.boot.veritymode", "")
                snap.vbmeta_digest = props.get("ro.boot.vbmeta.digest", "")
                snap.build_fingerprint = (
                    props.get("ro.bootimage.build.fingerprint")
                    or props.get("ro.vendor.build.fingerprint")
                    or props.get("ro.build.fingerprint", "")
                )
                snap.secure_boot = props.get("ro.boot.secureboot", "")
                snap.efuse = props.get("ro.boot.efuse", "")
                snap.is_tb371fc = "TB371FC" in (
                    snap.model + " " + snap.product + " " + snap.build_fingerprint
                ).upper()
                if not snap.is_tb371fc:
                    snap.warnings.append(
                        f"연결된 기기({snap.model}/{snap.product})가 TB371FC로 확인되지 않습니다!"
                    )
            except Exception as exc:
                snap.warnings.append(f"ADB 속성 조회 실패: {exc}")
            return snap

        fb_devs = self.list_fastboot_devices()
        if fb_devs:
            snap.mode = "fastboot"
            snap.serial = fb_devs[0]
            try:
                snap.product = self.get_fastboot_var("product")
                snap.slot_suffix = "_" + self.get_fastboot_var("current-slot").lstrip("_")
                snap.fastboot_unlocked = self.get_fastboot_var("unlocked")
                snap.fastboot_secure = self.get_fastboot_var("secure")
                snap.is_tb371fc = True  # SM8250 fastboot product is 'kona' on TB371FC
            except Exception as exc:
                snap.warnings.append(f"Fastboot 변수 조회 실패: {exc}")
            return snap

        edl_devs = detect_edl_devices()
        if edl_devs:
            snap.mode = "edl"
            snap.edl_port = edl_devs[0].get("port", "")
            snap.edl_name = edl_devs[0].get("name", "")
            snap.is_tb371fc = True
            return snap

        unrec_usb = detect_unrecognized_usb_linux()
        if unrec_usb:
            snap.mode = "usb_unready"
            snap.usb_name = unrec_usb[0]
            return snap

        return snap

    def adb_reboot(self, target: str = "") -> None:
        adb = self._require_adb()
        cmd = [adb, "reboot"] + ([target] if target else [])
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        run_process(cmd, log=self.log)

    @staticmethod
    def _is_fastboot_usb_disconnect_on_action(output: str) -> bool:
        low = output.lower()
        # Never treat an explicit bootloader rejection ("remote: ...") as success
        if "remote:" in low:
            return False
        # Language-independent Windows AdbWinApi USB disconnect Win32 error codes:
        # 433=ERROR_NO_SUCH_DEVICE, 1167=ERROR_DEVICE_NOT_CONNECTED,
        # 995=ERROR_OPERATION_ABORTED, 31=ERROR_GEN_FAILURE, 22=ERROR_BAD_COMMAND
        if re.search(r"adb(?:write|read)endpointsync failed:.*\((?:433|1167|995|31|22)\)", low):
            return True
        disconnect_markers = (
            "cannot send after transport endpoint shutdown",
            "reap_urb",
            "status read failed",
            "no such device",
            "does not exist was specified",
            "i/o operation has been aborted",
        )
        return any(m in low for m in disconnect_markers)

    def fastboot_unlock_with_sn(self, sn_img: Path) -> None:
        fb = self._require_fastboot()
        if not sn_img.is_file():
            raise FileNotFoundError(f"언락 토큰 파일(sn.img)이 없습니다: {sn_img}")
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {fb} flash unlock {sn_img}")
            self.log(f"[DRY-RUN] {fb} oem unlock-go")
            return
        run_process([fb, "flash", "unlock", str(sn_img)], log=self.log)
        res = run_process([fb, "oem", "unlock-go"], check=False, log=self.log)
        combined = (res.stdout + "\n" + res.stderr).strip()
        if res.returncode != 0:
            if self._is_fastboot_usb_disconnect_on_action(combined):
                self.log(
                    "[INFO] 부트로더가 `oem unlock-go` 명령을 수락하면서 즉시 USB 연결을 끊고 "
                    "언락·초기화(또는 확인 화면 전환)를 시작했습니다. 정상 동작입니다."
                )
                return
            raise RuntimeError(f"Command failed (exit {res.returncode}): {fb} oem unlock-go\n{combined}")

    def fastboot_flashing_lock(self) -> str:
        fb = self._require_fastboot()
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {fb} flashing lock")
            return "[DRY-RUN] OKAY"
        res = run_process([fb, "flashing", "lock"], check=False, log=self.log)
        combined = (res.stdout + "\n" + res.stderr).strip()
        if res.returncode != 0:
            if self._is_fastboot_usb_disconnect_on_action(combined):
                self.log(
                    "[INFO] 부트로더가 `flashing lock` 명령을 수락하면서 즉시 USB 연결을 끊고 "
                    "잠금 확인 화면 또는 재부팅으로 전환했습니다. 태블릿 화면을 확인해 주세요."
                )
                return combined
            raise RuntimeError(f"Command failed (exit {res.returncode}): {fb} flashing lock\n{combined}")
        return combined

    def fastboot_reboot(self) -> None:
        fb = self._require_fastboot()
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {fb} reboot")
            return
        run_process([fb, "reboot"], log=self.log)
