"""Strict UFS 4KB GPT parsing, CRC32 verification, and rawdump -> proinfo patching."""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SECTOR_SIZE = 4096
PRIMARY_GPT_SECTORS = 6
BACKUP_GPT_SECTORS = 5
PROINFO_OFFSET_BYTES = 0x19000  # 102400 bytes -> sector 25
MIN_PROINFO_SECTORS = (PROINFO_OFFSET_BYTES // SECTOR_SIZE) + 1  # 26 sectors


@dataclass
class GptEntry:
    index: int
    name: str
    start_lba: int
    end_lba: int
    attrs: int
    type_guid: str
    unique_guid: str

    @property
    def sectors(self) -> int:
        return self.end_lba - self.start_lba + 1

    @property
    def size_bytes(self) -> int:
        return self.sectors * SECTOR_SIZE


def _format_guid(raw: bytes) -> str:
    d1, d2, d3 = struct.unpack_from("<IHH", raw, 0)
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{raw[8:10].hex()}-{raw[10:16].hex()}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_gpt_header(buf: bytes, hdr_off: int) -> dict:
    hdr = buf[hdr_off : hdr_off + 92]
    if len(hdr) < 92:
        raise ValueError(f"GPT header truncated at offset {hdr_off}")

    (
        sig,
        rev,
        hsz,
        hcrc,
        _rsv,
        cur_lba,
        bak_lba,
        first_lba,
        last_lba,
    ) = struct.unpack_from("<8sIIIIQQQQ", hdr, 0)
    part_lba, num_entries, entry_sz, arr_crc = struct.unpack_from("<QIII", hdr, 72)

    if sig != b"EFI PART":
        raise ValueError(f"Invalid GPT signature at offset {hdr_off}: {sig!r}")
    if hsz != 92 or entry_sz != 128:
        raise ValueError(f"Unexpected GPT header/entry size: hsz={hsz}, entry_sz={entry_sz}")

    hdr_zero = bytearray(hdr)
    hdr_zero[16:20] = b"\x00\x00\x00\x00"
    calc_hcrc = zlib.crc32(hdr_zero) & 0xFFFFFFFF
    if calc_hcrc != hcrc:
        raise ValueError(
            f"GPT HeaderCRC32 mismatch at offset {hdr_off}: "
            f"stored=0x{hcrc:08x}, calc=0x{calc_hcrc:08x}"
        )

    return {
        "sig": sig.decode("ascii"),
        "rev": rev,
        "hsz": hsz,
        "hcrc": hcrc,
        "cur_lba": cur_lba,
        "bak_lba": bak_lba,
        "first_lba": first_lba,
        "last_lba": last_lba,
        "part_lba": part_lba,
        "num_entries": num_entries,
        "entry_sz": entry_sz,
        "arr_crc": arr_crc,
    }


def parse_primary_gpt_entries(main_buf: bytes) -> tuple[dict, list[GptEntry]]:
    if len(main_buf) != PRIMARY_GPT_SECTORS * SECTOR_SIZE:
        raise ValueError(
            f"Primary GPT must be {PRIMARY_GPT_SECTORS * SECTOR_SIZE} bytes, got {len(main_buf)}"
        )
    hdr = parse_gpt_header(main_buf, SECTOR_SIZE)
    ent_len = hdr["num_entries"] * hdr["entry_sz"]
    arr_crc = zlib.crc32(main_buf[2 * SECTOR_SIZE : 2 * SECTOR_SIZE + ent_len]) & 0xFFFFFFFF
    if arr_crc != hdr["arr_crc"]:
        raise ValueError(
            f"Primary PartitionEntryArrayCRC32 mismatch: "
            f"stored=0x{hdr['arr_crc']:08x}, calc=0x{arr_crc:08x}"
        )

    entries: list[GptEntry] = []
    for i in range(hdr["num_entries"]):
        off = 2 * SECTOR_SIZE + i * hdr["entry_sz"]
        ent = main_buf[off : off + hdr["entry_sz"]]
        if ent[:16] == b"\x00" * 16:
            continue
        s_lba, e_lba, attrs = struct.unpack_from("<QQQ", ent, 32)
        name = ent[56:128].decode("utf-16le").rstrip("\x00")
        entries.append(
            GptEntry(
                index=i,
                name=name,
                start_lba=s_lba,
                end_lba=e_lba,
                attrs=attrs,
                type_guid=_format_guid(ent[0:16]),
                unique_guid=_format_guid(ent[16:32]),
            )
        )
    return hdr, entries


def validate_gpt_pair(main_buf: bytes, bak_buf: bytes) -> tuple[dict, dict, list[GptEntry]]:
    m_hdr, entries = parse_primary_gpt_entries(main_buf)
    if len(bak_buf) != BACKUP_GPT_SECTORS * SECTOR_SIZE:
        raise ValueError(
            f"Backup GPT must be {BACKUP_GPT_SECTORS * SECTOR_SIZE} bytes, got {len(bak_buf)}"
        )
    b_hdr = parse_gpt_header(bak_buf, 4 * SECTOR_SIZE)
    b_ent_len = b_hdr["num_entries"] * b_hdr["entry_sz"]
    b_arr_crc = zlib.crc32(bak_buf[0:b_ent_len]) & 0xFFFFFFFF

    if b_arr_crc != b_hdr["arr_crc"]:
        raise ValueError(
            f"Backup PartitionEntryArrayCRC32 mismatch: "
            f"stored=0x{b_hdr['arr_crc']:08x}, calc=0x{b_arr_crc:08x}"
        )
    if m_hdr["arr_crc"] != b_hdr["arr_crc"]:
        raise ValueError(
            f"Primary/Backup PartitionEntryArrayCRC32 mismatch: "
            f"primary=0x{m_hdr['arr_crc']:08x}, backup=0x{b_hdr['arr_crc']:08x}"
        )
    if m_hdr["bak_lba"] != b_hdr["cur_lba"]:
        raise ValueError(
            f"Primary bak_lba ({m_hdr['bak_lba']}) != Backup cur_lba ({b_hdr['cur_lba']})"
        )
    return m_hdr, b_hdr, entries


def patch_lun0_gpt_for_proinfo(
    orig_main_path: Path,
    orig_bak_path: Path,
    out_main_path: Path,
    out_bak_path: Path,
    *,
    source_partition: str = "rawdump",
    target_partition: str = "proinfo",
) -> dict:
    orig_main = orig_main_path.read_bytes()
    orig_bak = orig_bak_path.read_bytes()
    m_hdr, b_hdr, entries = validate_gpt_pair(orig_main, orig_bak)

    names = {e.name for e in entries}
    if target_partition in names:
        raise ValueError(f"GPT already contains a '{target_partition}' partition")

    src = next((e for e in entries if e.name == source_partition), None)
    if src is None:
        raise ValueError(f"Source partition '{source_partition}' not found in LUN 0 GPT")
    if src.sectors < MIN_PROINFO_SECTORS:
        raise ValueError(
            f"Partition '{source_partition}' has {src.sectors} sectors "
            f"(need >= {MIN_PROINFO_SECTORS} for 0x19000 offset)"
        )

    idx = src.index
    new_name_bytes = target_partition.encode("utf-16le").ljust(72, b"\x00")
    old_name_bytes = source_partition.encode("utf-16le").ljust(72, b"\x00")

    def _apply(
        orig: bytes, hdr_off: int, ent_off: int, num_entries: int, entry_sz: int
    ) -> tuple[bytes, int, int]:
        buf = bytearray(orig)
        e_off = ent_off + idx * entry_sz
        cur = bytes(buf[e_off + 56 : e_off + 128]).decode("utf-16le").rstrip("\x00")
        if cur != source_partition:
            raise ValueError(f"Entry[{idx}] mismatch: expected '{source_partition}', got '{cur}'")
        buf[e_off + 56 : e_off + 128] = new_name_bytes

        arr_crc = zlib.crc32(buf[ent_off : ent_off + num_entries * entry_sz]) & 0xFFFFFFFF
        struct.pack_into("<I", buf, hdr_off + 88, arr_crc)
        struct.pack_into("<I", buf, hdr_off + 16, 0)
        hdr_crc = zlib.crc32(buf[hdr_off : hdr_off + 92]) & 0xFFFFFFFF
        struct.pack_into("<I", buf, hdr_off + 16, hdr_crc)
        return bytes(buf), arr_crc, hdr_crc

    new_main, m_acrc, m_hcrc = _apply(
        orig_main, SECTOR_SIZE, 2 * SECTOR_SIZE, m_hdr["num_entries"], m_hdr["entry_sz"]
    )
    new_bak, b_acrc, b_hcrc = _apply(
        orig_bak, 4 * SECTOR_SIZE, 0, b_hdr["num_entries"], b_hdr["entry_sz"]
    )

    # Independent verification pass
    _, _, patched_entries = validate_gpt_pair(new_main, new_bak)
    if not any(e.index == idx and e.name == target_partition for e in patched_entries):
        raise AssertionError("Post-patch validation did not find target partition")

    expected_name_diffs = sum(1 for a, b in zip(old_name_bytes, new_name_bytes) if a != b)
    max_diffs = expected_name_diffs + 8  # name bytes + 4B arr_crc + 4B hdr_crc
    m_diffs = [i for i in range(len(new_main)) if new_main[i] != orig_main[i]]
    b_diffs = [i for i in range(len(new_bak)) if new_bak[i] != orig_bak[i]]
    if len(m_diffs) > max_diffs or len(b_diffs) > max_diffs:
        raise AssertionError(
            f"Unexpected diff count: primary={len(m_diffs)}, backup={len(b_diffs)}, max={max_diffs}"
        )

    out_main_path.parent.mkdir(parents=True, exist_ok=True)
    out_bak_path.parent.mkdir(parents=True, exist_ok=True)
    out_main_path.write_bytes(new_main)
    out_bak_path.write_bytes(new_bak)

    return {
        "entry_index": idx,
        "source_partition": source_partition,
        "target_partition": target_partition,
        "start_lba": src.start_lba,
        "end_lba": src.end_lba,
        "sectors": src.sectors,
        "backup_start_lba": b_hdr["part_lba"],
        "array_crc": f"0x{m_acrc:08x}",
        "primary_hdr_crc": f"0x{m_hcrc:08x}",
        "backup_hdr_crc": f"0x{b_hcrc:08x}",
        "primary_diff_bytes": len(m_diffs),
        "backup_diff_bytes": len(b_diffs),
        "out_main_sha256": sha256_bytes(new_main),
        "out_bak_sha256": sha256_bytes(new_bak),
    }
