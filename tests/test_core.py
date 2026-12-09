"""Comprehensive unit and end-to-end tests for Bootloader Test App."""

from __future__ import annotations

import json
import lzma
import struct
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

from app.abl import verify_abl_proinfo_mechanism
from app.backup import DEVICE_UNIQUE_PARTITIONS, list_backup_sessions
from app.config import ToolConfig, auto_detect_config, check_required_files, ensure_app_directories
from app.device import AdbFastbootClient, DeviceSnapshot, stop_bundled_adb_server
from app.edl_backend import (
    BkerlerEdlBackend,
    EdlBackend,
    EdlTimeoutError,
    QdlEdlBackend,
    WindowsFhLoaderBackend,
)
from app.logger import SingleFileRunLogger
from app.gpt import (
    BACKUP_GPT_SECTORS,
    PRIMARY_GPT_SECTORS,
    SECTOR_SIZE,
    parse_primary_gpt_entries,
    patch_lun0_gpt_for_proinfo,
    validate_gpt_pair,
)
from app.server import create_server
from app.workflows import BootloaderWorkflows, discover_safe_stock_qfil_xmls


def build_synthetic_gpt_pair(
    partitions: list[tuple[str, int, int]],
    *,
    bak_lba: int = 100000,
    num_entries: int = 128,
) -> tuple[bytes, bytes]:
    """Build a valid UFS 4KB Primary (6 sectors) + Backup (5 sectors) GPT pair."""
    entry_sz = 128
    ent_array = bytearray(num_entries * entry_sz)
    for idx, (name, s_lba, e_lba) in enumerate(partitions):
        off = idx * entry_sz
        # Non-zero type & unique GUIDs (16 bytes each)
        ent_array[off : off + 16] = struct.pack("<QQ", 0x1122334400000000 | (idx + 1), 0xAABBCCDD55667788)
        ent_array[off + 16 : off + 32] = struct.pack("<QQ", 0x9988776600000000 | (idx + 100), 0x123456789ABCDEF0)
        struct.pack_into("<QQQ", ent_array, off + 32, s_lba, e_lba, 0)
        ent_array[off + 56 : off + 128] = name.encode("utf-16le").ljust(72, b"\x00")

    arr_crc = zlib.crc32(ent_array) & 0xFFFFFFFF

    def _make_hdr(cur_lba: int, alt_lba: int, part_lba: int) -> bytes:
        hdr = bytearray(92)
        struct.pack_into(
            "<8sIIIIQQQQ",
            hdr,
            0,
            b"EFI PART",
            0x00010000,
            92,
            0,
            0,
            cur_lba,
            alt_lba,
            6,
            bak_lba - BACKUP_GPT_SECTORS,
        )
        hdr[56:72] = b"\xAA" * 16
        struct.pack_into("<QIII", hdr, 72, part_lba, num_entries, entry_sz, arr_crc)
        hcrc = zlib.crc32(hdr) & 0xFFFFFFFF
        struct.pack_into("<I", hdr, 16, hcrc)
        return bytes(hdr)

    main_buf = bytearray(PRIMARY_GPT_SECTORS * SECTOR_SIZE)
    main_buf[SECTOR_SIZE : SECTOR_SIZE + 92] = _make_hdr(1, bak_lba, 2)
    main_buf[2 * SECTOR_SIZE : 2 * SECTOR_SIZE + len(ent_array)] = ent_array

    bak_buf = bytearray(BACKUP_GPT_SECTORS * SECTOR_SIZE)
    bak_buf[0 : len(ent_array)] = ent_array
    bak_buf[4 * SECTOR_SIZE : 4 * SECTOR_SIZE + 92] = _make_hdr(
        bak_lba, 1, bak_lba - (BACKUP_GPT_SECTORS - 1)
    )
    return bytes(main_buf), bytes(bak_buf)


