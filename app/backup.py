"""Device-unique partition & GPT backup session manager for TB371FC."""

from __future__ import annotations

import datetime
import hashlib
import json
import shutil
from pathlib import Path
from typing import Callable, Optional

from .edl_backend import EdlBackend
from .gpt import (
    BACKUP_GPT_SECTORS,
    PRIMARY_GPT_SECTORS,
    GptEntry,
    parse_primary_gpt_entries,
    validate_gpt_pair,
)

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, str], None]

# Complete set of 28 TB371FC device-unique / calibration / security partitions
# (matching our verified pre-unlock backup) plus abl_a/abl_b for relock verification.
DEVICE_UNIQUE_PARTITIONS: tuple[str, ...] = (
    # LUN 0
    "ssd",
    "persist",
    "misc",
    "keystore",
    "frp",
    "metadata",
    # LUN 3
    "cdt",
    "ddr",
    "mdmddr",
    # LUN 4
    "devinfo",
    "dip",
    "apdp",
    "msadp",
    "limits",
    "limits-cdsp",
    "storsec",
    "uefivarstore",
    "secdata",
    "vm-keystore",
    "vm-data",
    # LUN 5
    "modemst1",
    "modemst2",
    "fsg",
    "fsc",
    "mdm1m9kefs1",
    "mdm1m9kefs2",
    "mdm1m9kefs3",
    "mdm1m9kefsc",
)

