"""High-level Unlock & Relock workflows and thread-safe background job runner."""

from __future__ import annotations

import dataclasses
import datetime
import json
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Optional

from .abl import verify_abl_proinfo_mechanism
from .backup import (
    create_full_backup_session,
    list_backup_sessions,
    sha256_file,
    verify_session_lun0_backup,
)
from .config import ToolConfig, get_app_root
from .device import AdbFastbootClient, detect_edl_devices
from .edl_backend import EdlBackend, create_edl_backend
from .gpt import (
    BACKUP_GPT_SECTORS,
    PRIMARY_GPT_SECTORS,
    parse_primary_gpt_entries,
    patch_lun0_gpt_for_proinfo,
    validate_gpt_pair,
)

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, str], None]


def discover_safe_stock_qfil_xmls(firmware_dir: Path) -> tuple[Path, list[Path], list[Path], bool]:
    """Locate and validate TB371FC stock ZUI QFIL XMLs while preserving persist & blocking efuse.

    Returns: (xml_dir, rawprogram_xmls, patch_xmls, used_save_persist_xml)
    """
    if not firmware_dir.is_dir():
        raise FileNotFoundError(f"순정 펌웨어 폴더를 찾을 수 없습니다: {firmware_dir}")

    # Support selecting either the extracted ZUI root folder or its image/ subfolder
    xml_dir = firmware_dir
    if (firmware_dir / "image").is_dir() and any((firmware_dir / "image").glob("rawprogram*.xml")):
        xml_dir = firmware_dir / "image"

    raw_xmls: list[Path] = []
    used_save_persist = False

    # LUN 0: ALWAYS prefer rawprogram0_save_persist1.xml to preserve device-unique persist!
    rp0_safe = xml_dir / "rawprogram0_save_persist1.xml"
    rp0_unsparse = xml_dir / "rawprogram_unsparse0.xml"
    rp0_std = xml_dir / "rawprogram0.xml"
    if rp0_safe.is_file():
        raw_xmls.append(rp0_safe)
        used_save_persist = True
    elif rp0_unsparse.is_file():
        raw_xmls.append(rp0_unsparse)
    elif rp0_std.is_file():
        raw_xmls.append(rp0_std)
    else:
        raise FileNotFoundError(
            f"선택한 폴더({xml_dir})에서 rawprogram0*.xml을 찾을 수 없습니다. "
            "순정 ZUI QFIL 펌웨어 압축을 푼 폴더(또는 image 폴더)를 선택해 주세요."
        )

    # LUN 1..5: strictly select rawprogram{N}.xml (NEVER rawprogram4_enable_efuse.xml!)
    for lun in range(1, 6):
        cand_unsp = xml_dir / f"rawprogram_unsparse{lun}.xml"
        cand_std = xml_dir / f"rawprogram{lun}.xml"
        if cand_unsp.is_file():
            raw_xmls.append(cand_unsp)
        elif cand_std.is_file():
            raw_xmls.append(cand_std)

    patch_xmls = [xml_dir / f"patch{lun}.xml" for lun in range(6) if (xml_dir / f"patch{lun}.xml").is_file()]

    # Verify all referenced image files exist before touching the device
    missing_imgs: list[str] = []
    for x in raw_xmls:
        root = ET.parse(x).getroot()
        for prog in root.findall(".//program"):
            fname = (prog.attrib.get("filename") or "").strip()
            label = (prog.attrib.get("label") or "").strip().lower()
            if not fname:
                continue
            # If fallback rawprogram0.xml has persist.img, we will strip it before flashing
            if x == raw_xmls[0] and not used_save_persist and label == "persist":
                continue
            if not (xml_dir / fname).is_file():
                missing_imgs.append(fname)

    if missing_imgs:
        preview = ", ".join(missing_imgs[:8])
        more = f" 외 {len(missing_imgs) - 8}개" if len(missing_imgs) > 8 else ""
        raise FileNotFoundError(
            f"순정 펌웨어 폴더({xml_dir})에 누락된 이미지 파일이 있습니다: {preview}{more}"
        )

    return xml_dir, raw_xmls, patch_xmls, used_save_persist


def _make_persist_safe_rawprogram0(orig_xml: Path, out_xml: Path) -> Path:
    """Create a persist-preserving copy of rawprogram0.xml (clears filename on persist)."""
    tree = ET.parse(orig_xml)
    root = tree.getroot()
    for prog in root.findall(".//program"):
        if (prog.attrib.get("label") or "").strip().lower() == "persist":
            prog.attrib["filename"] = ""
    tree.write(out_xml, encoding="utf-8", xml_declaration=True)
    return out_xml


