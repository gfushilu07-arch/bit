"""Check format-specific metadata without needing foreign compiler installations."""
from pathlib import Path
import platform
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import inspect_binary as binary


class Inspect(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.program = Path(work.name) / "sample.exe"

    def test_pe(self):
        image = bytearray(1024)
        image[:2] = b"MZ"
        struct.pack_into("<I", image, 60, 64)
        struct.pack_into("<4sHH12xHH", image, 64, b"PE\0\0", 0x8664, 1, 240, 2)
        opt = 88
        struct.pack_into("<H", image, opt, 0x20b)
        struct.pack_into("<I", image, opt + 16, 0x1100)
        struct.pack_into("<IIIII", image, opt + 108, 16, 0x1000, 40, 0x1040, 40)
        struct.pack_into("<II", image, opt + 160, 0x10A0, 28)
        struct.pack_into("<III", image, opt + 240 + 12, 0x1000, 512, 512)
        struct.pack_into("<III", image, 512 + 20, 2, 0, 0x1030)
        struct.pack_into("<II", image, 512 + 48, 0x1100, 0)
        struct.pack_into("<I", image, 512 + 64 + 12, 0x1080)
        struct.pack_into("<8s", image, 512 + 128, b"app.dll")
        struct.pack_into("<I", image, 512 + 160 + 12, 2)
        self.program.write_bytes(image)
        self.program.with_name("app.dll").write_bytes(b"dependency")
        self.assertEqual(binary.inspect_file(self.program, "windows-x64"),
                         dict(entry=0x1100, imports=[], external={"app.dll": 10},
                              exports=1, symbols=0, format="PE", debug=True))
        with self.assertRaises(ValueError):
            binary.inspect_file(self.program, "linux-x64")
        struct.pack_into("<I", image, opt + 16, 0)
        self.program.write_bytes(image)
        with self.assertRaisesRegex(ValueError, "entry point"):
            binary.inspect_file(self.program, "windows-x64")

    def test_elf(self):
        self.program.write_bytes(b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x03\0\x3e" + bytes(45))
        output = ["Entry point address: 0x500\n (NEEDED) Shared library: [libc.so.6]\n"
                  " (NEEDED) Shared library: [custom.so]\n [30] .debug_info PROGBITS",
                  "Symbol table '.symtab' contains 14 entries:", "0000000000000500 T run"]
        with patch.object(binary, "tool", side_effect=output), \
                patch.object(binary, "dependencies", return_value={"/private/custom.so": 30}):
            self.assertEqual(binary.inspect_file(self.program, "linux-x64"),
                             dict(entry=0x500, imports=["libc.so.6"], external={"custom.so": 30},
                                  exports=1, symbols=14, format="ELF", debug=True))
        for section in (".debug_line", ".zdebug_line", ".gnu_debuglink", ".gnu_debugaltlink"):
            with patch.object(binary, "tool", side_effect=[output[0].replace(".debug_info", section), *output[1:]]):
                self.assertTrue(binary.elf(self.program)["debug"])

    @unittest.skipUnless(sys.platform in ("darwin", "linux") and Path("/usr/bin/cc").exists(),
                         "requires cc and native binary utilities")
    def test_local_strip(self):
        mac = sys.platform == "darwin"
        target = ("macos-arm64" if platform.machine() == "arm64" else "macos-x64") if mac else "linux-x64"
        source = self.program.with_suffix(".c")
        source.write_text("int main(void) { return 0; }\n")
        flags = ["-arch", platform.machine()] if mac else []
        subprocess.run(["/usr/bin/cc", *flags, "-g", source, "-o", self.program], check=True, timeout=30)
        before = binary.inspect_file(self.program, target)
        subprocess.run(["/usr/bin/strip", "-x" if mac else "-s", self.program], check=True, timeout=30)
        after = binary.inspect_file(self.program, target)
        self.assertTrue(before["debug"])
        self.assertFalse(after["debug"])
        self.assertGreater(before["symbols"], after["symbols"])
        for key in ("entry", "imports", "external", "exports"):
            self.assertEqual(before[key], after[key])


if __name__ == "__main__":
    unittest.main()
