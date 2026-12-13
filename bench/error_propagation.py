"""Compare filecopy and blobput on a single POSIX host with a single bit binary."""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from coroutine_counter.frame_sizes import frame_sizes

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import toolchain

# Count requests in the generated translation unit, including its runtime.
# External libraries, address-space reservations and stack writes are separate.
TRACE = """\
#include <stdio.h>
#include <stdlib.h>
#define malloc(n) (fputs("@heap@", stderr), malloc(n))
#define calloc(n,s) (fputs("@heap@", stderr), calloc(n,s))
#define realloc(p,n) (fputs("@heap@", stderr), realloc(p,n))
#define aligned_alloc(a,n) (fputs("@heap@", stderr), aligned_alloc(a,n))
"""


def measure(bit, clang, package, opt, tmp):
    check = subprocess.run([bit, "check", opt, "--locked", "--offline", "--project",
                            package / "bit.project", "--stacks"], text=True,
                           stderr=subprocess.STDOUT, stdout=subprocess.PIPE, check=True)
    regions = re.search(r"main program: .*? = (\d+) regions", check.stdout)[1]
    src = package / "main.goose"
    c = tmp / "program.c"
    output = tmp / "app"
    if package.name == "filecopy":
        if opt == "-O0":
            print("copy frame (bytes)", frame_sizes(bit, clang, src, c)[0][2])
        libs = toolchain.async_driver_link(bit, toolchain.test_cc())
        success = ["input", "out"]
        failure = success  # exclusive create against the existing target
        diagnostic = b"already exists"
    else:
        libs = ["-lm", "-pthread"]
        if sys.platform.startswith("linux"):
            libs.append("-ldl")
        # Standalone C emission uses source-relative imports.
        for f in (src, package / "sqlite/sqlite.goose", package / "sqlite/sqlite.build"):
            shutil.copyfile(f, tmp / f.name)
        src = tmp / "main.goose"
        success = ["db", "first", "input", "second", "--null"]
        failure = ["db", "third", "input", "first", "--null"]
        diagnostic = b"SQLite 19"
    header = tmp / "trace.h"
    header.write_text(TRACE)
    subprocess.run([bit, opt, "--standalone", "-o", c, src], check=True)
    subprocess.run([clang, opt, "-std=gnu11", "-include", header, c, "-o", output, *libs], check=True)
    (tmp / "input").write_bytes(bytes(range(256)) * 17)
    counts = []
    for code, argv in enumerate((success, failure)):
        p = subprocess.run([output, *argv], cwd=tmp, capture_output=True, timeout=30)
        err = p.stderr.replace(b"@heap@", b"")
        if p.returncode != code or (diagnostic not in err if code else err):
            raise RuntimeError((p.args, p.returncode, err))
        counts.append(p.stderr.count(b"@heap@"))
    print(package.name, opt, "regions", regions, "heap requests (success, failure)", *counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bit", type=Path)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--examples", type=Path, default=ROOT / "examples")
    args = parser.parse_args()
    for name in ("filecopy", "blobput"):
        for opt in ("-O0", "-O2"):
            with TemporaryDirectory() as directory:
                measure(args.bit.resolve(), args.clang, args.examples.resolve() / name, opt, Path(directory))


if __name__ == "__main__":
    main()
