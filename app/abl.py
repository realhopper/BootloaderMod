"""ABL (Android Bootloader) binary verifier for TB371FC proinfo relock compatibility."""

from __future__ import annotations

import lzma
import struct
from pathlib import Path


def verify_abl_proinfo_mechanism(abl_path: Path) -> dict:
    """Decompress abl.elf / abl_*.bin and verify the TB371FC proinfo relock check.

    Ensures a future ZUI OTA has not changed or removed the proinfo relock check
    before any GPT modification is written to the device.
    """
    raw = abl_path.read_bytes()
    lzma_off = raw.find(b"\x5d\x00\x00")
    if lzma_off == -1:
        raise ValueError(f"No LZMA stream found inside {abl_path}")

    dec = lzma.LZMADecompressor().decompress(raw[lzma_off:])
    mz = dec.find(b"MZ")
    if mz == -1:
        raise ValueError("Decompressed abl payload has no PE32+ MZ header")
    pe = dec[mz:]

    prc_str = b"Prc device unlocked, don't allow lock\x00"
    proinfo_u16 = "proinfo".encode("utf-16le") + b"\x00\x00"
    lock_menu_str = b"LOCK THE BOOTLOADER\x00"

    prc_off = pe.find(prc_str)
    proinfo_off = pe.find(proinfo_u16)
    lock_menu_off = pe.find(lock_menu_str)

    if prc_off == -1:
        raise ValueError("String 'Prc device unlocked, don't allow lock' NOT found in abl")
    if proinfo_off == -1:
        raise ValueError("UTF-16LE 'proinfo' NOT found in abl (OTA may have altered lock logic)")
    if lock_menu_off == -1:
        raise ValueError("Official 'LOCK THE BOOTLOADER' menu string NOT found in abl")

    e_lfanew = struct.unpack_from("<I", pe, 0x3C)[0]
    opt_sz = struct.unpack_from("<H", pe, e_lfanew + 20)[0]
    sec_off = e_lfanew + 24 + opt_sz
    _, _text_vsize, text_va, text_rsize, text_rptr = struct.unpack_from("<8sIIII", pe, sec_off)

    prc_xrefs: list[int] = []
    proinfo_xrefs: list[int] = []
    regs: dict[int, tuple[int, int]] = {}

    for off in range(text_rptr, text_rptr + text_rsize - 4, 4):
        pc = text_va + (off - text_rptr)
        insn = struct.unpack_from("<I", pe, off)[0]
        if (insn & 0x9F000000) == 0x90000000:  # ADRP
            rd = insn & 0x1F
            imm = (((insn >> 5) & 0x7FFFF) << 2) | ((insn >> 29) & 0x3)
            if imm & (1 << 20):
                imm -= 1 << 21
            regs[rd] = (pc, (pc & ~0xFFF) + (imm << 12))
        elif (insn & 0xFFC00000) == 0x91000000:  # ADD imm12
            rn = (insn >> 5) & 0x1F
            imm12 = (insn >> 10) & 0xFFF
            if rn in regs and pc - regs[rn][0] <= 0x40:
                addr = regs[rn][1] + imm12
                if addr == prc_off:
                    prc_xrefs.append(pc)
                elif addr == proinfo_off:
                    proinfo_xrefs.append(pc)

    has_0x19000 = False
    for x in proinfo_xrefs:
        window = pe[max(text_rptr, x - 0x40) : min(text_rptr + text_rsize, x + 0x20)]
        # mov w1, #0x9000 (0x52920001) + movk w1, #0x1, lsl #16 (0x72a00021)
        if struct.pack("<I", 0x52920001) in window and struct.pack("<I", 0x72A00021) in window:
            has_0x19000 = True
            break

    if not prc_xrefs or not proinfo_xrefs or not has_0x19000:
        raise ValueError(
            f"abl.elf proinfo check pattern mismatch: prc_xrefs={[hex(x) for x in prc_xrefs]}, "
            f"proinfo_xrefs={[hex(x) for x in proinfo_xrefs]}, has_0x19000={has_0x19000}"
        )

    return {
        "abl_path": str(abl_path),
        "pe_size": len(pe),
        "prc_str_va": hex(prc_off),
        "proinfo_u16_va": hex(proinfo_off),
        "prc_xrefs": [hex(x) for x in prc_xrefs],
        "proinfo_xrefs": [hex(x) for x in proinfo_xrefs],
        "proinfo_offset_0x19000_verified": has_0x19000,
        "compatible": True,
    }
