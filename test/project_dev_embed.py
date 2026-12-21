"""Exercise direct and transitive compile-time file inputs without a GPU."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from project_dev import replace, watch


def check(bit, work):
    app = work / "embedded inputs"
    env = dict(os.environ, SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR=str(work / "cache"))
    subprocess.run([bit, "init", app], env=env, check=True, timeout=15)
    entry, data = app / "main.goose", app / "data.bin"
    shader, common = app / "probe.frag", app / "probe_common.glsl"
    glsl = (HERE / "gfx" / shader.name).read_bytes()
    header = (HERE / "gfx" / common.name).read_bytes()
    entry.write_bytes(b'fn main() { print(embed_file("data.bin").len); }\n')
    with watch(bit, env, app) as expect:
        expect(b"data.bin")
        replace(data, b"\0\xff")
        expect()
        replace(data, b"\0\xfe")
        expect()
        data.unlink()
        expect(b"data.bin")
        if os.name == "posix":
            os.mkfifo(data)
            expect(b"regular file")
            replace(data, b"repaired")
            expect()
        replace(entry, b'fn main() { print(embed_shader("probe.frag").len); }\n')
        expect(b"probe.frag")
        if os.name == "posix":
            os.mkfifo(shader)
            expect(b"regular file")
        replace(shader, glsl)
        expect(b"probe_common.glsl")
        replace(common, header)
        expect()
        # Neither the program nor the top-level shader changes. Reusing a
        # cached shader across checks would hide the missing include.
        common.unlink()
        expect(b"probe_common.glsl")
        replace(common, header)
        expect()
        replace(entry, b'fn main() { print(embed_shader("frag", """\n'
                       b'    #include "probe_common.glsl"\n'
                       b'    void main() {}\n    """).len); }\n')
        expect()
        shader.unlink()
        replace(data, b"detached")
        expect(quiet=True)
        common.unlink()
        expect(b"probe_common.glsl")
        if os.name == "posix":
            os.mkfifo(common)
            expect(b"regular file")
        replace(common, header)
        expect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not args.console:
        result = subprocess.run([sys.executable, "-I", __file__, "--exe", args.exe, "--console"],
                                creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True, timeout=150)
        assert result.returncode == 0, (result.stdout, result.stderr)
    else:
        with TemporaryDirectory(prefix="Sunbit dev ") as tmp:
            check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit dev embedded input checks passed")