NUM_UFS_LUNS = 6


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def create_full_backup_session(
    edl: EdlBackend,
    backups_dir: Path,
    *,
    serial: str = "",
    adb_props: Optional[dict[str, str]] = None,
    active_slot: str = "b",
    include_device_unique: bool = True,
    port_override: str = "",
    sn_img_path: Optional[Path] = None,
    log: LogFn = lambda _m: None,
    progress: ProgressFn = lambda _p, _t: None,
) -> Path:
    """Dump all LUN 0..5 GPTs, abl_a/abl_b, and all device-unique partitions via EDL."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    tag = serial.strip() or "TB371FC"
    session_dir = backups_dir / f"{tag}_{ts}"
    gpt_dir = session_dir / "gpt"
    parts_dir = session_dir / "partitions"
    abl_dir = session_dir / "abl"
    gpt_dir.mkdir(parents=True, exist_ok=True)
    parts_dir.mkdir(parents=True, exist_ok=True)
    abl_dir.mkdir(parents=True, exist_ok=True)

    if adb_props:
        (session_dir / "adb_getprop.json").write_text(
            json.dumps(adb_props, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    sn_img_meta: dict[str, str] = {}
    if sn_img_path and sn_img_path.is_file():
        archived_sn = session_dir / "sn.img"
        shutil.copy2(sn_img_path, archived_sn)
        sn_img_meta = {
            "sn_img_file": "sn.img",
            "sn_img_sha256": sha256_file(archived_sn),
        }
        log(f"[BACKUP] 기기 전용 sn.img 사본을 백업 세션에 함께 보관했습니다: {archived_sn}")

    edl.ensure_ready(port_override=port_override)

    if edl.cfg.dry_run:
        log("[DRY-RUN] LUN 0~5 GPT 및 고유 파티션 백업 시뮬레이션 완료")
        manifest = {
            "session_name": session_dir.name,
            "created_at": ts,
            "serial": tag,
            "active_slot": active_slot,
            "dry_run": True,
            "luns": {},
            "partitions": {},
            "abl_files": {},
            "adb_vbmeta_digest": (adb_props or {}).get("ro.boot.vbmeta.digest", ""),
            **sn_img_meta,
        }
        (session_dir / "backup_manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return session_dir

    lun_meta: dict[str, dict] = {}
    partition_index: dict[str, tuple[int, GptEntry]] = {}

    # 1. Dump Primary & Backup GPTs for LUN 0..5 dynamically
    for lun in range(NUM_UFS_LUNS):
        main_path = gpt_dir / f"gpt-main-lun{lun}-first6.bin"
        bak_path = gpt_dir / f"gpt-backup-lun{lun}-last5.bin"

        progress(10 + int((lun / NUM_UFS_LUNS) * 20), f"LUN {lun} GPT 백업 중 ({lun + 1}/{NUM_UFS_LUNS})...")
        log(f"[BACKUP] LUN {lun} Primary GPT 읽는 중...")
        edl.read_sectors(lun, 0, PRIMARY_GPT_SECTORS, main_path)
        m_hdr, entries = parse_primary_gpt_entries(main_path.read_bytes())
        backup_start_lba = m_hdr["bak_lba"] - (BACKUP_GPT_SECTORS - 1)

        log(f"[BACKUP] LUN {lun} Backup GPT 읽는 중 (LBA {backup_start_lba})...")
        edl.read_sectors(lun, backup_start_lba, BACKUP_GPT_SECTORS, bak_path)
        validate_gpt_pair(main_path.read_bytes(), bak_path.read_bytes())

        lun_meta[str(lun)] = {
            "backup_start_lba": backup_start_lba,
            "bak_lba": m_hdr["bak_lba"],
            "main_file": str(main_path.relative_to(session_dir)),
            "main_sha256": sha256_file(main_path),
            "backup_file": str(bak_path.relative_to(session_dir)),
            "backup_sha256": sha256_file(bak_path),
            "partition_count": len(entries),
        }
        for ent in entries:
            partition_index[ent.name] = (lun, ent)

    if 0 in lun_meta:
        _, _, lun0_entries = validate_gpt_pair(
            (session_dir / lun_meta["0"]["main_file"]).read_bytes(),
            (session_dir / lun_meta["0"]["backup_file"]).read_bytes(),
        )
        lun0_names = {e.name for e in lun0_entries}
        if "rawdump" not in lun0_names and "proinfo" in lun0_names:
            log(
                "[WARN] 현재 LUN 0 GPT에 'rawdump' 대신 임시 'proinfo'가 남아 있습니다 "
                "(이전 Lock 3단계 원복 미완료 상태). Lock 실행 시 자동으로 원본 'rawdump' 복구본을 생성합니다."
            )

    # 2. Dump abl_a and abl_b (for relock compatibility verification)
    abl_files: dict[str, dict] = {}
    for abl_name in ("abl_a", "abl_b"):
        if abl_name in partition_index:
            lun, ent = partition_index[abl_name]
            out_p = abl_dir / f"{abl_name}.bin"
            log(f"[BACKUP] {abl_name} 덤프 중 (LUN {lun}, {ent.sectors} sectors)...")
            edl.read_sectors(lun, ent.start_lba, ent.sectors, out_p)
            abl_files[abl_name] = {
                "lun": lun,
                "start_lba": ent.start_lba,
                "sectors": ent.sectors,
                "file": str(out_p.relative_to(session_dir)),
                "sha256": sha256_file(out_p),
            }

    # 3. Dump all device-unique partitions dynamically using live GPT offsets
    backed_parts: dict[str, dict] = {}
    if include_device_unique:
        total = sum(1 for n in DEVICE_UNIQUE_PARTITIONS if n in partition_index)
        done = 0
        for pname in DEVICE_UNIQUE_PARTITIONS:
            if pname not in partition_index:
                continue
            done += 1
            lun, ent = partition_index[pname]
            out_p = parts_dir / f"{pname}.img"
            pct = 38 + int((done / max(total, 1)) * 58)
            progress(pct, f"고유 파티션 백업 중 ({done}/{total}): {pname}")
            log(
                f"[BACKUP] ({done}/{total}) {pname} 백업 중 "
                f"(LUN {lun}, LBA {ent.start_lba}, {ent.size_bytes // 1024} KiB)..."
            )
            edl.read_sectors(lun, ent.start_lba, ent.sectors, out_p)
            backed_parts[pname] = {
                "lun": lun,
                "start_lba": ent.start_lba,
                "sectors": ent.sectors,
                "size_bytes": ent.size_bytes,
                "file": str(out_p.relative_to(session_dir)),
                "sha256": sha256_file(out_p),
            }

    manifest = {
        "session_name": session_dir.name,
        "created_at": ts,
        "serial": tag,
        "active_slot": active_slot,
        "dry_run": False,
        "luns": lun_meta,
        "partitions": backed_parts,
        "abl_files": abl_files,
        "adb_vbmeta_digest": (adb_props or {}).get("ro.boot.vbmeta.digest", ""),
        "build_fingerprint": (adb_props or {}).get("ro.bootimage.build.fingerprint", "")
        or (adb_props or {}).get("ro.build.fingerprint", ""),
        **sn_img_meta,
    }
    (session_dir / "backup_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    log(
        f"[OK] 백업 완료: {session_dir} "
        f"(GPT 6개 LUN, 고유 파티션 {len(backed_parts)}개, abl {len(abl_files)}개)"
    )
    return session_dir


def list_backup_sessions(backups_dir: Path) -> list[dict]:
    if not backups_dir.is_dir():
        return []
    sessions = []
    for child in sorted(backups_dir.iterdir(), reverse=True):
        mpath = child / "backup_manifest.json"
        if not child.is_dir() or not mpath.is_file():
            continue
        try:
            m = json.loads(mpath.read_text(encoding="utf-8"))
            lun0 = m.get("luns", {}).get("0", {})
            relock_state_path = child / "relock_state.json"
            relock_prepared = relock_state_path.is_file()
            gpt_restore_pending = False
            gpt_restored = False
            if relock_prepared:
                try:
                    rs = json.loads(relock_state_path.read_text(encoding="utf-8"))
                    gpt_restored = bool(rs.get("restored", False))
                    gpt_restore_pending = not gpt_restored
                except Exception:
                    gpt_restore_pending = True
            sessions.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "created_at": m.get("created_at", ""),
                    "serial": m.get("serial", ""),
                    "active_slot": m.get("active_slot", "b"),
                    "dry_run": bool(m.get("dry_run", False)),
                    "partition_count": len(m.get("partitions", {})),
                    "has_lun0_gpt": bool(lun0.get("main_file") and lun0.get("backup_file")),
                    "has_sn_img": (child / "sn.img").is_file(),
                    "build_fingerprint": m.get("build_fingerprint", ""),
                    "relock_prepared": relock_prepared,
                    "gpt_restore_pending": gpt_restore_pending,
                    "gpt_restored": gpt_restored,
                }
            )
        except Exception:
            continue
    return sessions


def verify_session_lun0_backup(
    session_dir: Path, *, allow_proinfo_state: bool = False
) -> tuple[Path, Path, int, dict]:
    """Load and cryptographically verify LUN 0 Primary & Backup GPT in a session.

    When allow_proinfo_state=True, accepts a LUN 0 GPT that already has temporary
    'proinfo' instead of 'rawdump' (e.g., backed up after a prior Lock cycle whose
    Step 3 GPT restore was skipped) so callers can reconstruct the original 'rawdump' GPT.
    """
    mpath = session_dir / "backup_manifest.json"
    if not mpath.is_file():
        raise FileNotFoundError(f"backup_manifest.json을 찾을 수 없습니다: {session_dir}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    lun0 = manifest.get("luns", {}).get("0")
    if not lun0:
        raise ValueError(f"백업 세션에 LUN 0 GPT 정보가 없습니다: {session_dir}")

    main_path = session_dir / lun0["main_file"]
    bak_path = session_dir / lun0["backup_file"]
    if not main_path.is_file() or not bak_path.is_file():
        raise FileNotFoundError("백업된 LUN 0 GPT 파일이 누락되었습니다.")

    if sha256_file(main_path) != lun0["main_sha256"]:
        raise ValueError("백업된 LUN 0 Primary GPT의 SHA-256 해시가 일치하지 않습니다!")
    if sha256_file(bak_path) != lun0["backup_sha256"]:
        raise ValueError("백업된 LUN 0 Backup GPT의 SHA-256 해시가 일치하지 않습니다!")

    _, _, entries = validate_gpt_pair(main_path.read_bytes(), bak_path.read_bytes())
    names = {e.name for e in entries}
    if "rawdump" not in names:
        if allow_proinfo_state and "proinfo" in names:
            return main_path, bak_path, int(lun0["backup_start_lba"]), manifest
        raise ValueError("백업된 LUN 0 GPT에 원본 'rawdump' 파티션이 없습니다!")

    return main_path, bak_path, int(lun0["backup_start_lba"]), manifest
