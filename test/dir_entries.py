"""Verify complete directory names, types, ordering and failure on the host filesystem."""
import argparse
import errno
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent / "runtime/fixtures/dir_entries.goose"


def fixtures(work):
    empty = work / "empty"
    empty.mkdir()
    mixed = work / "mixed"
    mixed.mkdir()
    (mixed / "directory").mkdir()
    entries = {b"directory": b"d"}
    for name in ("spaced name", "omega-中文", "Z"):
        (mixed / name).write_bytes(b"payload")
        entries[name.encode()] = b"f"
    link = mixed / "alias"
    cases = [(empty, 0, b""), (mixed / "Z", 1, b""), (work / "missing", 1, b"")]
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link, mixed / "directory"],
                       check=True, capture_output=True)
        # NTFS can contain UTF-16 with an unpaired surrogate. Even a valid
        # sibling must not reach the callback when conversion fails.
        invalid = work / "invalid spelling"
        invalid.mkdir()
        (invalid / "a").write_bytes(b"payload")
        try:
            (invalid / chr(0xd800)).write_bytes(b"payload")
        except OSError as exc:
            if exc.winerror not in (123, 1113):  # the filesystem refused the name
                raise
        else:
            cases.append((invalid, 1, b""))
    else:
        link.symlink_to("directory")
        (mixed / "dangling").symlink_to("absent")
        entries[b"dangling"] = b"l"
        os.mkfifo(mixed / "pipe")
        entries[b"pipe"] = b"o"
        (mixed / "a\\b").write_bytes(b"payload")
        entries[b"a\\b"] = b"f"
        raw = b"byte-\xff"
        try:
            with open(os.fsencode(mixed) + b"/" + raw, "wb") as out:
                out.write(b"payload")
        except OSError as exc:
            if sys.platform != "darwin" or exc.errno not in (errno.EINVAL, errno.EILSEQ):
                raise
        else:
            entries[raw] = b"f"
        for name, leaves in (("single", ["a\nb"]), ("separate", ["a", "b"])):
            root = work / name
            root.mkdir()
            for leaf in leaves:
                (root / leaf).write_bytes(b"payload")
            cases.append((root, 0, b"".join(b"f" + leaf.encode() + b"\0" for leaf in leaves)))
    entries[b"alias"] = b"l"
    cases.append((mixed, 0, b"".join(entries[n] + n + b"\0" for n in sorted(entries))))
    return cases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    bit = ap.parse_args().exe.resolve()
    with TemporaryDirectory(prefix="sunbit dir entries ") as tmp:
        work = Path(tmp)
        cases = fixtures(work)
        env = dict(os.environ, SUNBIT_HOME=str(work / "cache"))
        for level in ("-O0", "-O2"):
            native = work / ("scan.exe" if os.name == "nt" else "scan")
            subprocess.run([bit, "build", level, SOURCE, "-o", native], check=True, env=env, cwd=work)
            for cmd in ([native], [bit, "run", level, SOURCE, "--"]):
                for path, code, expected in cases:
                    p = subprocess.run([*cmd, path, os.name], cwd=work, capture_output=True, env=env, timeout=30)
                    if (p.returncode, p.stdout, p.stderr) != (code, expected, b""):
                        raise AssertionError((cmd, path, p.returncode, p.stdout, p.stderr, expected))
            print(f"{level} directory names, kinds, nested scans and failures passed on JIT and native")


if __name__ == "__main__":
    main()
