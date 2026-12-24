"""Compare an empty-cache SDK build with host compilation, including fallback."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def check(bit, root, required):
    cc = "/usr/bin/cc"
    marker = b"using bundled runtime "
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(CCACHE_DISABLE="1", NO_COLOR="1")
    for key in ("CPATH", "C_INCLUDE_PATH", "MACOSX_DEPLOYMENT_TARGET"):
        env.pop(key, None)
    source = root / "sample.goose"
    source.write_text('fn main() { print(42); }\n', encoding="ascii")

    def build(name, cache, *flags, driver=cc, cwd=root, **settings):
        out = root / name
        child = dict(env, SUNBIT_HOME=str(root / cache), **settings)
        cmd = [bit, "build", "--cc", driver, "-v", *flags, "-o", out, cwd / source.name]
        result = subprocess.run(cmd, cwd=cwd, env=child, capture_output=True, timeout=90)
        trace = result.stdout + result.stderr
        if result.returncode or b"goose_runtime.o" not in trace:
            raise AssertionError((cmd, trace))
        if "--dry-run" not in flags:
            reply = subprocess.run([out], capture_output=True, check=True, timeout=20)
            assert (reply.stdout, reply.stderr) == (b"42\n", b""), reply
        return trace

    def obj(cache):
        path, = (root / cache / "build/runtime").glob("*/*/goose_runtime.o")
        return path

    dry = build("dry", "preview", "--dry-run")
    assert marker not in dry and b" -c " in dry and not (root / "preview/build/runtime").exists()
    # Two first builds have separate program locks but one runtime lock.
    with ThreadPoolExecutor(2) as pool:
        fast = pool.submit(build, "fast", "ordinary", "--profile", "dev-fast")
        normal = build("normal", "ordinary")
        both = normal + fast.result()
    bundled = marker in both
    if required and not bundled:
        raise AssertionError(both)
    assert both.count(marker) == int(bundled)
    assert both.count(b" -c ") == int(not bundled), both
    runtime = obj("ordinary")
    stamp = runtime.stat().st_mtime_ns
    warm = build("warm", "ordinary")
    assert marker not in warm and b"goose_runtime.c" not in warm
    assert stamp == runtime.stat().st_mtime_ns
    # Even a forwarding alias has its own toolchain identity. Compare actual
    # object bytes with the same command run by the unaccelerated builder.
    alias = root / "cc"
    alias.symlink_to(cc)
    custom = build("custom", "alias", driver=alias)
    assert marker not in custom and b" -c " in custom
    assert runtime.read_bytes() == obj("alias").read_bytes()
    # Alter the system-header inputs, leaving driver, arch and flags alone.
    headers = root / "headers"
    headers.mkdir()
    (headers / "stdint.h").write_text(
        '#define BUNDLE_TEST_HEADER 1\n#include_next <stdint.h>\n', encoding="ascii")
    changed = build("changed", "ordinary", CPATH=str(headers))
    assert marker not in changed and b" -c " in changed
    second = root / "second"
    second.mkdir()
    (second / source.name).write_bytes(source.read_bytes())
    (second / "include").symlink_to(headers, target_is_directory=True)
    build("relative", "ordinary", CPATH="include")
    relative = build("relative2", "ordinary", cwd=second, CPATH="include")
    assert marker not in relative and b" -c " in relative
    if sys.platform == "darwin":
        target = build("target", "ordinary", MACOSX_DEPLOYMENT_TARGET="13.3")
        assert b" -c " in target or marker in target
        assert b"built for newer" not in target, target
    restored = build("restored", "ordinary")
    assert runtime.stat().st_mtime_ns == stamp
    assert os.fsencode(runtime) in restored and b"goose_runtime.c" not in restored
    debug = build("debug", "diagnostic", "--debug")
    assert marker not in debug and b" -O0 -g -c " in debug
    small = build("small", "size", "--profile", "small")
    if sys.platform == "darwin":
        assert (marker in small) == bundled
    else:
        assert marker not in small and b" -Os " in small and b" -c " in small
    print("runtime verified:", "bundled" if bundled else "host-compiled", "and fallback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--require-bundled", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="bit runtime ") as work:
        check(args.exe.resolve(), Path(work), args.require_bundled)
