"""Offline tests for the minimal release boundary, without a compiler or downloads."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT / "scripts"), str(ROOT / "test"), *sys.path]):
    import minimal_inventory as inventory
    import package_release as release

VERSION = "snapshot-949caaa"
TARGETS = ("linux-x64", "windows-x64")


class StageTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.full = self.root / "full"
        self.out = self.root / "minimal"
        self.files = {
            "bit", "goose", "LICENSE", "licenses/libuv/LICENSE", "licenses/tinycc/COPYING",
            "licenses/tinycc/RELICENSING", "pkg/gfx/LICENSE", "pkg/physics/LICENSE",
            "licenses/gfx/SDL/LICENSE.txt", "licenses/gfx/nuklear/LICENSE", "licenses/physics/box3d/LICENSE",
            "stdlib/sample.goose", "tcclib/include/stddef.h", "tcclib/libtcc1.a", "tcclib/runmain.o",
            "tcclib/async/backend.json", "tcclib/async/LICENSE-libuv", "tcclib/async/link-cc.rsp",
            "tcclib/async/link-msvc.rsp", "tcclib/async/sunbit-io.a",
            *(f"tcclib/goose/include/{h}.h" for h in ("math", "stdint", "stdlib", "string")),
        }
        for name in self.files | {"stdlib/local.cache", "pkg/gfx/gfx.goose"}:
            path = self.full / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        (self.full / "bit").chmod(0o755)

    def stage(self):
        # Substitute only the Git index. Exercise the argument parser and real file operations.
        index = {"stdlib": [Path("stdlib/sample.goose")],
                 "third_party/tinycc/include": [Path("third_party/tinycc/include/stddef.h")]}
        argv = ["package_release.py", "--minimal-from", str(self.full), "--out", str(self.out)]
        with patch.object(release, "tracked", lambda p: index[Path(p).as_posix()]), \
                patch.object(sys, "argv", argv), redirect_stdout(StringIO()):
            release.main()

    def rejected(self, reason):
        with self.assertRaisesRegex(SystemExit, reason):
            self.stage()
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob(".sunbit-stage-*")))

    def test_offline_subset_preserves_notices_and_excludes_local_files(self):
        self.stage()
        expected = {name.replace("pkg/", "licenses/"): name.encode() for name in self.files - {"goose"}}
        expected["README.md"] = (ROOT / "bench/toolchain_size/results/minimal-949caaa.md").read_bytes()
        actual = {p.relative_to(self.out).as_posix(): p.read_bytes()
                  for p in self.out.rglob("*") if p.is_file()}
        self.assertEqual(expected, actual)
        self.assertTrue((self.full / "pkg/gfx/LICENSE").is_file())

    def test_current_release_uses_its_own_guide(self):
        (self.full / "docs").mkdir()
        guide = self.full / "docs/minimal.md"
        guide.write_bytes((ROOT / "docs/minimal.md").read_bytes())
        self.stage()
        self.assertEqual(guide.read_bytes(), (self.out / "README.md").read_bytes())
        self.assertIn(b"Hello, bit lang!", (self.out / "README.md").read_bytes())

    def test_package_notices_required_even_without_sources(self):
        (self.full / "pkg").rename(self.root / "removed")
        self.rejected("missing or invalid minimal component")

    def test_absent_native_input(self):
        (self.full / "tcclib/async/sunbit-io.a").unlink()
        self.rejected("missing or invalid minimal component")

    def test_dependency_notice_required(self):
        (self.full / "licenses/gfx/SDL/LICENSE.txt").unlink()
        self.rejected("missing or invalid minimal component")

    @unittest.skipIf(os.name == "nt", "Windows does not preserve Unix mode bits")
    def test_non_executable_driver(self):
        (self.full / "bit").chmod(0o644)
        self.rejected("not executable")

    def test_linked_parent_directory(self):
        headers = self.full / "tcclib/include"
        external = headers.rename(self.root / "external")
        try:
            headers.symlink_to(external, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"directory symlinks unavailable: {error}")
        self.rejected("missing or invalid minimal component")

    def test_existing_output_is_preserved(self):
        self.out.mkdir()
        marker = self.out / "existing"
        marker.write_bytes(b"previous release")
        with self.assertRaisesRegex(SystemExit, "new directory"):
            self.stage()
        self.assertEqual(marker.read_bytes(), b"previous release")

    def test_nested_output_not_created(self):
        self.out = self.full / "nested/minimal"
        self.rejected("outside the full installation")
        self.assertFalse(self.out.parent.exists())


class InventoryTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_manifest_matches_selected_archives_exactly(self):
        rows = []
        for target in TARGETS:
            archive = self.root / inventory.minimal_name(VERSION, target)
            archive.write_bytes(target.encode())
            rows.append(f"{sha256(target.encode()).hexdigest()}  {archive.name}\n")
        manifest = self.root / "SHA256SUMS"
        manifest.write_bytes("".join(reversed(rows)).encode())
        inventory.check_manifest(self.root, VERSION, TARGETS)
        for invalid in (rows[:1], rows + rows[:1], rows + ["extra\n"], [rows[0], rows[0]]):
            with self.subTest(rows=invalid), self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                manifest.write_bytes("".join(invalid).encode())
                inventory.check_manifest(self.root, VERSION, TARGETS)
        manifest.write_bytes("".join(rows).encode())
        archive.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            inventory.check_manifest(self.root, VERSION, TARGETS)

    def check(self, target, entries, executable=True):
        archive = self.root / inventory.minimal_name(VERSION, target)
        prefix = f"sunbit-minimal-{VERSION}-{target}/"
        if target == "windows-x64":
            with zipfile.ZipFile(archive, "w") as dest:
                for name, data in entries:
                    dest.writestr(prefix + name, data)
        else:
            with tarfile.open(archive, "w:gz") as dest:
                for name, data in entries:
                    info = tarfile.TarInfo(prefix + name)
                    info.mode = 0o755 if executable and name == "bit" else 0o644
                    info.size = len(data)
                    dest.addfile(info, BytesIO(data))
        expected = {"LICENSE": sha256(b"notice").digest(), "stdlib/a": sha256(b"source").digest()}
        if target == "linux-x64":
            expected["bit"] = sha256(self.elf).digest()
        with patch.object(inventory, "expected_files", return_value=expected):
            return inventory.check_minimal(archive, self.root / "full", VERSION, target)

    # Minimal ELF64 header, little-endian x86-64 executable. Never run it.
    elf = b"\x7fELF\x02\x01\x01".ljust(16, b"\0") + b"\x02\x00\x3e\x00" + bytes(44)

    def test_tar_driver_permissions_and_format(self):
        with self.assertRaisesRegex(ValueError, "missing owner execute permission"):
            self.check("linux-x64", [("bit", self.elf)], executable=False)
        with self.assertRaisesRegex(ValueError, "expected a linux-x64 executable"):
            self.check("linux-x64", [("bit", b"invalid")])

    def test_tar_and_zip_members(self):
        for target in TARGETS:
            files = [("LICENSE", b"notice"), ("stdlib/a", b"source")]
            if target == "linux-x64":
                files.insert(0, ("bit", self.elf))
            with self.subTest(target=target):
                self.assertEqual(self.check(target, files), len(files))
            for entries, error in [
                (files[:-1], "missing"),
                (files[:-1] + [("stdlib/a", b"edited")], "content differs"),
                (files[:-1] + [("stdlib/a", b"")], "unexpected or empty"),
                (files + [("../extra", b"extra")], "unexpected or empty"),
            ]:
                with self.subTest(target=target, error=error), self.assertRaisesRegex(ValueError, error):
                    self.check(target, entries)

    def test_duplicate_tar_entry(self):
        with self.assertRaisesRegex(ValueError, "duplicate member"):
            self.check("linux-x64", [("LICENSE", b"notice")] * 2)


if __name__ == "__main__":
    unittest.main()
