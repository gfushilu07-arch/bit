"""Reject incomplete or mismatched symbol files at the native build handoff."""
from pathlib import Path
from struct import unpack_from
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolchain as tc

MARKER = "sunbit_debug_build_0123456789abcdef01234567"


def check(root, cc):
    probe = root / ("probe" + tc.EXE_SUFFIX)
    ok, log = cc.compile(HERE / "debug_symbols.cpp", probe, cpp=True)
    if not ok:
        raise AssertionError(log)
    program = root / ("test-program" + tc.EXE_SUFFIX)
    src = root / "test.c"
    src.write_text(f'const char {MARKER}[] = "fixture";\nint main(void) {{ return 0; }}\n')
    flags = ["/Zi", f"/Fd:{root / 'obj.pdb'}"] if tc.IS_WINDOWS else ["-g"]
    ok, log = cc.compile(src, program, opt=0, extra=flags)
    if not ok:
        raise AssertionError(log)
    image = program.read_bytes()
    symbols = b""
    if tc.IS_WINDOWS:
        symbols = program.with_suffix(".pdb").read_bytes()
    elif tc.IS_MACOS:
        symbols = (root / "test-program.dSYM/Contents/Resources/DWARF/test-program").read_bytes()

    def expect(case, exe=image, debug=symbols, marker=MARKER, code=1):
        (root / "image").write_bytes(exe)
        (root / "symbols").write_bytes(debug)
        proc = subprocess.run([probe, marker], cwd=root, timeout=15)
        if proc.returncode != code:
            raise AssertionError((case, proc.returncode, code))

    expect("linked pair", code=0)
    expect("cut program", exe=image[:48])
    expect("wrong build", marker=MARKER + "x")
    if symbols:
        expect("cut symbols", debug=symbols[:96])
    if tc.IS_WINDOWS:
        path = str(program.with_suffix(".pdb")).encode()
        i = image.index(path)
        expect("another directory", exe=image[:i] + b"X" + image[i + 1:])
        # Preserve the PDB Info stream and corrupt only the DBI stream.
        block, _, _, _, _, index = unpack_from("<6I", symbols, 32)
        base = block * unpack_from("<I", symbols, block * index)[0]
        count, *lengths = unpack_from("<4I", symbols, base)
        blocks = sum((n + block - 1) // block for n in lengths if n != 0xffffffff)
        offset = 4 * (1 + count + blocks)
        page = unpack_from("<I", symbols, block * index + 4 * (offset // block))[0]
        dbi = block * unpack_from("<I", symbols, block * page + offset % block)[0]
        for case, at, data in [("missing DBI", dbi, bytes(64)), ("wrong age", dbi + 8, bytes(4)),
                               ("missing symbol stream", dbi + 20, b"\xff\xff")]:
            expect(case, debug=symbols[:at] + data + symbols[at + len(data):])


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp).resolve(), tc.test_cc("native"))
    print("Sunbit native symbol identity checks passed")
