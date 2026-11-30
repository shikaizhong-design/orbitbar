import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent.parent / "Scripts" / "patch_macho.py"
sys.path.insert(0, str(SCRIPT.parent))
import patch_macho  # noqa: E402


def make_thin_macho(padding: int = 128, first_section_offset: int | None = None) -> bytearray:
    """Build a minimal valid 64-bit Mach-O binary with one LC_SEGMENT_64 and trailing zero padding."""
    # section_64 = 80 bytes; offset field is at +48
    sec = bytearray(80)
    if first_section_offset is not None:
        struct.pack_into("<I", sec, 48, first_section_offset)
    # segment_command_64 = 72 bytes + 1 section_64 = 152 bytes
    seg = bytearray(72)
    struct.pack_into("<II", seg, 0, patch_macho.LC_SEGMENT_64, 72 + len(sec))
    struct.pack_into("<I", seg, 64, 1)  # nsects = 1
    cmds = seg + sec
    sizeofcmds = len(cmds)

    hdr = struct.pack(
        "<IIIIIIII",
        patch_macho.MH_MAGIC_64,
        0x0100000C,  # CPU_TYPE_ARM64
        0,
        2,  # MH_EXECUTE
        1,  # ncmds
        sizeofcmds,
        0,
        0,
    )
    return bytearray(hdr + cmds + b"\x00" * padding)


class PatchMachoTests(unittest.TestCase):
    def test_inject_is_idempotent_and_preserves_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            bin_path = Path(td) / "HostApp"
            bin_path.write_bytes(make_thin_macho(padding=128, first_section_offset=32 + 152 + 128))
            bin_path.chmod(0o755)

            r1 = subprocess.run([sys.executable, str(SCRIPT), str(bin_path), "@rpath/OrbitBar.dylib"], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("Injected", r1.stdout)
            self.assertEqual(stat.S_IMODE(bin_path.stat().st_mode), 0o755)

            size_after = bin_path.stat().st_size
            r2 = subprocess.run([sys.executable, str(SCRIPT), str(bin_path), "@rpath/OrbitBar.dylib"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("Already linked", r2.stdout)
            self.assertEqual(bin_path.stat().st_size, size_after)

    def test_refuses_when_padding_hits_first_section_offset(self):
        data = make_thin_macho(padding=128, first_section_offset=32 + 152 + 8)
        orig_len = len(data)
        with self.assertRaises(RuntimeError) as ctx:
            patch_macho.patch_slice(data, 0, b"@rpath/OrbitBar.dylib")
        self.assertIn("first section", str(ctx.exception))
        self.assertEqual(len(data), orig_len)

    def test_refuses_when_file_too_short_without_extending(self):
        data = make_thin_macho(padding=8, first_section_offset=None)
        orig_len = len(data)
        with self.assertRaises(RuntimeError):
            patch_macho.patch_slice(data, 0, b"@rpath/OrbitBar.dylib")
        self.assertEqual(len(data), orig_len)

    def test_universal_fat_binary(self):
        s1 = make_thin_macho(padding=128, first_section_offset=32 + 152 + 128)
        s2 = make_thin_macho(padding=128, first_section_offset=32 + 152 + 128)
        fat_hdr_size = 8 + 2 * 20
        off1 = 4096
        off2 = off1 + len(s1)
        fat = bytearray(off1)
        struct.pack_into(">II", fat, 0, patch_macho.FAT_MAGIC, 2)
        struct.pack_into(">IIIII", fat, 8, 0x0100000C, 0, off1, len(s1), 12)
        struct.pack_into(">IIIII", fat, 28, 0x01000007, 3, off2, len(s2), 12)
        self.assertGreaterEqual(off1, fat_hdr_size)
        blob = fat + s1 + s2

        with tempfile.TemporaryDirectory() as td:
            bin_path = Path(td) / "UniversalHost"
            bin_path.write_bytes(blob)
            r = subprocess.run([sys.executable, str(SCRIPT), str(bin_path), "@rpath/OrbitBar.dylib"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("2 slice(s)", r.stdout)
            self.assertEqual(bin_path.stat().st_size, len(blob))


if __name__ == "__main__":
    unittest.main()
