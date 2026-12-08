"""EDL 9008 backends: Windows QSaharaServer+fh_loader, single-binary qualcomm/qdl, and bkerler/edl."""

from __future__ import annotations

import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable, Optional

from .config import ToolConfig
from .device import detect_edl_devices, run_process
from .gpt import SECTOR_SIZE

LogFn = Callable[[str], None]


class EdlTimeoutError(RuntimeError):
    """Raised when EDL 9008 (Sahara/Firehose) stalls or times out and needs a tablet reboot."""


def is_edl_timeout_message(msg: str) -> bool:
    low = str(msg).lower()
    markers = (
        "timed out",
        "timeout",
        "libusb_error_timeout",
        "failed to detect firehose",
        "empty firehose response",
        "sahara",
        "did not respond",
        "타임아웃",
    )
    return any(m in low for m in markers)


def _run_edl_process(cmd: list[str], *, timeout: int, **kwargs) -> subprocess.CompletedProcess:
    try:
        return run_process(cmd, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise EdlTimeoutError(
            f"EDL 9008 통신 타임아웃({timeout}초 초과)이 발생했습니다. "
            "EDL 모드가 오래 유지되면 통신이 멈출 수 있으므로 태블릿을 정상 부팅시킨 뒤 해당 단계부터 다시 진행해 주세요."
        ) from exc
    except RuntimeError as exc:
        if is_edl_timeout_message(str(exc)):
            raise EdlTimeoutError(
                f"EDL 9008(Sahara/Firehose) 통신 오류가 발생했습니다.\n{exc}"
            ) from exc
        raise


def _noop(_msg: str) -> None:
    pass


class EdlBackend(ABC):
    def __init__(self, cfg: ToolConfig, log: LogFn = _noop):
        self.cfg = cfg
        self.log = log

    def _require_loader(self) -> Path:
        p = Path(self.cfg.loader_path) if self.cfg.loader_path else None
        if not p or not p.is_file():
            raise FileNotFoundError(
                "Firehose 로더(prog_firehose_ddr.elf) 경로가 설정되지 않았습니다."
            )
        return p

    @abstractmethod
    def ensure_ready(self, port_override: str = "") -> str:
        """Ensure device is in EDL 9008 and Firehose programmer is ready."""

    @abstractmethod
    def read_sectors(self, lun: int, start_sector: int, num_sectors: int, out_path: Path) -> None:
        """Read raw UFS sectors from a LUN into out_path."""

    @abstractmethod
    def write_sectors(self, lun: int, start_sector: int, image_path: Path) -> None:
        """Write raw UFS sectors from image_path to a LUN at start_sector."""

    @abstractmethod
    def flash_qfil(
        self,
        xml_dir: Path,
        rawprogram_xmls: list[Path],
        patch_xmls: list[Path],
    ) -> None:
        """Flash a stock QFIL firmware package (rawprogram*.xml + patch*.xml) over EDL."""

    def reset_device(self) -> None:
        """Reboot the tablet out of EDL 9008 back into normal Android boot."""
        raise NotImplementedError("이 EDL 백엔드는 reset_device를 지원하지 않습니다.")


class BkerlerEdlBackend(EdlBackend):
    """Cross-platform bkerler/edl backend (verified on Linux; works on Windows with WinUSB)."""

    def __init__(self, cfg: ToolConfig, log: LogFn = _noop):
        super().__init__(cfg, log)
        self._first_call_done = False

    def _base_cmd(self) -> tuple[list[str], list[str]]:
        py = Path(self.cfg.edl_python_path)
        edl = Path(self.cfg.edl_script_path)
        loader = self._require_loader()
        if not py.is_file():
            raise FileNotFoundError(f"edl Python을 찾을 수 없습니다: {py}")
        if not edl.is_file():
            raise FileNotFoundError(f"edl.py를 찾을 수 없습니다: {edl}")
        return [str(py), str(edl)], ["--memory=ufs", f"--loader={loader}"]

    def ensure_ready(self, port_override: str = "") -> str:
        if self.cfg.dry_run:
            self.log("[DRY-RUN] EDL(bkerler) 장치 감지 생략")
            return "dry-run"
        devs = detect_edl_devices()
        if not devs:
            raise RuntimeError(
                "Qualcomm EDL 9008 장치(05c6:9008)가 감지되지 않았습니다. "
                "전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB를 연결해 주세요."
            )
        return devs[0].get("port", "usb:05c6:9008")

    def _paced_sleep(self) -> None:
        if self._first_call_done and not self.cfg.dry_run:
            time.sleep(1.0)
        self._first_call_done = True

    def read_sectors(self, lun: int, start_sector: int, num_sectors: int, out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        base, common = self._base_cmd()
        cmd = (
            base
            + ["rs", str(start_sector), str(num_sectors), str(out_path), f"--lun={lun}"]
            + common
        )
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        self._paced_sleep()
        _run_edl_process(cmd, timeout=(60 if num_sectors <= 2048 else 180), log=self.log)

    def write_sectors(self, lun: int, start_sector: int, image_path: Path) -> None:
        if not image_path.is_file():
            raise FileNotFoundError(f"기록할 이미지가 없습니다: {image_path}")
        base, common = self._base_cmd()
        cmd = base + ["ws", str(start_sector), str(image_path), f"--lun={lun}"] + common
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        self._paced_sleep()
        _run_edl_process(cmd, timeout=90, log=self.log)

    def flash_qfil(
        self,
        xml_dir: Path,
        rawprogram_xmls: list[Path],
        patch_xmls: list[Path],
    ) -> None:
        base, common = self._base_cmd()
        raw_arg = ",".join(str(p) for p in rawprogram_xmls)
        patch_arg = ",".join(str(p) for p in patch_xmls) if patch_xmls else "none"
        cmd = base + ["qfil", raw_arg, patch_arg, str(xml_dir)] + common
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        self._paced_sleep()
        _run_edl_process(cmd, cwd=xml_dir, timeout=1800, log=self.log)

    def reset_device(self) -> None:
        base, common = self._base_cmd()
        cmd = base + ["reset"] + common
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        _run_edl_process(cmd, timeout=30, log=self.log)


class WindowsFhLoaderBackend(EdlBackend):
    """Windows native Qualcomm EDL backend using QSaharaServer.exe + fh_loader.exe.

    Works with the standard Qualcomm HS-USB QDLoader 9008 Windows driver (no Zadig required).
    """

    def __init__(self, cfg: ToolConfig, log: LogFn = _noop):
        super().__init__(cfg, log)
        self._port: str = ""
        self._loader_uploaded: bool = False

    def _require_tools(self) -> tuple[Path, Path, Path]:
        qs = Path(self.cfg.qsahara_path) if self.cfg.qsahara_path else None
        fh = Path(self.cfg.fh_loader_path) if self.cfg.fh_loader_path else None
        loader = self._require_loader()
        if not qs or not qs.is_file():
            raise FileNotFoundError(
                "QSaharaServer.exe를 찾을 수 없습니다. 설정에서 QFIL tool 폴더를 지정해 주세요."
            )
        if not fh or not fh.is_file():
            raise FileNotFoundError(
                "fh_loader.exe를 찾을 수 없습니다. 설정에서 QFIL tool 폴더를 지정해 주세요."
            )
        return qs, fh, loader

    def ensure_ready(self, port_override: str = "") -> str:
        qs, fh, loader = self._require_tools()
        if self.cfg.dry_run:
            self._port = port_override or "COM9"
            self.log(f"[DRY-RUN] QSaharaServer.exe -p \\\\.\\{self._port} -s 13:{loader}")
            self._loader_uploaded = True
            return self._port

        port = port_override.upper().strip()
        if not port:
            devs = detect_edl_devices()
            com_devs = [d for d in devs if d.get("port", "").upper().startswith("COM")]
            if not com_devs:
                raise RuntimeError(
                    "Qualcomm HS-USB QDLoader 9008 (COM 포트)를 찾지 못했습니다.\n"
                    "1) Qualcomm 9008 드라이버가 설치되어 있는지 확인하고,\n"
                    "2) 태블릿 전원을 끈 뒤 볼륨 상(+) 버튼을 누른 채 USB를 연결해 주세요."
                )
            port = com_devs[0]["port"].upper()

        if self._port != port:
            self._port = port
            self._loader_uploaded = False

        if not self._loader_uploaded:
            # First test if firehose is already running via --nop; if not, upload via QSaharaServer
            probe = run_process(
                [str(fh), f"--port=\\\\.\\{self._port}", "--nop", "--noprompt", "--memoryname=ufs"],
                check=False,
                timeout=15,
                log=self.log,
            )
            if probe.returncode != 0:
                self.log(f"[EDL] Sahara 모드로 Firehose 로더 업로드 중 ({self._port})...")
                run_process(
                    [str(qs), "-p", f"\\\\.\\{self._port}", "-s", f"13:{loader}"],
                    timeout=30,
                    log=self.log,
                )
                time.sleep(1.5)
            self._loader_uploaded = True
        return self._port

    def read_sectors(self, lun: int, start_sector: int, num_sectors: int, out_path: Path) -> None:
        _, fh, _ = self._require_tools()
        port = self.ensure_ready(self._port)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        xml_body = (
            '<?xml version="1.0" ?>\n'
            "<data>\n"
            f'  <read SECTOR_SIZE_IN_BYTES="{SECTOR_SIZE}" '
            f'filename="{out_path.name}" '
            f'label="read_lun{lun}_s{start_sector}" '
            f'num_partition_sectors="{num_sectors}" '
            f'physical_partition_number="{lun}" '
            f'start_sector="{start_sector}" />\n'
            "</data>\n"
        )
        if self.cfg.dry_run:
            self.log(
                f"[DRY-RUN] fh_loader read LUN={lun} start={start_sector} count={num_sectors} -> {out_path}"
            )
            return

        with tempfile.TemporaryDirectory() as td:
            xml_path = Path(td) / "read_op.xml"
            xml_path.write_text(xml_body, encoding="utf-8")
            _run_edl_process(
                [
                    str(fh),
                    f"--port=\\\\.\\{port}",
                    f"--search_path={td}",
                    f"--sendxml={xml_path.name}",
                    "--memoryname=ufs",
                    "--noprompt",
                    "--showpercentagecomplete",
                    "--zlpawarehost=1",
                ],
                cwd=out_path.parent,
                timeout=(60 if num_sectors <= 2048 else 180),
                log=self.log,
            )
        if not out_path.is_file():
            raise RuntimeError(f"fh_loader 읽기 완료 후 출력 파일이 생성되지 않았습니다: {out_path}")

    def write_sectors(self, lun: int, start_sector: int, image_path: Path) -> None:
        _, fh, _ = self._require_tools()
        port = self.ensure_ready(self._port)
        if not image_path.is_file():
            raise FileNotFoundError(f"기록할 이미지가 없습니다: {image_path}")

        size = image_path.stat().st_size
        if size % SECTOR_SIZE != 0:
            raise ValueError(f"이미지 크기({size})가 {SECTOR_SIZE}B 섹터 배수가 아닙니다.")
        num_sectors = size // SECTOR_SIZE

        xml_body = (
            '<?xml version="1.0" ?>\n'
            "<data>\n"
            f'  <program SECTOR_SIZE_IN_BYTES="{SECTOR_SIZE}" '
            f'file_sector_offset="0" '
            f'filename="{image_path.name}" '
            f'label="write_lun{lun}_s{start_sector}" '
            f'num_partition_sectors="{num_sectors}" '
            f'partofsingleimage="false" '
            f'physical_partition_number="{lun}" '
            f'readbackverify="false" '
            f'sparse="false" '
            f'start_sector="{start_sector}" />\n'
            "</data>\n"
        )
        if self.cfg.dry_run:
            self.log(
                f"[DRY-RUN] fh_loader write LUN={lun} start={start_sector} count={num_sectors} <- {image_path}"
            )
            return

        xml_path = image_path.parent / f"_fh_write_lun{lun}_s{start_sector}.xml"
        try:
            xml_path.write_text(xml_body, encoding="utf-8")
            _run_edl_process(
                [
                    str(fh),
                    f"--port=\\\\.\\{port}",
                    f"--search_path={image_path.parent}",
                    f"--sendxml={xml_path.name}",
                    "--memoryname=ufs",
                    "--noprompt",
                    "--showpercentagecomplete",
                    "--zlpawarehost=1",
                ],
                cwd=image_path.parent,
                timeout=90,
                log=self.log,
            )
        finally:
            if xml_path.exists():
                xml_path.unlink()

    def flash_qfil(
        self,
        xml_dir: Path,
        rawprogram_xmls: list[Path],
        patch_xmls: list[Path],
    ) -> None:
        _, fh, _ = self._require_tools()
        port = self.ensure_ready(self._port)
        raw_names = ",".join(p.name for p in rawprogram_xmls)
        patch_names = ",".join(p.name for p in patch_xmls)
        cmd = [
            str(fh),
            f"--port=\\\\.\\{port}",
            f"--search_path={xml_dir}",
            f"--sendxml={raw_names}",
        ]
        if patch_names:
            cmd.append(f"--sendxml={patch_names}")
        cmd.extend(
            [
                "--setactivepartition=1",
                "--memoryname=ufs",
                "--showpercentagecomplete",
                "--zlpawarehost=1",
                "--noprompt",
            ]
        )
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        _run_edl_process(cmd, cwd=xml_dir, timeout=1800, log=self.log)

    def reset_device(self) -> None:
        _, fh, _ = self._require_tools()
        port = self.ensure_ready(self._port)
        cmd = [str(fh), f"--port=\\\\.\\{port}", "--reset", "--noprompt", "--memoryname=ufs"]
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        _run_edl_process(cmd, timeout=30, log=self.log)


class QdlEdlBackend(EdlBackend):
    """Single-binary Qualcomm qdl backend (https://github.com/qualcomm/qdl, v2.7+ recommended).

    Uses Firehose XML (<read> / <program>) with `--storage ufs --skip-reset --include <dir>`
    so sequential reads and GPT writes stay in EDL mode without Python venv dependencies.
    """

    def __init__(self, cfg: ToolConfig, log: LogFn = _noop):
        super().__init__(cfg, log)
        self._first_call_done = False

    def _require_tools(self) -> tuple[Path, Path]:
        qdl = Path(self.cfg.qdl_path) if self.cfg.qdl_path else None
        loader = self._require_loader()
        if not qdl or not qdl.is_file():
            raise FileNotFoundError(
                "qdl 실행 파일을 찾을 수 없습니다. tools/qdl/qdl (또는 실행 폴더/PATH)에 배치해 주세요."
            )
        return qdl, loader

    def ensure_ready(self, port_override: str = "") -> str:
        self._require_tools()
        if self.cfg.dry_run:
            self.log("[DRY-RUN] EDL(qdl) 장치 감지 생략")
            return "dry-run"
        devs = detect_edl_devices()
        if not devs:
            raise RuntimeError(
                "Qualcomm EDL 9008 장치(05c6:9008)가 감지되지 않았습니다. "
                "전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB를 연결해 주세요."
            )
        return devs[0].get("port", "usb:05c6:9008")

    def _paced_sleep(self) -> None:
        if self._first_call_done and not self.cfg.dry_run:
            time.sleep(0.5)
        self._first_call_done = True

    def read_sectors(self, lun: int, start_sector: int, num_sectors: int, out_path: Path) -> None:
        qdl, loader = self._require_tools()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        xml_body = (
            '<?xml version="1.0" ?>\n'
            "<data>\n"
            f'  <read SECTOR_SIZE_IN_BYTES="{SECTOR_SIZE}" '
            f'filename="{out_path.name}" '
            f'label="read_lun{lun}_s{start_sector}" '
            f'num_partition_sectors="{num_sectors}" '
            f'physical_partition_number="{lun}" '
            f'start_sector="{start_sector}" />\n'
            "</data>\n"
        )
        if self.cfg.dry_run:
            self.log(
                f"[DRY-RUN] {qdl} --storage ufs --skip-reset --include {out_path.parent} "
                f"{loader} <read_xml LUN={lun} start={start_sector} count={num_sectors} -> {out_path.name}>"
            )
            return

        with tempfile.TemporaryDirectory() as td:
            xml_path = Path(td) / "read_op.xml"
            xml_path.write_text(xml_body, encoding="utf-8")
            self._paced_sleep()
            _run_edl_process(
                [
                    str(qdl),
                    "--storage",
                    "ufs",
                    "--skip-reset",
                    "--include",
                    str(out_path.parent),
                    str(loader),
                    str(xml_path),
                ],
                cwd=out_path.parent,
                extra_lib_dir=qdl.parent,
                timeout=(60 if num_sectors <= 2048 else 180),
                log=self.log,
            )
        if not out_path.is_file():
            raise RuntimeError(f"qdl 읽기 완료 후 출력 파일이 생성되지 않았습니다: {out_path}")

    def write_sectors(self, lun: int, start_sector: int, image_path: Path) -> None:
        qdl, loader = self._require_tools()
        if not image_path.is_file():
            raise FileNotFoundError(f"기록할 이미지가 없습니다: {image_path}")

        size = image_path.stat().st_size
        if size % SECTOR_SIZE != 0:
            raise ValueError(f"이미지 크기({size})가 {SECTOR_SIZE}B 섹터 배수가 아닙니다.")
        num_sectors = size // SECTOR_SIZE

        xml_body = (
            '<?xml version="1.0" ?>\n'
            "<data>\n"
            f'  <program SECTOR_SIZE_IN_BYTES="{SECTOR_SIZE}" '
            f'file_sector_offset="0" '
            f'filename="{image_path.name}" '
            f'label="write_lun{lun}_s{start_sector}" '
            f'num_partition_sectors="{num_sectors}" '
            f'partofsingleimage="false" '
            f'physical_partition_number="{lun}" '
            f'readbackverify="false" '
            f'sparse="false" '
            f'start_sector="{start_sector}" />\n'
            "</data>\n"
        )
        if self.cfg.dry_run:
            self.log(
                f"[DRY-RUN] {qdl} --storage ufs --skip-reset --include {image_path.parent} "
                f"{loader} <program_xml LUN={lun} start={start_sector} count={num_sectors} <- {image_path.name}>"
            )
            return

        with tempfile.TemporaryDirectory() as td:
            xml_path = Path(td) / "write_op.xml"
            xml_path.write_text(xml_body, encoding="utf-8")
            self._paced_sleep()
            _run_edl_process(
                [
                    str(qdl),
                    "--storage",
                    "ufs",
                    "--skip-reset",
                    "--include",
                    str(image_path.parent),
                    str(loader),
                    str(xml_path),
                ],
                cwd=image_path.parent,
                extra_lib_dir=qdl.parent,
                timeout=90,
                log=self.log,
            )

    def flash_qfil(
        self,
        xml_dir: Path,
        rawprogram_xmls: list[Path],
        patch_xmls: list[Path],
    ) -> None:
        qdl, loader = self._require_tools()
        xml_args = [str(p) for p in rawprogram_xmls] + [str(p) for p in patch_xmls]
        cmd = [
            str(qdl),
            "--storage",
            "ufs",
            "--include",
            str(xml_dir),
            str(loader),
            *xml_args,
        ]
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        self._paced_sleep()
        _run_edl_process(
            cmd,
            cwd=xml_dir,
            extra_lib_dir=qdl.parent,
            timeout=1800,
            log=self.log,
        )

    def reset_device(self) -> None:
        qdl, loader = self._require_tools()
        cmd = [str(qdl), "--storage", "ufs", str(loader), "reset"]
        if self.cfg.dry_run:
            self.log(f"[DRY-RUN] {' '.join(cmd)}")
            return
        _run_edl_process(cmd, extra_lib_dir=qdl.parent, timeout=30, log=self.log)


def create_edl_backend(cfg: ToolConfig, log: LogFn = _noop) -> EdlBackend:
    eff = cfg.resolve_effective_backend()
    if eff == "fh_loader":
        return WindowsFhLoaderBackend(cfg, log=log)
    if eff == "qdl":
        return QdlEdlBackend(cfg, log=log)
    return BkerlerEdlBackend(cfg, log=log)