def build_synthetic_abl_elf(*, include_proinfo: bool = True, include_0x19000: bool = True) -> bytes:
    """Build a minimal LZMA-compressed PE32+ image matching TB371FC abl.elf checks."""
    pe = bytearray(0x4000)
    pe[0:2] = b"MZ"
    e_lfanew = 0x80
    struct.pack_into("<I", pe, 0x3C, e_lfanew)
    pe[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    opt_sz = 0xF0
    struct.pack_into("<H", pe, e_lfanew + 20, opt_sz)

    sec_off = e_lfanew + 24 + opt_sz
    text_va = 0x1000
    text_rptr = 0x1000
    text_rsize = 0x1000
    struct.pack_into("<8sIIII", pe, sec_off, b".text\x00\x00\x00", text_rsize, text_va, text_rsize, text_rptr)

    # Strings placed at page 0x2000
    prc_off = 0x2100
    proinfo_off = 0x2200
    lock_menu_off = 0x2300

    prc_bytes = b"Prc device unlocked, don't allow lock\x00"
    proinfo_bytes = ("proinfo" if include_proinfo else "otherpt").encode("utf-16le") + b"\x00\x00"
    lock_menu_bytes = b"LOCK THE BOOTLOADER\x00"
    pe[prc_off : prc_off + len(prc_bytes)] = prc_bytes
    pe[proinfo_off : proinfo_off + len(proinfo_bytes)] = proinfo_bytes
    pe[lock_menu_off : lock_menu_off + len(lock_menu_bytes)] = lock_menu_bytes

    def _encode_adrp(pc: int, target_page: int, rd: int) -> int:
        delta_pages = (target_page - (pc & ~0xFFF)) >> 12
        imm = delta_pages & ((1 << 21) - 1)
        immlo = imm & 0x3
        immhi = (imm >> 2) & 0x7FFFF
        return 0x90000000 | (immlo << 29) | (immhi << 5) | (rd & 0x1F)

    def _encode_add(rd: int, rn: int, imm12: int) -> int:
        return 0x91000000 | ((imm12 & 0xFFF) << 10) | ((rn & 0x1F) << 5) | (rd & 0x1F)

    # Emit AArch64 sequence at 0x1020
    pc = 0x1020
    insns = [
        _encode_adrp(pc, 0x2000, 0),
        _encode_add(0, 0, prc_off & 0xFFF),
        0x52920001 if include_0x19000 else 0xD503201F,  # mov w1, #0x9000
        0x72A00021 if include_0x19000 else 0xD503201F,  # movk w1, #0x1, lsl #16
        _encode_adrp(pc + 16, 0x2000, 2),
        _encode_add(2, 2, proinfo_off & 0xFFF),
    ]
    for i, insn in enumerate(insns):
        struct.pack_into("<I", pe, text_rptr + 0x20 + i * 4, insn)

    compressed = lzma.compress(bytes(pe), format=lzma.FORMAT_ALONE)
    return b"\x7fELF" + b"\x00" * 60 + compressed


class FakeEdlBackend(EdlBackend):
    """In-memory UFS LUN simulator for testing backup & relock workflows."""

    def __init__(self, cfg: ToolConfig, abl_bytes: bytes):
        super().__init__(cfg)
        self.writes: list[tuple[int, int, bytes]] = []
        self.qfil_flashes: list[tuple[Path, list[Path], list[Path]]] = []
        self.reset_calls: int = 0
        self.lun_gpts: dict[int, tuple[bytes, bytes, int]] = {}
        self.abl_bytes = abl_bytes

        # Partition layout matching all 28 TB371FC device-unique partitions + rawdump + abl_a/abl_b
        lun_defs: dict[int, tuple[int, list[tuple[str, int, int]]]] = {
            0: (
                30693375,
                [
                    ("ssd", 10, 11),
                    ("persist", 12, 19),
                    ("misc", 20, 23),
                    ("keystore", 24, 27),
                    ("frp", 28, 31),
                    ("rawdump", 100, 32867),  # 128 MiB -> 32768 sectors
                    ("metadata", 33000, 33007),
                ],
            ),
            1: (1023, [("xbl_a", 10, 15)]),
            2: (1023, [("xbl_b", 10, 15)]),
            3: (4095, [("cdt", 10, 11), ("ddr", 12, 15), ("mdmddr", 16, 17)]),
            4: (
                20000,
                [
                    ("abl_a", 100, 100 + (len(abl_bytes) + SECTOR_SIZE - 1) // SECTOR_SIZE - 1),
                    ("abl_b", 200, 200 + (len(abl_bytes) + SECTOR_SIZE - 1) // SECTOR_SIZE - 1),
                    ("devinfo", 300, 301),
                    ("dip", 302, 303),
                    ("apdp", 304, 305),
                    ("msadp", 306, 307),
                    ("limits", 308, 309),
                    ("limits-cdsp", 310, 311),
                    ("storsec", 312, 313),
                    ("uefivarstore", 314, 315),
                    ("secdata", 316, 317),
                    ("vm-keystore", 318, 319),
                    ("vm-data", 320, 321),
                ],
            ),
            5: (
                10000,
                [
                    ("modemst1", 10, 13),
                    ("modemst2", 14, 17),
                    ("fsg", 18, 21),
                    ("fsc", 22, 23),
                    ("mdm1m9kefs1", 24, 25),
                    ("mdm1m9kefs2", 26, 27),
                    ("mdm1m9kefs3", 28, 29),
                    ("mdm1m9kefsc", 30, 31),
                ],
            ),
        }
        for lun, (bak_lba, parts) in lun_defs.items():
            m, b = build_synthetic_gpt_pair(parts, bak_lba=bak_lba)
            self.lun_gpts[lun] = (m, b, bak_lba - (BACKUP_GPT_SECTORS - 1))

    def ensure_ready(self, port_override: str = "") -> str:
        return port_override or "COM9"

    def read_sectors(self, lun: int, start_sector: int, num_sectors: int, out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        m, b, bak_start = self.lun_gpts[lun]
        if start_sector == 0 and num_sectors == PRIMARY_GPT_SECTORS:
            out_path.write_bytes(m)
            return
        if start_sector == bak_start and num_sectors == BACKUP_GPT_SECTORS:
            out_path.write_bytes(b)
            return
        if lun == 4 and start_sector in (100, 200):
            padded = self.abl_bytes.ljust(num_sectors * SECTOR_SIZE, b"\x00")
            out_path.write_bytes(padded)
            return
        # Deterministic dummy content for device-unique partitions
        seed = f"lun{lun}_s{start_sector}_n{num_sectors}".encode("ascii")
        out_path.write_bytes((seed * ((num_sectors * SECTOR_SIZE // len(seed)) + 1))[: num_sectors * SECTOR_SIZE])

    def write_sectors(self, lun: int, start_sector: int, image_path: Path) -> None:
        data = image_path.read_bytes()
        self.writes.append((lun, start_sector, data))
        m, b, bak_start = self.lun_gpts[lun]
        if start_sector == 0 and len(data) == PRIMARY_GPT_SECTORS * SECTOR_SIZE:
            self.lun_gpts[lun] = (data, b, bak_start)
        elif start_sector == bak_start and len(data) == BACKUP_GPT_SECTORS * SECTOR_SIZE:
            self.lun_gpts[lun] = (m, data, bak_start)

    def flash_qfil(
        self,
        xml_dir: Path,
        rawprogram_xmls: list[Path],
        patch_xmls: list[Path],
    ) -> None:
        self.qfil_flashes.append((xml_dir, list(rawprogram_xmls), list(patch_xmls)))

    def reset_device(self) -> None:
        self.reset_calls += 1


class FakeAdbFastboot:
    """Mock ADB/Fastboot client with programmable device state."""

    def __init__(self, snapshot: DeviceSnapshot):
        self.snapshot = snapshot
        self.calls: list[tuple] = []

    def probe_device(self) -> DeviceSnapshot:
        return self.snapshot

    def get_adb_props(self) -> dict[str, str]:
        return {
            "ro.product.vendor.model": self.snapshot.model,
            "ro.product.vendor.name": self.snapshot.product,
            "ro.boot.slot_suffix": self.snapshot.slot_suffix,
            "ro.boot.veritymode": self.snapshot.verity_mode,
            "ro.boot.vbmeta.digest": self.snapshot.vbmeta_digest,
            "ro.bootimage.build.fingerprint": self.snapshot.build_fingerprint,
        }

    def adb_reboot(self, target: str = "") -> None:
        self.calls.append(("adb_reboot", target))

    def fastboot_unlock_with_sn(self, sn_img: Path) -> None:
        self.calls.append(("fastboot_unlock_with_sn", str(sn_img)))

    def fastboot_flashing_lock(self) -> str:
        self.calls.append(("fastboot_flashing_lock",))
        return "OKAY [ 0.050s]"

    def fastboot_reboot(self) -> None:
        self.calls.append(("fastboot_reboot",))

    def get_fastboot_device_info(self) -> str:
        return "(bootloader) Device unlocked: false"


class TestGptAndAbl(unittest.TestCase):
    def test_patch_lun0_gpt_exact_15_byte_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            main_b, bak_b = build_synthetic_gpt_pair(
                [("persist", 10, 20), ("rawdump", 100, 32867), ("userdata", 33000, 99000)],
                bak_lba=30693375,
            )
            orig_m = d / "orig_main.bin"
            orig_b = d / "orig_bak.bin"
            out_m = d / "out_main.bin"
            out_b = d / "out_bak.bin"
            orig_m.write_bytes(main_b)
            orig_b.write_bytes(bak_b)

            info = patch_lun0_gpt_for_proinfo(orig_m, orig_b, out_m, out_b)
            self.assertEqual(info["entry_index"], 1)
            self.assertEqual(info["backup_start_lba"], 30693371)
            # rawdump -> proinfo differs in all 7 ASCII chars (7 bytes) + 4B arr_crc + 4B hdr_crc = 15 bytes max
            self.assertLessEqual(info["primary_diff_bytes"], 15)
            self.assertLessEqual(info["backup_diff_bytes"], 15)

            _, _, entries = validate_gpt_pair(out_m.read_bytes(), out_b.read_bytes())
            names = [e.name for e in entries]
            self.assertIn("proinfo", names)
            self.assertNotIn("rawdump", names)

    def test_patch_rejects_existing_proinfo_and_small_rawdump(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # Case 1: proinfo already exists
            m1, b1 = build_synthetic_gpt_pair([("rawdump", 100, 300), ("proinfo", 400, 600)])
            (d / "m1.bin").write_bytes(m1)
            (d / "b1.bin").write_bytes(b1)
            with self.assertRaises(ValueError):
                patch_lun0_gpt_for_proinfo(d / "m1.bin", d / "b1.bin", d / "om.bin", d / "ob.bin")

            # Case 2: rawdump too small (< 26 sectors)
            m2, b2 = build_synthetic_gpt_pair([("rawdump", 100, 110)])
            (d / "m2.bin").write_bytes(m2)
            (d / "b2.bin").write_bytes(b2)
            with self.assertRaises(ValueError):
                patch_lun0_gpt_for_proinfo(d / "m2.bin", d / "b2.bin", d / "om.bin", d / "ob.bin")

            # Case 3: corrupted CRC
            bad_m = bytearray(m1)
            bad_m[2 * SECTOR_SIZE + 56] ^= 0xFF
            with self.assertRaises(ValueError):
                validate_gpt_pair(bytes(bad_m), b1)

    def test_verify_abl_proinfo_mechanism(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            good = d / "abl_good.elf"
            good.write_bytes(build_synthetic_abl_elf(include_proinfo=True, include_0x19000=True))
            res = verify_abl_proinfo_mechanism(good)
            self.assertTrue(res["compatible"])
            self.assertTrue(res["proinfo_offset_0x19000_verified"])

            no_proinfo = d / "abl_no_proinfo.elf"
            no_proinfo.write_bytes(build_synthetic_abl_elf(include_proinfo=False, include_0x19000=True))
            with self.assertRaises(ValueError):
                verify_abl_proinfo_mechanism(no_proinfo)

            no_off = d / "abl_no_offset.elf"
            no_off.write_bytes(build_synthetic_abl_elf(include_proinfo=True, include_0x19000=False))
            with self.assertRaises(ValueError):
                verify_abl_proinfo_mechanism(no_off)


class TestEdlBackendsDryRun(unittest.TestCase):
    def test_windows_fh_loader_and_bkerler_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            qs = d / "QSaharaServer.exe"
            fh = d / "fh_loader.exe"
            loader = d / "prog_firehose_ddr.elf"
            py = d / "python"
            edl_py = d / "edl.py"
            img = d / "gpt.bin"
            for p in (qs, fh, loader, py, edl_py):
                p.write_bytes(b"stub")
            img.write_bytes(b"\x00" * (PRIMARY_GPT_SECTORS * SECTOR_SIZE))

            cfg = ToolConfig(
                qsahara_path=str(qs),
                fh_loader_path=str(fh),
                loader_path=str(loader),
                edl_python_path=str(py),
                edl_script_path=str(edl_py),
                dry_run=True,
            )
            logs: list[str] = []
            win_edl = WindowsFhLoaderBackend(cfg, log=logs.append)
            self.assertEqual(win_edl.ensure_ready("COM7"), "COM7")
            win_edl.read_sectors(0, 0, 6, d / "out.bin")
            win_edl.write_sectors(0, 0, img)
            self.assertTrue(any("QSaharaServer.exe" in l for l in logs))
            self.assertTrue(any("fh_loader write" in l for l in logs))

            bk_logs: list[str] = []
            bk_edl = BkerlerEdlBackend(cfg, log=bk_logs.append)
            self.assertEqual(bk_edl.ensure_ready(), "dry-run")
            bk_edl.read_sectors(0, 0, 6, d / "out2.bin")
            bk_edl.write_sectors(0, 0, img)
            self.assertTrue(any("rs 0 6" in l for l in bk_logs))
            self.assertTrue(any("ws 0" in l for l in bk_logs))

    def test_qdl_backend_dry_run_and_xml_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            qdl = d / "qdl"
            loader = d / "prog_firehose_ddr.elf"
            img = d / "gpt.bin"
            qdl.write_bytes(b"qdl_bin")
            loader.write_bytes(b"elf")
            img.write_bytes(b"\x00" * (PRIMARY_GPT_SECTORS * SECTOR_SIZE))

            # Dry-run mode
            cfg_dry = ToolConfig(qdl_path=str(qdl), loader_path=str(loader), dry_run=True)
            logs: list[str] = []
            be_dry = QdlEdlBackend(cfg_dry, log=logs.append)
            self.assertEqual(be_dry.ensure_ready(), "dry-run")
            be_dry.read_sectors(0, 0, 6, d / "out.bin")
            be_dry.write_sectors(0, 0, img)
            self.assertTrue(any("--storage ufs --skip-reset" in l for l in logs))
            self.assertTrue(any("<read_xml" in l for l in logs))
            self.assertTrue(any("<program_xml" in l for l in logs))

            # Live invocation check (mocking run_process to inspect generated XML and CLI flags)
            cfg_live = ToolConfig(qdl_path=str(qdl), loader_path=str(loader), dry_run=False)
            be_live = QdlEdlBackend(cfg_live)
            captured: list[tuple[list[str], str]] = []

            def _fake_run(cmd, **kwargs):
                xml_file = Path(cmd[-1])
                xml_text = xml_file.read_text(encoding="utf-8")
                captured.append((list(cmd), xml_text))
                if "<read " in xml_text:
                    (Path(kwargs["cwd"]) / "live_out.bin").write_bytes(b"\x11" * (6 * SECTOR_SIZE))
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch("app.edl_backend.run_process", side_effect=_fake_run):
                be_live.read_sectors(0, 0, 6, d / "live_out.bin")
                be_live.write_sectors(0, 30693371, img)

            self.assertEqual(len(captured), 2)
            read_cmd, read_xml = captured[0]
            self.assertIn("--storage", read_cmd)
            self.assertIn("ufs", read_cmd)
            self.assertIn("--skip-reset", read_cmd)
            self.assertIn('SECTOR_SIZE_IN_BYTES="4096"', read_xml)
            self.assertIn('num_partition_sectors="6"', read_xml)
            self.assertIn('filename="live_out.bin"', read_xml)

            write_cmd, write_xml = captured[1]
            self.assertIn("--skip-reset", write_cmd)
            self.assertIn("<program ", write_xml)
            self.assertIn("start_sector=\"30693371\"", write_xml)
            self.assertIn('filename="gpt.bin"', write_xml)

            # Reset command and timeout -> EdlTimeoutError conversion
            reset_cmds: list[list[str]] = []

            def _fake_reset(cmd, **kwargs):
                reset_cmds.append(list(cmd))
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch("app.edl_backend.run_process", side_effect=_fake_reset):
                be_live.reset_device()
            self.assertEqual(len(reset_cmds), 1)
            self.assertEqual(reset_cmds[0][-1], "reset")

            import subprocess as _sp

            with mock.patch(
                "app.edl_backend.run_process",
                side_effect=_sp.TimeoutExpired(cmd=["qdl"], timeout=60),
            ):
                with self.assertRaises(EdlTimeoutError):
                    be_live.read_sectors(0, 0, 6, d / "timeout_out.bin")


class TestEndToEndWorkflows(unittest.TestCase):
    def test_unlock_and_relock_full_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            sn_img = d / "sn.img"
            sn_img.write_bytes(b"SNIMG_DATA_TOKEN")
            cfg = ToolConfig(backups_dir=str(d / "backups"), sn_img_path=str(sn_img), dry_run=False)
            abl_bytes = build_synthetic_abl_elf()
            fake_edl = FakeEdlBackend(cfg, abl_bytes)

            # 1) Unlock Step 1: ADB device check + EDL full backup (also archives sn.img)
            adb_snap = DeviceSnapshot(
                mode="adb",
                serial="TESTSER123",
                model="Lenovo TB371FC",
                product="TB371FC_PRC",
                slot_suffix="_b",
                verified_boot_state="green",
                verity_mode="enforcing",
                vbmeta_digest="abc123",
                build_fingerprint="Lenovo/TB371FC_PRC/TB371FC:14/test",
                is_tb371fc=True,
            )
            fake_adb = FakeAdbFastboot(adb_snap)

            with mock.patch("app.workflows._wait_for_edl", return_value=None):
                wf = BootloaderWorkflows(cfg, adb_client=fake_adb, edl_backend=fake_edl)
                ub_res = wf.unlock_backup()

            sdir = Path(ub_res["session_dir"])
            self.assertTrue(ub_res["sn_img_archived"])
            self.assertTrue((sdir / "sn.img").is_file())
            manifest = json.loads((sdir / "backup_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["luns"]), 6)
            self.assertEqual(len(manifest["partitions"]), len(DEVICE_UNIQUE_PARTITIONS))
            self.assertIn("abl_a", manifest["abl_files"])
            self.assertIn("abl_b", manifest["abl_files"])
            self.assertIn("sn_img_sha256", manifest)
            sessions = list_backup_sessions(Path(cfg.backups_dir))
            self.assertEqual(len(sessions), 1)
            self.assertTrue(sessions[0]["has_sn_img"])

            # 2) Unlock Step 2: Fastboot unlock auto-resolving archived sn.img
            fake_adb.snapshot = DeviceSnapshot(
                mode="fastboot", serial="TESTSER123", fastboot_unlocked="no", is_tb371fc=True
            )
            ue_res = wf.unlock_execute(session_dir=str(sdir))
            self.assertFalse(ue_res["already_unlocked"])
            self.assertIn(("fastboot_unlock_with_sn", str(sdir / "sn.img")), fake_adb.calls)

            # 3) Safety guard: Relock must refuse non-enforcing veritymode
            fake_adb.snapshot = DeviceSnapshot(
                mode="adb",
                serial="TESTSER123",
                model="Lenovo TB371FC",
                slot_suffix="_b",
                verity_mode="disabled",
                is_tb371fc=True,
            )
            with self.assertRaises(RuntimeError) as ctx:
                wf.relock_prepare(session_dir=str(sdir))
            self.assertIn("enforcing", str(ctx.exception))

            # 4) Relock Step 1: Pure stock ADB -> EDL -> verify abl_b -> write temp proinfo GPT
            fake_adb.snapshot = DeviceSnapshot(
                mode="adb",
                serial="TESTSER123",
                model="Lenovo TB371FC",
                slot_suffix="_b",
                verity_mode="enforcing",
                vbmeta_digest="abc123",
                is_tb371fc=True,
            )
            with mock.patch("app.workflows._wait_for_edl", return_value=None):
                rp_res = wf.relock_prepare(session_dir=str(sdir))
            self.assertTrue(rp_res["abl_check"]["compatible"])
            self.assertTrue((sdir / "relock_state.json").is_file())

            # Confirm live LUN 0 GPT in simulated UFS now has 'proinfo' instead of 'rawdump'
            live_m, _, _ = fake_edl.lun_gpts[0]
            _, live_entries = parse_primary_gpt_entries(live_m)
            self.assertIn("proinfo", [e.name for e in live_entries])
            self.assertNotIn("rawdump", [e.name for e in live_entries])

            # 5) Relock Step 2: Fastboot official lock
            fake_adb.snapshot = DeviceSnapshot(
                mode="fastboot", serial="TESTSER123", fastboot_unlocked="yes", is_tb371fc=True
            )
            rl_res = wf.relock_lock()
            self.assertFalse(rl_res["already_locked"])
            self.assertIn(("fastboot_flashing_lock",), fake_adb.calls)

            # 6) Relock Step 3: Restore original LUN 0 GPT via EDL
            fake_adb.snapshot = DeviceSnapshot(mode="edl", edl_port="COM9", is_tb371fc=True)
            rr_res = wf.relock_restore(session_dir=str(sdir))
            self.assertTrue(rr_res["restored"])
            restored_m, restored_b, _ = fake_edl.lun_gpts[0]
            _, _, restored_entries = validate_gpt_pair(restored_m, restored_b)
            self.assertIn("rawdump", [e.name for e in restored_entries])
            self.assertNotIn("proinfo", [e.name for e in restored_entries])

            # 7) Relock Step 4: Verify final locked Green state
            fake_adb.snapshot = DeviceSnapshot(
                mode="adb",
                serial="TESTSER123",
                model="Lenovo TB371FC",
                flash_locked="1",
                device_state="locked",
                verified_boot_state="green",
                verity_mode="enforcing",
                is_tb371fc=True,
            )
            v_res = wf.verify_device()
            self.assertTrue(v_res["locked_verified"])

    def test_unlock_blocks_non_tb371fc_device(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = ToolConfig(backups_dir=td, dry_run=False)
            fake_adb = FakeAdbFastboot(
                DeviceSnapshot(mode="adb", serial="OTHER1", model="Pixel 9", is_tb371fc=False)
            )
            fake_edl = FakeEdlBackend(cfg, build_synthetic_abl_elf())
            wf = BootloaderWorkflows(cfg, adb_client=fake_adb, edl_backend=fake_edl)
            with self.assertRaises(RuntimeError) as ctx:
                wf.unlock_backup()
            self.assertIn("TB371FC", str(ctx.exception))

    def test_relock_recovers_when_backup_and_device_already_have_proinfo_and_slot_a(self) -> None:
        """If a prior Lock skipped Step 3 (leaving 'proinfo' in LUN 0 GPT) and slot switched to _a,
        Lock Step 1 must verify abl_a/abl_b, reconstruct original 'rawdump' GPT, and Step 3 must restore 'rawdump'."""
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            cfg = ToolConfig(backups_dir=str(d / "backups"), dry_run=False)
            abl_bytes = build_synthetic_abl_elf()
            fake_edl = FakeEdlBackend(cfg, abl_bytes)

            # Simulate device already left with 'proinfo' instead of 'rawdump' in LUN 0 GPT
            m0, b0, bak_start = fake_edl.lun_gpts[0]
            (d / "m0.bin").write_bytes(m0)
            (d / "b0.bin").write_bytes(b0)
            patch_lun0_gpt_for_proinfo(d / "m0.bin", d / "b0.bin", d / "pm0.bin", d / "pb0.bin")
            fake_edl.lun_gpts[0] = ((d / "pm0.bin").read_bytes(), (d / "pb0.bin").read_bytes(), bak_start)

            # 1) Create backup while LUN 0 already has 'proinfo' and active slot is _a
            fake_adb = FakeAdbFastboot(
                DeviceSnapshot(
                    mode="adb",
                    serial="TESTSER123",
                    model="Lenovo TB371FC",
                    slot_suffix="_a",
                    verity_mode="enforcing",
                    is_tb371fc=True,
                )
            )
            wf = BootloaderWorkflows(cfg, adb_client=fake_adb, edl_backend=fake_edl)
            with mock.patch("app.workflows._wait_for_edl", return_value=None):
                ub_res = wf.unlock_backup()
            sdir = Path(ub_res["session_dir"])

            # 2) Run Lock Step 1 directly from EDL 9008 (no ADB) -> verifies BOTH abl_a & abl_b and recovers rawdump!
            fake_adb.snapshot = DeviceSnapshot(mode="edl", edl_name="QUSB_BULK_CID:0412_SN:A1B2C3D4", is_tb371fc=True)
            rp_res = wf.relock_prepare(session_dir=str(sdir))
            self.assertTrue(rp_res["already_proinfo"])
            self.assertTrue(rp_res["abl_check"]["compatible"])
            state = json.loads((sdir / "relock_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["verified_slots"], ["a", "b"])
            self.assertFalse(state["restored"])
            sessions_before = list_backup_sessions(Path(cfg.backups_dir))
            self.assertTrue(sessions_before[0]["gpt_restore_pending"])

            # 3) Run Lock Step 3 -> restores genuine 'rawdump' back to live LUN 0 GPT & clears pending flag!
            rr_res = wf.relock_restore(session_dir=str(sdir))
            self.assertTrue(rr_res["restored"])
            restored_m, restored_b, _ = fake_edl.lun_gpts[0]
            _, _, restored_entries = validate_gpt_pair(restored_m, restored_b)
            self.assertIn("rawdump", [e.name for e in restored_entries])
            self.assertNotIn("proinfo", [e.name for e in restored_entries])
            sessions_after = list_backup_sessions(Path(cfg.backups_dir))
            self.assertFalse(sessions_after[0]["gpt_restore_pending"])
            self.assertTrue(sessions_after[0]["gpt_restored"])

            # 4) Smart reboot_to_system works from EDL, Fastboot, and ADB
            fake_adb.snapshot = DeviceSnapshot(mode="edl", edl_name="QUSB_BULK_CID:0412_SN:A1B2C3D4", is_tb371fc=True)
            r_edl = wf.reboot_to_system()
            self.assertEqual(r_edl["from_mode"], "edl")
            self.assertEqual(fake_edl.reset_calls, 1)

            fake_adb.snapshot = DeviceSnapshot(mode="fastboot", serial="TESTSER123", is_tb371fc=True)
            r_fb = wf.reboot_to_system()
            self.assertEqual(r_fb["from_mode"], "fastboot")
            self.assertIn(("fastboot_reboot",), fake_adb.calls)

            fake_adb.snapshot = DeviceSnapshot(mode="adb", serial="TESTSER123", is_tb371fc=True)
            r_adb = wf.reboot_to_system()
            self.assertEqual(r_adb["from_mode"], "adb")
            self.assertIn(("adb_reboot", ""), fake_adb.calls)

    def test_fastboot_usb_disconnect_vs_remote_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fb = d / "fastboot"
            sn = d / "sn.img"
            fb.write_bytes(b"fb")
            sn.write_bytes(b"SN")
            cfg = ToolConfig(fastboot_path=str(fb), dry_run=False)
            logs: list[str] = []
            client = AdbFastbootClient(cfg, log=logs.append)

            # 1) USB endpoint shutdown during oem unlock-go (Linux + multi-locale Windows Win32 codes)
            for err_msg in (
                "FAILED (reap_urb(0) failed: urb returned error: Cannot send after transport endpoint shutdown)",
                "FAILED (AdbWriteEndpointSync failed: 없는 장치를 지정했습니다. (433))",
                "FAILED (AdbWriteEndpointSync failed: 存在しないデバイスを指定しました。 (433))",
                "FAILED (AdbReadEndpointSync failed: The device is not connected. (1167))",
                "FAILED (AdbWriteEndpointSync failed: The I/O operation has been aborted. (995))",
            ):
                logs.clear()

                def _fake_unlock(cmd, _msg=err_msg, **kwargs):
                    if "unlock-go" in cmd:
                        return mock.Mock(returncode=1, stdout="", stderr=_msg)
                    return mock.Mock(returncode=0, stdout="", stderr="OKAY")

                with mock.patch("app.device.run_process", side_effect=_fake_unlock):
                    client.fastboot_unlock_with_sn(sn)
                self.assertTrue(any("정상 동작" in l for l in logs))

            # 1b) Unknown Win32 error code (e.g. access denied 5) must STILL raise RuntimeError
            def _fake_unlock_err5(cmd, **kwargs):
                if "unlock-go" in cmd:
                    return mock.Mock(
                        returncode=1,
                        stdout="",
                        stderr="FAILED (AdbWriteEndpointSync failed: Access is denied. (5))",
                    )
                return mock.Mock(returncode=0, stdout="", stderr="OKAY")

            with mock.patch("app.device.run_process", side_effect=_fake_unlock_err5):
                with self.assertRaises(RuntimeError):
                    client.fastboot_unlock_with_sn(sn)

            # 2) Genuine remote bootloader rejection on flashing lock -> still raises RuntimeError
            def _fake_lock_reject(cmd, **kwargs):
                return mock.Mock(
                    returncode=1,
                    stdout="",
                    stderr="FAILED (remote: 'Prc device unlocked, don't allow lock')",
                )

            with mock.patch("app.device.run_process", side_effect=_fake_lock_reject):
                with self.assertRaises(RuntimeError):
                    client.fastboot_flashing_lock()

    def test_stop_bundled_adb_server_only_runs_when_frozen(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td)
            import platform as _platform

            is_win = _platform.system().lower() == "windows"
            os_tag = "windows" if is_win else "linux"
            ext = ".exe" if is_win else ""
            adb = bundle / "tools" / os_tag / "platform-tools" / f"adb{ext}"
            adb.parent.mkdir(parents=True, exist_ok=True)
            adb.write_bytes(b"adb")

            # Not frozen -> no-op
            with mock.patch("app.device.get_bundle_root", return_value=None), mock.patch(
                "app.device.subprocess.run"
            ) as m_run:
                stop_bundled_adb_server()
                m_run.assert_not_called()

            # Frozen (_MEIPASS) -> runs `adb kill-server`
            with mock.patch("app.device.get_bundle_root", return_value=bundle), mock.patch(
                "app.device.subprocess.run"
            ) as m_run:
                stop_bundled_adb_server()
                m_run.assert_called_once()
                self.assertEqual(m_run.call_args[0][0], [str(adb), "kill-server"])

    def test_stock_qfil_discovery_preserves_persist_and_excludes_efuse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "TB371FC_ZUI_16.0.474"
            img_dir = root / "image"
            img_dir.mkdir(parents=True)

            # Create rawprogram0 (with persist) AND rawprogram0_save_persist1 (persist blank)
            (img_dir / "boot.img").write_bytes(b"BOOT")
            (img_dir / "persist.img").write_bytes(b"PERSIST")
            (img_dir / "rawprogram0.xml").write_text(
                '<?xml version="1.0" ?><data>'
                '<program label="persist" filename="persist.img" start_sector="12" num_partition_sectors="8" />'
                '<program label="userdata" filename="" start_sector="100" num_partition_sectors="10" />'
                "</data>",
                encoding="utf-8",
            )
            (img_dir / "rawprogram0_save_persist1.xml").write_text(
                '<?xml version="1.0" ?><data>'
                '<program label="persist" filename="" start_sector="12" num_partition_sectors="8" />'
                '<program label="userdata" filename="" start_sector="100" num_partition_sectors="10" />'
                "</data>",
                encoding="utf-8",
            )
            for i in range(1, 6):
                (img_dir / f"rawprogram{i}.xml").write_text(
                    '<?xml version="1.0" ?><data>'
                    '<program label="boot_a" filename="boot.img" start_sector="1" num_partition_sectors="1" />'
                    "</data>",
                    encoding="utf-8",
                )
            for i in range(6):
                (img_dir / f"patch{i}.xml").write_text('<?xml version="1.0" ?><data />', encoding="utf-8")
            # Dangerous XMLs that must NEVER be included
            (img_dir / "rawprogram4_enable_efuse.xml").write_text("<data />", encoding="utf-8")
            (img_dir / "wipe_rawprogram_PHY0.xml").write_text("<data />", encoding="utf-8")

            # Case 1: Prefers official rawprogram0_save_persist1.xml
            xml_dir1, raw_xmls1, patch_xmls1, used_sp1 = discover_safe_stock_qfil_xmls(root)
            self.assertEqual(xml_dir1, img_dir)
            self.assertTrue(used_sp1)
            raw_names = [p.name for p in raw_xmls1]
            self.assertEqual(
                raw_names,
                [
                    "rawprogram0_save_persist1.xml",
                    "rawprogram1.xml",
                    "rawprogram2.xml",
                    "rawprogram3.xml",
                    "rawprogram4.xml",
                    "rawprogram5.xml",
                ],
            )
            self.assertEqual(len(patch_xmls1), 6)

            # Case 2: Without save_persist1, discover flags used_save_persist=False and restore strips persist.img
            (img_dir / "rawprogram0_save_persist1.xml").unlink()
            xml_dir2, raw_xmls2, _patch_xmls2, used_sp2 = discover_safe_stock_qfil_xmls(img_dir)
            self.assertEqual(xml_dir2, img_dir)
            self.assertFalse(used_sp2)
            self.assertEqual(raw_xmls2[0].name, "rawprogram0.xml")

            # Case 3: Workflow check_stock_status & restore_stock_firmware (auto-strips persist.img!)
            cfg = ToolConfig(backups_dir=str(Path(td) / "backups"), dry_run=False)
            fake_adb = FakeAdbFastboot(
                DeviceSnapshot(
                    mode="adb",
                    serial="TESTSER123",
                    model="Lenovo TB371FC",
                    slot_suffix="_b",
                    verified_boot_state="orange",
                    verity_mode="enforcing",
                    is_tb371fc=True,
                )
            )
            fake_edl = FakeEdlBackend(cfg, build_synthetic_abl_elf())
            wf = BootloaderWorkflows(cfg, adb_client=fake_adb, edl_backend=fake_edl)

            chk = wf.check_stock_status()
            self.assertTrue(chk["stock_ready"])

            flashed_rp0_contents: list[str] = []
            orig_flash = fake_edl.flash_qfil

            def _capture_flash(xdir, raws, patches):
                flashed_rp0_contents.append(raws[0].read_text(encoding="utf-8"))
                orig_flash(xdir, raws, patches)

            fake_edl.flash_qfil = _capture_flash  # type: ignore[method-assign]
            with mock.patch("app.workflows._wait_for_edl", return_value=None):
                res = wf.restore_stock_firmware(firmware_dir=str(root))
            self.assertTrue(res["restored_stock"])
            self.assertEqual(len(fake_edl.qfil_flashes), 1)
            flashed_raws = [p.name for p in fake_edl.qfil_flashes[0][1]]
            self.assertNotIn("rawprogram4_enable_efuse.xml", flashed_raws)
            self.assertEqual(len(flashed_raws), 6)
            self.assertEqual(len(flashed_rp0_contents), 1)
            self.assertNotIn("persist.img", flashed_rp0_contents[0])
            self.assertIn('label="persist"', flashed_rp0_contents[0])


class TestPortableDirectoryAndRequiredFiles(unittest.TestCase):
    def test_portable_dir_auto_detect_and_checklist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dirs = ensure_app_directories(root)
            self.assertTrue(dirs["backups"].is_dir())
            self.assertTrue(dirs["firmware"].is_dir())

            # Before dropping sn.img & loader -> reported missing, and never picks external ~/edl
            cfg0 = auto_detect_config(root)
            self.assertEqual(cfg0.backups_dir, str(root / "backups"))
            self.assertEqual(cfg0.edl_python_path, "")
            self.assertEqual(cfg0.edl_script_path, "")
            files0 = {f["key"]: f for f in check_required_files(cfg0, root)}
            self.assertFalse(files0["sn_img"]["present"])
            self.assertEqual(files0["sn_img"]["scope"], "unlock")
            self.assertFalse(files0["loader"]["present"])

            # Drop sn.img next to executable, loader in firmware/, and OS-scoped qdl
            import platform as _platform

            is_win = _platform.system().lower() == "windows"
            os_tag = "windows" if is_win else "linux"
            ext = ".exe" if is_win else ""
            (root / "sn.img").write_bytes(b"LENOVO_SN_TOKEN")
            (root / "firmware" / "prog_firehose_ddr.elf").write_bytes(b"ELF_LOADER")
            (root / "tools" / os_tag / "qdl").mkdir(parents=True, exist_ok=True)
            (root / "tools" / os_tag / "qdl" / f"qdl{ext}").write_bytes(b"QDL_BIN")
            cfg1 = auto_detect_config(root)
            self.assertEqual(cfg1.sn_img_path, str(root / "sn.img"))
            self.assertEqual(cfg1.loader_path, str(root / "firmware" / "prog_firehose_ddr.elf"))
            files1 = {f["key"]: f for f in check_required_files(cfg1, root)}
            self.assertTrue(files1["sn_img"]["present"])
            self.assertTrue(files1["loader"]["present"])
            self.assertIn("qdl", files1)
            self.assertTrue(files1["qdl"]["present"])
            self.assertTrue(files1["qdl"]["bundled"])


class TestLocalHttpServer(unittest.TestCase):
    def test_web_ui_and_rest_api(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            cfg = ToolConfig(
                backups_dir=str(d / "backups"),
                loader_path=str(d / "prog_firehose_ddr.elf"),
                edl_python_path=str(d / "py"),
                edl_script_path=str(d / "edl.py"),
                dry_run=True,
            )
            for p in (cfg.loader_path, cfg.edl_python_path, cfg.edl_script_path):
                Path(p).write_bytes(b"stub")

            srv, _state, url = create_server(cfg, port=0, initial_probe=False)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # Static UI assets
                html = urllib.request.urlopen(f"{url}/").read().decode("utf-8")
                self.assertIn("BootloaderMod", html)
                css = urllib.request.urlopen(f"{url}/style.css").read().decode("utf-8")
                self.assertIn(".topbar", css)
                js = urllib.request.urlopen(f"{url}/app.js").read().decode("utf-8")
                self.assertIn("/api/state", js)

                # GET /api/state
                st = json.loads(urllib.request.urlopen(f"{url}/api/state").read().decode("utf-8"))
                self.assertEqual(st["app_name"], "BootloaderMod")
                self.assertTrue(st["config"]["dry_run"])
                self.assertIn("app_root", st)
                self.assertTrue(any(f["key"] == "sn_img" for f in st["required_files"]))

                # Trigger dry-run unlock_backup job
                req = urllib.request.Request(
                    f"{url}/api/action/unlock_backup",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                resp = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
                self.assertTrue(resp["ok"])

                # Wait for dry-run background job completion (Windows PowerShell probe cold-start can take >2s)
                deadline = time.time() + 20.0
                while time.time() < deadline:
                    st = json.loads(urllib.request.urlopen(f"{url}/api/state").read().decode("utf-8"))
                    if not st["job"]["running"]:
                        break
                    time.sleep(0.1)
                self.assertEqual(st["job"]["status"], "success", msg=f"job={st['job']}")
                self.assertEqual(len(st["sessions"]), 1)

                # Shutdown endpoint
                req_sd = urllib.request.Request(
                    f"{url}/api/shutdown",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                sd = json.loads(urllib.request.urlopen(req_sd).read().decode("utf-8"))
                self.assertTrue(sd["ok"])
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)


class TestDesktopGuiSmoke(unittest.TestCase):
    def test_single_file_run_logger_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "last_run.log"
            logger = SingleFileRunLogger(log_path)
            logger.start_run("first_action", dry_run=True)
            logger.write("FIRST_RUN_LINE")
            logger.finish(True, "ok1")
            self.assertIn("FIRST_RUN_LINE", log_path.read_text(encoding="utf-8"))

            # Second run must overwrite the same file when append=False
            logger.start_run("second_action", dry_run=False, append=False)
            logger.write("SECOND_RUN_LINE")
            logger.finish(False, "err2")
            content = log_path.read_text(encoding="utf-8")
            self.assertNotIn("FIRST_RUN_LINE", content)
            self.assertIn("SECOND_RUN_LINE", content)
            self.assertIn("Status: FAILED", content)
            self.assertEqual(list(Path(td).iterdir()), [log_path])

            # Continuous GUI session mode (append=True) with Tab + Feature metadata, then archive & clear on exit
            logger.start_run(
                "third_action",
                dry_run=True,
                tab_name="Lock 실행",
                feature_name="1단계: ABL 검증 + 임시 GPT 적용",
                append=True,
            )
            logger.write("THIRD_RUN_LINE")
            logger.finish(True, "ok3")
            sess_content = log_path.read_text(encoding="utf-8")
            self.assertIn("SECOND_RUN_LINE", sess_content)
            self.assertIn("Tab    : Lock 실행", sess_content)
            self.assertIn("Feature: 1단계: ABL 검증 + 임시 GPT 적용", sess_content)
            self.assertIn("THIRD_RUN_LINE", sess_content)

            archived = logger.archive_and_clear()
            self.assertIsNotNone(archived)
            assert archived is not None
            self.assertEqual(archived.parent, Path(td) / "log")
            self.assertIn("THIRD_RUN_LINE", archived.read_text(encoding="utf-8"))
            self.assertEqual(log_path.read_text(encoding="utf-8"), "")

    def test_pyside6_main_window_offscreen(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication, QScrollArea
            from app.desktop_ui import MainWindow, PostLockGuideDialog
        except ImportError:
            self.skipTest("PySide6 not installed in this Python interpreter")

        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            sn = d / "sn.img"
            sn.write_bytes(b"SN_TOKEN_TEST")
            cfg = ToolConfig(backups_dir=str(d / "backups"), sn_img_path=str(sn), dry_run=True)
            app = QApplication.instance() or QApplication([])
            with mock.patch("app.config.get_app_root", return_value=d), mock.patch(
                "app.desktop_ui.get_app_root", return_value=d
            ):
                win = MainWindow(cfg, auto_probe=False)
                self.assertIn("BootloaderMod", win.windowTitle())
                self.assertEqual(win.PAGE_TITLES, ["개요", "Unlock", "Lock 준비", "Lock 실행", "설정"])
                self.assertEqual(win.stack.count(), 5)
                self.assertEqual(len(win.nav_buttons), 5)
                # Pages 0..3 must not be wrapped in QScrollArea; only Settings (4) scrolls
                self.assertNotIsInstance(win.stack.widget(0), QScrollArea)
                self.assertNotIsInstance(win.stack.widget(1), QScrollArea)
                self.assertNotIsInstance(win.stack.widget(2), QScrollArea)
                self.assertNotIsInstance(win.stack.widget(3), QScrollArea)
                self.assertIsInstance(win.stack.widget(4), QScrollArea)

                self.assertFalse(hasattr(win, "lbl_sn_banner"))
                self.assertFalse(hasattr(win, "chk_allow_digest"))
                self.assertEqual(win.ed_unlock_sn.text(), str(sn))
                self.assertTrue(win.cfg.dry_run)
                self.assertFalse(hasattr(win, "btn_dryrun"))
                self.assertTrue(hasattr(win, "btn_settings"))
                self.assertIs(win.nav_buttons[4], win.btn_settings)
                # Terminal panel is permanently open
                self.assertFalse(win.terminal_panel.isHidden())

                # Verify Unlock & stock restore buttons are disabled when required files are missing
                self.assertEqual(win.card_ready.objectName(), "Card")
                self.assertFalse(win.btn_unlock_backup.isEnabled())
                self.assertFalse(win.btn_unlock_execute.isEnabled())
                self.assertFalse(win.chk_unlock_confirm.isEnabled())
                self.assertFalse(win.btn_restore_stock.isEnabled())
                # Verify Lock buttons & checkbox are disabled when no backup session exists
                self.assertFalse(win.btn_lock_prepare.isEnabled())
                self.assertFalse(win.btn_lock_execute.isEnabled())
                self.assertFalse(win.chk_relock_confirm.isEnabled())

                # Provide all required files -> readiness turns green, Unlock & Stock Restore enable
                loader = d / "prog_firehose_ddr.elf"
                adb = d / "adb"
                fb = d / "fastboot"
                qdl = d / "qdl"
                for p in (loader, adb, fb, qdl):
                    p.write_bytes(b"bin")
                cfg.loader_path = str(loader)
                cfg.adb_path = str(adb)
                cfg.fastboot_path = str(fb)
                cfg.qdl_path = str(qdl)
                cfg.edl_backend = "qdl"
                win._refresh_local_state()
                self.assertEqual(win.card_ready.objectName(), "CardReady")
                self.assertTrue(win.btn_unlock_backup.isEnabled())
                self.assertTrue(win.btn_unlock_execute.isEnabled())
                self.assertTrue(win.chk_unlock_confirm.isEnabled())
                self.assertTrue(win.btn_restore_stock.isEnabled())
                # Lock still disabled without backup session
                self.assertFalse(win.btn_lock_prepare.isEnabled())
                self.assertFalse(win.chk_relock_confirm.isEnabled())

                # Add a valid backup session with LUN 0 GPT -> Lock buttons enable
                sdir = d / "backups" / "SER1_20261207"
                (sdir / "gpt").mkdir(parents=True, exist_ok=True)
                (sdir / "backup_manifest.json").write_text(
                    json.dumps(
                        {
                            "session_name": sdir.name,
                            "created_at": "20261207",
                            "serial": "SER1",
                            "active_slot": "b",
                            "dry_run": False,
                            "luns": {"0": {"main_file": "gpt/m.bin", "backup_file": "gpt/b.bin"}},
                            "partitions": {},
                        }
                    ),
                    encoding="utf-8",
                )
                win._refresh_local_state()
                self.assertTrue(win.btn_lock_prepare.isEnabled())
                self.assertTrue(win.btn_lock_execute.isEnabled())
                self.assertTrue(win.chk_relock_confirm.isEnabled())
                self.assertIn("SER1_20261207", win.lbl_lock_session_info.text())
                self.assertFalse(win._gpt_restore_pending)
                self.assertEqual(win.badge_lock_step3.objectName(), "StepBadgeBlue")

                # Simulate Lock Step 1 done (restored=False) -> banner visible ONLY on Lock 실행 tab (3)
                (sdir / "relock_state.json").write_text(json.dumps({"restored": False}), encoding="utf-8")
                win.switch_page(0)
                win._refresh_local_state()
                self.assertTrue(win._gpt_restore_pending)
                self.assertEqual(win.badge_lock_step3.objectName(), "StepBadgeDanger")
                self.assertIn("원복 필요", win.badge_lock_step3.text())
                self.assertTrue(win.lbl_device_warn.isHidden())
                win.switch_page(3)
                self.assertFalse(win.lbl_device_warn.isHidden())
                self.assertIn("3단계", win.lbl_device_warn.text())

                # PostLockGuideDialog stays locked until TB371FC ADB or EDL 9008 connects
                dlg_cfg = ToolConfig(dry_run=False)
                dlg = PostLockGuideDialog(dlg_cfg, win, auto_poll=False)
                self.assertFalse(dlg._unlocked_to_close)
                self.assertFalse(dlg.btn_proceed.isEnabled())
                dlg.reject()
                self.assertFalse(dlg._unlocked_to_close)
                dlg._on_probed(DeviceSnapshot(mode="fastboot", serial="SER1", is_tb371fc=True), [])
                self.assertFalse(dlg._unlocked_to_close)
                dlg._on_probed(DeviceSnapshot(mode="adb", serial="SER1", model="TB371FC", is_tb371fc=True), [])
                self.assertTrue(dlg._unlocked_to_close)
                self.assertTrue(dlg.btn_proceed.isEnabled())
                dlg.close()

                # Simulate Lock Step 3 done (restored=True) -> banner clears + green Step 3 badge
                (sdir / "relock_state.json").write_text(json.dumps({"restored": True}), encoding="utf-8")
                win._refresh_local_state()
                self.assertFalse(win._gpt_restore_pending)
                self.assertEqual(win.badge_lock_step3.objectName(), "StepBadgeGreen")
                self.assertTrue(win.lbl_device_warn.isHidden())
                win.switch_page(0)

                # Verify uniform stack & terminal height across ALL 5 tabs, and vertical resize grows ONLY terminal
                win.show()
                app.processEvents()
                stack_h_ref = win.stack.height()
                term_h_ref = win.terminal_panel.height()
                for idx, title in enumerate(win.PAGE_TITLES):
                    win.switch_page(idx)
                    app.processEvents()
                    self.assertEqual(win.stack.currentIndex(), idx)
                    self.assertEqual(win.lbl_hero.text(), title)
                    self.assertEqual(win.stack.height(), stack_h_ref)
                    self.assertEqual(win.terminal_panel.height(), term_h_ref)

                win.resize(win.width(), win.height() + 180)
                app.processEvents()
                self.assertEqual(win.stack.height(), stack_h_ref)
                self.assertGreaterEqual(win.terminal_panel.height(), term_h_ref + 150)

                # Verify dynamic device card colors & Lock 준비 stock status banner
                win._render_device(DeviceSnapshot(mode="disconnected"), [])
                self.assertEqual(win.card_device.objectName(), "DevCardOff")
                self.assertEqual(win.lbl_stock_status.objectName(), "BannerWarn")
                win._render_device(DeviceSnapshot(mode="adb_unready", adb_state="unauthorized", serial="X"), [])
                self.assertEqual(win.card_device.objectName(), "DevCardWarn")
                win._render_device(DeviceSnapshot(mode="usb_unready", usb_name="Lenovo USB"), [])
                self.assertEqual(win.card_device.objectName(), "DevCardWarn")
                win._render_device(
                    DeviceSnapshot(mode="adb", serial="X", model="TB371FC", verity_mode="disabled", is_tb371fc=True),
                    [],
                )
                self.assertEqual(win.card_device.objectName(), "DevCardReady")
                self.assertEqual(win.lbl_stock_status.objectName(), "BannerDanger")
                win._render_device(
                    DeviceSnapshot(mode="edl", edl_name="QUSB_BULK_CID:0412_SN:A1B2C3D4", is_tb371fc=True),
                    [{"port": "", "name": "QUSB_BULK_CID:0412_SN:A1B2C3D4", "device_id": "VID_05C6&PID_9008"}],
                )
                self.assertEqual(win.card_device.objectName(), "DevCardReady")
                self.assertEqual(win.lbl_ov_edl_port.text(), "EDL 9008: 감지됨 (USB)")
                win._render_device(
                    DeviceSnapshot(
                        mode="adb",
                        serial="SER999",
                        model="TB371FC",
                        slot_suffix="_a",
                        verity_mode="enforcing",
                        is_tb371fc=True,
                    ),
                    [],
                )
                self.assertEqual(win.card_device.objectName(), "DevCardReady")
                self.assertEqual(win.lbl_stock_status.objectName(), "BannerSuccess")
                self.assertIn("시리얼: SER999\n", win.lbl_ov_dev_detail.text())
                self.assertTrue(win.btn_unlock_fb.text().startswith("1. "))
                self.assertTrue(win.btn_unlock_execute.text().startswith("2. "))
                self.assertTrue(win.btn_lock_fbr.text().startswith("1. "))
                self.assertTrue(win.btn_lock_verify.text().startswith("2. "))
                win.close()


if __name__ == "__main__":
    unittest.main()
