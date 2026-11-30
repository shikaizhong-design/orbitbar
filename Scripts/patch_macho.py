#!/usr/bin/env python3
"""Append an idempotent LC_LOAD_WEAK_DYLIB command into a 64-bit Mach-O (thin or universal)."""

import os
import shutil
import struct
import sys
import tempfile

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
FAT_CIGAM = 0xBEBAFECA
LC_LOAD_DYLIB = 0xC
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_SEGMENT_64 = 0x19


def _read_cstr(buf: bytes | bytearray, start: int, end: int) -> bytes:
    nul = buf.find(b"\x00", start, end)
    return bytes(buf[start : (nul if nul != -1 else end)])


def patch_slice(data: bytearray, slice_offset: int, dylib_install_name: bytes) -> bool:
    if slice_offset < 0 or slice_offset + 32 > len(data):
        raise RuntimeError(f"Mach-O slice header out of bounds at {slice_offset}")
    magic, _cpu, _sub, _ft, ncmds, sizeofcmds, _flags, _res = struct.unpack_from(
        "<IIIIIIII", data, slice_offset
    )
    if magic != MH_MAGIC_64:
        raise RuntimeError(f"Unsupported Mach-O slice magic at {slice_offset}: {hex(magic)}")

    header_end = slice_offset + 32 + sizeofcmds
    if header_end > len(data):
        raise RuntimeError(f"Mach-O load commands exceed file length ({header_end} > {len(data)})")

    cursor = slice_offset + 32
    min_section_offset: int | None = None
    for _ in range(ncmds):
        if cursor + 8 > header_end:
            raise RuntimeError(f"Truncated Mach-O load command at {cursor}")
        cmd, cmdsize = struct.unpack_from("<II", data, cursor)
        if cmdsize < 8 or cursor + cmdsize > header_end:
            raise RuntimeError(f"Invalid Mach-O load command size {cmdsize} at {cursor}")

        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB) and cmdsize >= 24:
            name_off = struct.unpack_from("<I", data, cursor + 8)[0]
            if 24 <= name_off < cmdsize:
                existing = _read_cstr(data, cursor + name_off, cursor + cmdsize)
                if existing == dylib_install_name:
                    return False
        elif cmd == LC_SEGMENT_64 and cmdsize >= 72:
            nsects = struct.unpack_from("<I", data, cursor + 64)[0]
            sec_cursor = cursor + 72
            for _ in range(nsects):
                if sec_cursor + 80 > cursor + cmdsize:
                    raise RuntimeError(f"Truncated section_64 in LC_SEGMENT_64 at {sec_cursor}")
                sec_offset = struct.unpack_from("<I", data, sec_cursor + 48)[0]
                if sec_offset > 0 and (min_section_offset is None or sec_offset < min_section_offset):
                    min_section_offset = sec_offset
                sec_cursor += 80

        cursor += cmdsize

    raw_name = dylib_install_name + b"\x00"
    pad = (8 - (len(raw_name) % 8)) % 8
    padded_name = raw_name + b"\x00" * pad
    cmdsize = 24 + len(padded_name)

    if header_end + cmdsize > len(data):
        raise RuntimeError(
            f"Not enough file space after Mach-O header at offset {header_end} (need {cmdsize} bytes)"
        )
    if min_section_offset is not None and header_end + cmdsize > slice_offset + min_section_offset:
        raise RuntimeError(
            f"Not enough header padding before first section at {slice_offset + min_section_offset} "
            f"(header_end={header_end}, need={cmdsize})"
        )
    if any(b != 0 for b in data[header_end : header_end + cmdsize]):
        raise RuntimeError(
            f"Not enough zero header padding at offset {header_end} (need {cmdsize} bytes)"
        )

    lc = (
        struct.pack("<IIIIII", LC_LOAD_WEAK_DYLIB, cmdsize, 24, 2, 0x00010000, 0x00010000)
        + padded_name
    )
    data[header_end : header_end + cmdsize] = lc
    struct.pack_into("<II", data, slice_offset + 16, ncmds + 1, sizeofcmds + cmdsize)
    return True


def _write_atomic(bin_path: str, data: bytearray) -> None:
    parent = os.path.dirname(os.path.abspath(bin_path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".patch_macho_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(bin_path, tmp_path)
        os.replace(tmp_path, bin_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def main() -> int:
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} <macho-binary> <@rpath/Name.dylib>", file=sys.stderr)
        return 2

    bin_path = sys.argv[1]
    dylib_name = sys.argv[2].encode("utf-8")

    with open(bin_path, "rb") as f:
        data = bytearray(f.read())

    if len(data) < 32:
        raise RuntimeError(f"File too small to be a Mach-O binary ({len(data)} bytes)")

    magic_be = struct.unpack_from(">I", data, 0)[0]
    magic_le = struct.unpack_from("<I", data, 0)[0]

    patched = 0
    if magic_le == MH_MAGIC_64:
        if patch_slice(data, 0, dylib_name):
            patched += 1
    elif magic_be == FAT_MAGIC or magic_le == FAT_CIGAM:
        nfat = struct.unpack_from(">I", data, 4)[0]
        if 8 + nfat * 20 > len(data):
            raise RuntimeError("Truncated universal Mach-O fat header")
        for i in range(nfat):
            _cpu, _sub, offset, _size, _align = struct.unpack_from(">IIIII", data, 8 + i * 20)
            if patch_slice(data, offset, dylib_name):
                patched += 1
    else:
        raise RuntimeError(f"Unsupported binary format (magic {hex(magic_le)})")

    if patched > 0:
        _write_atomic(bin_path, data)
        print(f"Injected LC_LOAD_WEAK_DYLIB ({dylib_name.decode()}) into {patched} slice(s).")
    else:
        print(f"Already linked with {dylib_name.decode()}; no change needed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