def validate_sn_img(sn_path: Path) -> dict:
    """Validate that a Lenovo per-device unlock token (sn.img) exists and is non-empty."""
    if not sn_path.is_file():
        raise FileNotFoundError(
            f"언락 토큰 파일(sn.img)을 찾을 수 없습니다: {sn_path}\n"
            f"본인 기기 시리얼로 발급받은 sn.img 파일을 실행 폴더({get_app_root() / 'sn.img'})에 배치해 주세요."
        )
    size = sn_path.stat().st_size
    if size <= 0:
        raise ValueError(f"sn.img 파일이 비어 있습니다 (0 bytes): {sn_path}")
    if size > 16 * 1024 * 1024:
        raise ValueError(f"sn.img 파일 크기가 비정상적으로 큽니다 ({size} bytes): {sn_path}")
    return {"path": str(sn_path), "size_bytes": size, "sha256": sha256_file(sn_path)}


def _wait_for_edl(timeout: int = 25, log: LogFn = lambda _m: None) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if detect_edl_devices():
            return
        time.sleep(1.0)
    raise RuntimeError(
        "EDL 9008 장치가 감지되지 않았습니다. 전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB를 연결해 주세요."
    )


class BootloaderWorkflows:
    def __init__(
        self,
        cfg: ToolConfig,
        *,
        log: LogFn = lambda _m: None,
        progress: ProgressFn = lambda _p, _t: None,
        adb_client: Optional[AdbFastbootClient] = None,
        edl_backend: Optional[EdlBackend] = None,
    ):
        self.cfg = cfg
        self.log = log
        self.progress = progress
        self.adb = adb_client or AdbFastbootClient(cfg, log=log)
        self.edl = edl_backend or create_edl_backend(cfg, log=log)

    # ------------------------------------------------------------------
    # Unlock Flow: 1) Device Check + Full Partition Backup -> 2) Unlock
    # ------------------------------------------------------------------
    def _resolve_sn_img(self, sn_img_path: str = "", session_dir: str = "") -> Optional[Path]:
        candidates: list[Optional[Path]] = []
        if sn_img_path.strip():
            candidates.append(Path(sn_img_path.strip()))
        if session_dir.strip():
            candidates.append(Path(session_dir.strip()) / "sn.img")
        if self.cfg.sn_img_path.strip():
            candidates.append(Path(self.cfg.sn_img_path.strip()))
        candidates.append(get_app_root() / "sn.img")
        for c in candidates:
            if c and c.is_file():
                return c
        return None

    def unlock_backup(
        self,
        *,
        port_override: str = "",
        slot_override: str = "",
        sn_img_path: str = "",
    ) -> dict:
        self.log("=== [UNLOCK 1단계] 연결 기기 확인 및 필수 파티션 전체 백업 시작 ===")
        resolved_sn = self._resolve_sn_img(sn_img_path=sn_img_path)
        if resolved_sn:
            sn_meta = validate_sn_img(resolved_sn)
            self.log(
                f"[사전 확인] sn.img 준비됨: {resolved_sn} "
                f"({sn_meta['size_bytes']} bytes, sha256={sn_meta['sha256'][:12]}...)"
            )
        else:
            self.log(
                f"[WARN] 실행 폴더({get_app_root() / 'sn.img'})에서 sn.img를 찾지 못했습니다.\n"
                "  1단계 파티션 백업은 먼저 진행하지만, 2단계 Unlock을 실행하려면 본인 기기용 sn.img가 반드시 필요합니다."
            )

        snap = self.adb.probe_device()
        adb_props: dict[str, str] = {}
        serial = snap.serial
        slot = slot_override or snap.slot_suffix.lstrip("_") or "b"

        if snap.mode == "adb":
            self.log(
                f"[기기 확인] ADB 연결됨: serial={snap.serial}, model={snap.model}, "
                f"slot=_{slot}, verifiedbootstate={snap.verified_boot_state}"
            )
            if not snap.is_tb371fc:
                raise RuntimeError(
                    f"연결된 기기({snap.model}/{snap.product})가 TB371FC가 아닙니다. 안전을 위해 중단합니다."
                )
            adb_props = self.adb.get_adb_props()
            self.log("[EDL 전환] `adb reboot edl`로 9008 모드 진입 중...")
            self.adb.adb_reboot("edl")
            if not self.cfg.dry_run:
                _wait_for_edl(timeout=25, log=self.log)
        elif snap.mode == "edl":
            self.log(f"[기기 확인] EDL 9008 모드 연결됨: {snap.edl_port or snap.edl_name}")
        elif snap.mode == "fastboot":
            raise RuntimeError(
                "현재 Fastboot 모드입니다. 백업을 먼저 진행하려면 전원을 끄고 "
                "볼륨 상(+) 버튼을 누른 채 USB를 연결해 EDL 9008 모드로 진입해 주세요."
            )
        else:
            if not self.cfg.dry_run:
                raise RuntimeError(
                    "연결된 기기가 없습니다. USB 디버깅이 켜진 상태(ADB) 또는 EDL 9008 모드로 연결해 주세요."
                )
            self.log("[DRY-RUN] 기기 미연결 상태 - 시뮬레이션 백업 진행")

        self.progress(5, "연결 기기 및 sn.img 사전 확인 중...")
        session_dir = create_full_backup_session(
            self.edl,
            Path(self.cfg.backups_dir),
            serial=serial,
            adb_props=adb_props,
            active_slot=slot,
            include_device_unique=True,
            port_override=port_override,
            sn_img_path=resolved_sn,
            log=self.log,
            progress=self.progress,
        )
        self.progress(100, f"백업 완료: {session_dir.name}")
        self.log(
            "\n[다음 단계 안내]\n"
            "1. 백업이 완료되었습니다. 태블릿의 전원 + 볼륨 하(-) 버튼을 8~10초 길게 눌러 EDL에서 재부팅하세요.\n"
            "2. 개발자 옵션에서 'OEM 잠금 해제'가 켜져 있는지 확인한 뒤 Fastboot 모드로 진입하세요.\n"
            f"3. 실행 폴더({get_app_root() / 'sn.img'})에 본인 기기용 sn.img가 있는지 확인하고 Unlock 2단계를 실행하세요."
        )
        return {
            "session_dir": str(session_dir),
            "session_name": session_dir.name,
            "sn_img_archived": bool(resolved_sn),
        }

    def unlock_execute(self, *, sn_img_path: str = "", session_dir: str = "") -> dict:
        self.log("=== [UNLOCK 2단계] Fastboot 부트로더 언락 실행 ===")
        if session_dir:
            sdir = Path(session_dir)
            if not (sdir / "backup_manifest.json").is_file():
                raise FileNotFoundError(f"선택한 백업 세션이 유효하지 않습니다: {sdir}")
            self.log(f"[확인] 사전 백업 세션 확인됨: {sdir.name}")

        if sn_img_path.strip():
            sn_path = Path(sn_img_path.strip())
        else:
            sn_path = self._resolve_sn_img(session_dir=session_dir) or (get_app_root() / "sn.img")
        sn_meta = validate_sn_img(sn_path)
        self.log(
            f"[확인] sn.img 검증 통과: {sn_path} "
            f"({sn_meta['size_bytes']} bytes, sha256={sn_meta['sha256'][:12]}...)"
        )

        if not self.cfg.dry_run:
            snap = self.adb.probe_device()
            if snap.mode == "adb":
                self.log("[ADB] Fastboot 모드로 재부팅 중...")
                self.adb.adb_reboot("bootloader")
                time.sleep(6.0)
                snap = self.adb.probe_device()
            if snap.mode != "fastboot":
                raise RuntimeError(
                    "Fastboot 모드의 태블릿이 감지되지 않았습니다. Fastboot로 진입한 뒤 다시 시도해 주세요."
                )
            self.log(f"[Fastboot] 연결됨: serial={snap.serial}, unlocked={snap.fastboot_unlocked}")
            if snap.fastboot_unlocked.lower() == "yes":
                self.log("[INFO] 이미 부트로더가 언락(unlocked: yes) 상태입니다.")
                return {"already_unlocked": True}

        self.progress(30, "sn.img 검증 통과 — Fastboot 언락 전송 중...")
        self.adb.fastboot_unlock_with_sn(sn_path)
        self.progress(100, "언락 명령 전송 완료 (태블릿 화면 승인 대기)")
        self.log(
            "\n[완료] 언락 명령 전송 완료!\n"
            "태블릿 화면에 확인 메시지가 표시되면 볼륨 키로 승인 후 전원 키를 눌러 언락(초기화)을 완료하세요."
        )
        return {"already_unlocked": False, "sn_img": str(sn_path)}

    # ------------------------------------------------------------------
    # Lock Prep Flow: Stock Check & Persist-Safe Stock ZUI QFIL Restore
    # ------------------------------------------------------------------
    def check_stock_status(self) -> dict:
        self.log("=== [LOCK 준비] 순정 ZUI 상태 점검 (veritymode=enforcing) ===")
        self.progress(30, "연결된 기기 순정 상태 점검 중...")
        snap = self.adb.probe_device()
        if snap.mode != "adb":
            raise RuntimeError(
                "순정 상태 점검을 위해서는 태블릿이 Android(순정 ZUI)로 정상 부팅되어 "
                "USB 디버깅(ADB)으로 연결되어 있어야 합니다."
            )
        if not snap.is_tb371fc:
            raise RuntimeError(f"연결된 기기({snap.model}/{snap.product})가 TB371FC가 아닙니다.")

        is_enforcing = snap.verity_mode == "enforcing"
        self.log(
            f"[ADB] model={snap.model}, slot={snap.slot_suffix}, "
            f"veritymode={snap.verity_mode or '(없음)'}, "
            f"verifiedbootstate={snap.verified_boot_state or '(없음)'}, "
            f"flash.locked={snap.flash_locked or '(없음)'}"
        )
        if is_enforcing:
            self.progress(100, "순정 상태 점검 통과 (veritymode=enforcing)")
            self.log("[OK] 순정 서명 ZUI 상태(veritymode=enforcing)가 확인되었습니다. 'Lock 실행' 탭으로 진행할 수 있습니다.")
        else:
            self.progress(100, f"비순정 감지 (veritymode={snap.verity_mode or '없음'}) — 순정 ZUI 복구 필요")
            self.log(
                f"[WARN] ro.boot.veritymode가 '{snap.verity_mode or '(없음)'}'입니다 (enforcing 필수).\n"
                "커스텀 롬 또는 루팅(boot/vbmeta 변조) 상태입니다. 먼저 순정 ZUI 펌웨어 복구를 진행한 뒤 1회 정상 부팅해 다시 점검하세요."
            )
        return {
            "stock_ready": is_enforcing,
            "serial": snap.serial,
            "model": snap.model,
            "slot_suffix": snap.slot_suffix,
            "verity_mode": snap.verity_mode,
            "verified_boot_state": snap.verified_boot_state,
            "flash_locked": snap.flash_locked,
            "build_fingerprint": snap.build_fingerprint,
        }

    def restore_stock_firmware(
        self,
        *,
        firmware_dir: str,
        port_override: str = "",
    ) -> dict:
        self.log("=== [LOCK 준비] 순정 ZUI QFIL 펌웨어 복구 (EDL 9008 · persist 보존) ===")
        self.progress(10, "순정 펌웨어 XML 및 이미지 무결성 검사 중...")
        fw_path = Path(firmware_dir.strip())
        xml_dir, raw_xmls, patch_xmls, used_save_persist = discover_safe_stock_qfil_xmls(fw_path)

        temp_xml: Optional[Path] = None
        if not used_save_persist:
            temp_xml = xml_dir / "_bootloadermod_rawprogram0_save_persist.xml"
            _make_persist_safe_rawprogram0(raw_xmls[0], temp_xml)
            raw_xmls[0] = temp_xml
            self.log("[안전 보호] rawprogram0.xml에서 persist 덮어쓰기를 자동 제외했습니다.")
        else:
            self.log(f"[안전 보호] {raw_xmls[0].name} 사용 (기기 고유 persist 파티션 보존)")

        self.log(f"[확인] 펌웨어 경로: {xml_dir}")
        self.log(f"[확인] rawprogram: {[p.name for p in raw_xmls]}")
        self.log(f"[확인] patch     : {[p.name for p in patch_xmls]}")

        try:
            if not self.cfg.dry_run:
                snap = self.adb.probe_device()
                if snap.mode == "adb":
                    if not snap.is_tb371fc:
                        raise RuntimeError("연결된 기기가 TB371FC가 아닙니다. 안전을 위해 중단합니다.")
                    self.progress(20, "ADB에서 EDL 9008 모드로 전환 중...")
                    self.log("[EDL 전환] `adb reboot edl`로 9008 모드 진입 중...")
                    self.adb.adb_reboot("edl")
                    _wait_for_edl(timeout=25, log=self.log)
                elif snap.mode == "edl":
                    self.log(f"[기기 확인] EDL 9008 모드 연결됨: {snap.edl_port or snap.edl_name}")
                else:
                    raise RuntimeError(
                        "ADB 또는 EDL 9008 모드로 태블릿을 연결해 주세요. "
                        "(전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB 연결)"
                    )

            self.progress(30, "EDL 9008 연결 및 순정 ZUI 펌웨어 기록 중 (수 분 소요)...")
            self.edl.ensure_ready(port_override=port_override)
            self.edl.flash_qfil(xml_dir, raw_xmls, patch_xmls)
            self.progress(100, "순정 ZUI 펌웨어 복구 완료 (재부팅 후 순정 상태 점검 필요)")
        finally:
            if temp_xml is not None and temp_xml.exists():
                temp_xml.unlink()

        self.log(
            "\n[완료] 순정 ZUI 펌웨어 복구가 완료되었습니다!\n"
            "다음 단계 (필수):\n"
            "1. 자동 재부팅되지 않으면 전원 + 볼륨 하(-) 버튼을 8~10초 길게 눌러 순정 ZUI로 부팅하세요.\n"
            "2. 초기 설정 완료 후 USB 디버깅을 켜고 '순정 상태 점검' 버튼으로 veritymode=enforcing을 확인하세요.\n"
            "3. 점검 통과 후 'Lock 실행' 탭의 1~4단계를 진행하시면 됩니다."
        )
        return {
            "restored_stock": True,
            "xml_dir": str(xml_dir),
            "rawprogram_xmls": [p.name for p in raw_xmls],
            "patch_xmls": [p.name for p in patch_xmls],
        }

    # ------------------------------------------------------------------
    # Lock Flow: 1) Prepare (Verify + Temp proinfo GPT) -> 2) Lock -> 3) Restore GPT -> 4) Verify
    # ------------------------------------------------------------------
    def relock_prepare(
        self,
        *,
        session_dir: str = "",
        port_override: str = "",
        slot_override: str = "",
        allow_digest_mismatch: bool = True,
    ) -> dict:
        self.log("=== [LOCK 1단계] 순정/ABL 호환성 검증 및 임시 proinfo GPT 적용 ===")
        snap = self.adb.probe_device()
        slot = slot_override or snap.slot_suffix.lstrip("_")

        if snap.mode == "adb":
            self.log(
                f"[ADB 점검] serial={snap.serial}, slot={snap.slot_suffix}, "
                f"veritymode={snap.verity_mode}, vbmeta.digest={snap.vbmeta_digest}"
            )
            if not snap.is_tb371fc:
                raise RuntimeError("연결된 기기가 TB371FC가 아닙니다. 안전을 위해 중단합니다.")
            if snap.verity_mode and snap.verity_mode != "enforcing":
                raise RuntimeError(
                    f"ro.boot.veritymode가 '{snap.verity_mode}'입니다 (enforcing 필수).\n"
                    "커스텀 롬/루팅/vbmeta 변조 상태에서 리락하면 부팅 불가(corrupt)가 됩니다. "
                    "먼저 100% 순정 ZUI 펌웨어로 복구해 주세요."
                )
            if session_dir:
                mpath = Path(session_dir) / "backup_manifest.json"
                if mpath.is_file():
                    m = json.loads(mpath.read_text(encoding="utf-8"))
                    ref_digest = m.get("adb_vbmeta_digest", "")
                    if ref_digest and snap.vbmeta_digest and ref_digest != snap.vbmeta_digest:
                        msg = (
                            f"현재 vbmeta.digest({snap.vbmeta_digest})가 백업 당시({ref_digest})와 다릅니다!"
                        )
                        if not allow_digest_mismatch:
                            raise RuntimeError(
                                msg + " (순정 OTA 업데이트 후라면 '다이제스트 차이 허용' 옵션을 체크하세요.)"
                            )
                        self.log(f"[WARN] {msg} (사용자 허용으로 계속 진행)")
            self.log("[EDL 전환] `adb reboot edl`로 9008 모드 진입 중...")
            self.adb.adb_reboot("edl")
            if not self.cfg.dry_run:
                _wait_for_edl(timeout=25, log=self.log)
        elif snap.mode == "edl":
            self.log(f"[기기 확인] EDL 9008 모드 연결됨: {snap.edl_port or snap.edl_name}")
        elif not self.cfg.dry_run:
            raise RuntimeError(
                "ADB 또는 EDL 9008 모드로 태블릿을 연결해 주세요. "
                "(전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB 연결)"
            )

        if not slot:
            slot = "b"
            self.log("[INFO] 활성 슬롯을 ADB로 읽지 못해 기본 슬롯 'b'로 abl을 검증합니다.")

        # Resolve or create backup session
        if session_dir:
            sdir = Path(session_dir)
            orig_main, orig_bak, backup_start_lba, manifest = verify_session_lun0_backup(sdir)
            self.log(f"[백업 확인] 기존 백업 세션 LUN 0 GPT 무결성 검증 통과: {sdir.name}")
        else:
            self.log("[INFO] 선택한 기존 백업이 없어 현재 기기에서 새 백업 세션을 먼저 생성합니다...")
            sdir = create_full_backup_session(
                self.edl,
                Path(self.cfg.backups_dir),
                serial=snap.serial or "TB371FC",
                active_slot=slot,
                include_device_unique=True,
                port_override=port_override,
                log=self.log,
            )
            if self.cfg.dry_run:
                return {"session_dir": str(sdir), "dry_run": True}
            orig_main, orig_bak, backup_start_lba, manifest = verify_session_lun0_backup(sdir)

        if self.cfg.dry_run:
            self.log("[DRY-RUN] 실기기 abl 검증 및 임시 LUN 0 GPT 기록 시뮬레이션 완료")
            return {"session_dir": str(sdir), "dry_run": True}

        self.progress(35, "EDL 9008 연결 및 실기기 LUN 0 GPT 검증 중...")
        self.edl.ensure_ready(port_override=port_override)

        # Live safety cross-check: dump live LUN 0 Primary GPT & live abl_<slot>
        live_dir = sdir / "relock_work"
        live_dir.mkdir(parents=True, exist_ok=True)
        live_main = live_dir / "live-gpt-main-lun0.bin"
        live_bak = live_dir / "live-gpt-backup-lun0.bin"
        live_lun4_main = live_dir / "live-gpt-main-lun4.bin"
        live_abl = live_dir / f"live-abl_{slot}.bin"

        self.log("[실기기 검증] 현재 LUN 0 GPT 읽는 중...")
        self.edl.read_sectors(0, 0, PRIMARY_GPT_SECTORS, live_main)
        live_m_hdr, _ = parse_primary_gpt_entries(live_main.read_bytes())
        live_bak_start = live_m_hdr["bak_lba"] - (BACKUP_GPT_SECTORS - 1)
        self.edl.read_sectors(0, live_bak_start, BACKUP_GPT_SECTORS, live_bak)
        validate_gpt_pair(live_main.read_bytes(), live_bak.read_bytes())

        if sha256_file(live_main) != sha256_file(orig_main):
            self.log(
                "[WARN] 현재 기기의 LUN 0 Primary GPT가 선택한 백업과 다릅니다. "
                "현재 시점의 원본을 별도 보존하여 안전하게 작업합니다."
            )
            orig_main = live_main
            orig_bak = live_bak
            backup_start_lba = live_bak_start

        self.log(f"[실기기 검증] 현재 LUN 4 GPT 및 abl_{slot} 덤프 중...")
        self.edl.read_sectors(4, 0, PRIMARY_GPT_SECTORS, live_lun4_main)
        _, lun4_entries = parse_primary_gpt_entries(live_lun4_main.read_bytes())
        abl_entry = next((e for e in lun4_entries if e.name == f"abl_{slot}"), None)
        if abl_entry is None:
            raise RuntimeError(f"LUN 4 GPT에서 abl_{slot} 파티션을 찾을 수 없습니다.")
        self.edl.read_sectors(4, abl_entry.start_lba, abl_entry.sectors, live_abl)

        self.progress(65, f"실기기 abl_{slot} 호환성 검증 중...")
        abl_info = verify_abl_proinfo_mechanism(live_abl)
        self.log(
            f"[OK] 실기기 abl_{slot} 호환성 검증 통과! "
            f"(prc={abl_info['prc_xrefs']}, proinfo={abl_info['proinfo_xrefs']}, 0x19000=True)"
        )

        # Generate & verify temporary proinfo GPT
        temp_main = live_dir / "temp-gpt-main-lun0-proinfo.bin"
        temp_bak = live_dir / "temp-gpt-backup-lun0-proinfo.bin"
        patch_info = patch_lun0_gpt_for_proinfo(orig_main, orig_bak, temp_main, temp_bak)
        self.log(
            f"[OK] 임시 LUN 0 GPT 생성 완료 (entry[{patch_info['entry_index']}] rawdump -> proinfo, "
            f"diff={patch_info['primary_diff_bytes']}B, arr_crc={patch_info['array_crc']})"
        )

        # Save relock state BEFORE writing so restore always knows exact restore files & LBA
        state = {
            "prepared_at": datetime.datetime.now().isoformat(),
            "slot": slot,
            "orig_main": str(orig_main),
            "orig_bak": str(orig_bak),
            "orig_main_sha256": sha256_file(orig_main),
            "orig_bak_sha256": sha256_file(orig_bak),
            "backup_start_lba": backup_start_lba,
            "patch_info": patch_info,
            "abl_check": abl_info,
        }
        (sdir / "relock_state.json").write_text(
            json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        self.progress(85, "임시 proinfo LUN 0 GPT 기록 중...")
        self.log("[EDL 기록] 임시 LUN 0 Primary GPT 기록 중 (sector 0)...")
        self.edl.write_sectors(0, 0, temp_main)
        self.log(f"[EDL 기록] 임시 LUN 0 Backup GPT 기록 중 (sector {backup_start_lba})...")
        self.edl.write_sectors(0, backup_start_lba, temp_bak)
        self.progress(100, "임시 proinfo GPT 적용 완료")

        self.log(
            "\n[완료] 임시 proinfo GPT 적용 완료!\n"
            "다음 단계:\n"
            "1. 태블릿 전원 + 볼륨 하(-) 버튼을 8~10초 길게 눌러 EDL에서 재부팅하세요.\n"
            "   (진동 시 전원만 떼고 볼륨 하(-) 유지 → Fastboot 진입, 또는 ZUI 부팅 후 ADB로 전환)\n"
            "2. Lock 2단계('fastboot flashing lock 실행') 버튼을 눌러주세요."
        )
        return {"session_dir": str(sdir), "patch_info": patch_info, "abl_check": abl_info}

    def relock_lock(self) -> dict:
        self.log("=== [LOCK 2단계] Fastboot 부트로더 Lock 실행 ===")
        if not self.cfg.dry_run:
            snap = self.adb.probe_device()
            if snap.mode == "adb":
                self.log("[ADB] Fastboot 모드로 재부팅 중...")
                self.adb.adb_reboot("bootloader")
                time.sleep(6.0)
                snap = self.adb.probe_device()
            if snap.mode != "fastboot":
                raise RuntimeError(
                    "Fastboot 모드의 태블릿이 감지되지 않았습니다. Fastboot로 진입한 뒤 다시 시도해 주세요."
                )
            self.log(
                f"[Fastboot] serial={snap.serial}, slot={snap.slot_suffix}, unlocked={snap.fastboot_unlocked}"
            )
            if snap.fastboot_unlocked.lower() == "no":
                self.log("[INFO] 이미 부트로더가 잠겨(unlocked: no) 있습니다! 바로 3단계(GPT 원복)로 넘어가세요.")
                return {"already_locked": True}

        self.progress(45, "Fastboot 부트로더 Lock 명령 전송 중...")
        out = self.adb.fastboot_flashing_lock()
        self.progress(100, "fastboot flashing lock 전송 완료")
        self.log(
            "\n[성공] `fastboot flashing lock` 통과!\n"
            "1. 태블릿 화면에서 볼륨 키로 'LOCK THE BOOTLOADER'를 선택하고 전원 키로 승인하세요.\n"
            "2. 공장 초기화 후 언락 경고 화면 없이 순정 ZUI로 부팅되는지 확인하세요.\n"
            "3. 전원을 끄고 볼륨 상(+) 버튼을 누른 채 USB 연결(EDL 9008) 후 Lock 3단계(원본 GPT 원복)를 실행하세요."
        )
        return {"already_locked": False, "output": out}

    def relock_restore(self, *, session_dir: str, port_override: str = "") -> dict:
        self.log("=== [LOCK 3단계] 원본 LUN 0 GPT 복원 (100% 공장 출하 상태 원복) ===")
        sdir = Path(session_dir)
        state_path = sdir / "relock_state.json"

        if state_path.is_file():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            orig_main = Path(state["orig_main"])
            orig_bak = Path(state["orig_bak"])
            backup_start_lba = int(state["backup_start_lba"])
            if sha256_file(orig_main) != state["orig_main_sha256"]:
                raise ValueError("orig_main SHA-256 불일치!")
            if sha256_file(orig_bak) != state["orig_bak_sha256"]:
                raise ValueError("orig_bak SHA-256 불일치!")
            _, _, entries = validate_gpt_pair(orig_main.read_bytes(), orig_bak.read_bytes())
            if not any(e.name == "rawdump" for e in entries):
                raise ValueError("복원 파일에 원본 'rawdump'가 없습니다. 복원을 중단합니다.")
        else:
            orig_main, orig_bak, backup_start_lba, _ = verify_session_lun0_backup(sdir)

        self.log(
            f"[무결성 검증 통과] 원본 LUN 0 GPT 확인 완료 (backup_start_lba={backup_start_lba}, rawdump 존재)"
        )

        if not self.cfg.dry_run:
            snap = self.adb.probe_device()
            if snap.mode == "adb":
                self.log("[ADB] `adb reboot edl`로 9008 모드 진입 중...")
                self.adb.adb_reboot("edl")
                _wait_for_edl(timeout=25, log=self.log)

        self.progress(35, "EDL 9008 연결 및 실기기 LUN 0 GPT 검증 중...")
        self.progress(40, "EDL 9008 연결 및 원본 LUN 0 GPT 복원 중...")
        self.edl.ensure_ready(port_override=port_override)
        self.log("[EDL 복원] 원본 LUN 0 Primary GPT 기록 중 (sector 0)...")
        self.edl.write_sectors(0, 0, orig_main)
        self.progress(75, f"원본 LUN 0 Backup GPT 기록 중 (sector {backup_start_lba})...")
        self.log(f"[EDL 복원] 원본 LUN 0 Backup GPT 기록 중 (sector {backup_start_lba})...")
        self.edl.write_sectors(0, backup_start_lba, orig_bak)
        self.progress(100, "원본 LUN 0 GPT 복원 완료")

        self.log(
            "\n[완료] 원본 LUN 0 GPT가 100% 복원되었습니다!\n"
            "태블릿 전원 + 볼륨 하(-) 버튼을 8~10초 길게 눌러 순정 ZUI로 재부팅한 뒤 '최종 상태 검증'을 눌러 확인하세요."
        )
        return {"restored": True, "backup_start_lba": backup_start_lba}

    def verify_device(self) -> dict:
        self.log("=== [최종 검증] 부트로더 잠금 / Verified Boot 상태 확인 ===")
        snap = self.adb.probe_device()
        result: dict[str, Any] = dataclasses.asdict(snap)

        if snap.mode == "adb":
            passed = (
                snap.flash_locked == "1"
                and snap.device_state == "locked"
                and snap.verified_boot_state == "green"
                and snap.verity_mode == "enforcing"
            )
            result["locked_verified"] = passed
            self.log(
                f"[ADB] flash.locked={snap.flash_locked}, device_state={snap.device_state}, "
                f"verifiedbootstate={snap.verified_boot_state}, veritymode={snap.verity_mode}"
            )
            self.log(f"==> ADB 잠금 검증 결과: {'PASS (완전 잠금/Green)' if passed else 'UNLOCKED 또는 비정상'}")
            return result

        if snap.mode == "fastboot":
            devinfo_out = self.adb.get_fastboot_device_info()
            passed = snap.fastboot_unlocked.lower() == "no" and snap.fastboot_secure.lower() == "yes"
            result["device_info"] = devinfo_out
            result["locked_verified"] = passed
            self.log(
                f"[Fastboot] unlocked={snap.fastboot_unlocked}, secure={snap.fastboot_secure}"
            )
            self.log(f"==> Fastboot 잠금 검증 결과: {'PASS (unlocked: no)' if passed else 'UNLOCKED'}")
            return result

        raise RuntimeError(
            "ADB 또는 Fastboot 모드로 연결된 기기가 없습니다. 부팅 후 USB 디버깅을 켜거나 Fastboot로 연결해 주세요."
        )


class JobManager:
    """Single-slot background job executor with thread-safe live log buffer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False
        self.job_name = ""
        self.status = "idle"  # "idle" | "running" | "success" | "error"
        self.error = ""
        self.result: Any = None
        self.logs: list[str] = []

    def append_log(self, msg: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            for line in str(msg).splitlines():
                self.logs.append(f"[{ts}] {line}")
            if len(self.logs) > 2000:
                self.logs = self.logs[-2000:]

    def clear_logs(self) -> None:
        with self._lock:
            self.logs = []

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "running": self.running,
                "job_name": self.job_name,
                "status": self.status,
                "error": self.error,
                "result": self.result,
                "logs": list(self.logs),
            }

    def start(self, job_name: str, fn: Callable[[LogFn], Any]) -> None:
        with self._lock:
            if self.running:
                raise RuntimeError(f"이미 작업이 실행 중입니다: {self.job_name}")
            self.running = True
            self.job_name = job_name
            self.status = "running"
            self.error = ""
            self.result = None

        def _worker() -> None:
            try:
                res = fn(self.append_log)
                with self._lock:
                    self.result = res
                    self.status = "success"
            except Exception as exc:
                self.append_log(f"[ERROR] {exc}")
                with self._lock:
                    self.error = str(exc)
                    self.status = "error"
            finally:
                with self._lock:
                    self.running = False

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
