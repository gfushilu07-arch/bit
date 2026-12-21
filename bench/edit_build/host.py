"""Host measurements for serial Sunbit edit/build runs on macOS and Linux."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def prepare(work: Path, env: dict):
    """Share a stable cc path between the two isolated toolchain caches."""
    cc = "/usr/bin/cc"
    source = Path(__file__).with_name("trace_cc.c")
    folder = Path(tempfile.mkdtemp(prefix="host-", dir=work)).resolve()
    trace = folder / "calls"
    trace.touch()
    wrapper = folder / "cc"
    child = dict(env, GOOSE_CC=str(wrapper), CCACHE_DISABLE="1", EDIT_BUILD_TRACE=str(trace))
    version = subprocess.check_output([cc, "--version"], env=child, timeout=30, text=True)
    subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", source, "-o", wrapper],
                   env=child, check=True, timeout=60)
    return child, dict(path=cc, version=version.splitlines()[0],
                       trace_sha256=hashlib.sha256(source.read_bytes()).hexdigest())


def collect(env: dict):
    """Consume the completed command's trace, including failed invocations."""
    calls = []
    with Path(env["EDIT_BUILD_TRACE"]).open("r+", encoding="ascii") as stream:
        for line in stream:
            m = re.fullmatch(r"(probe|compile|link|compile_link) ([1-9][0-9]*) ([0-9]+)(?: (-O\w*))?\n", line)
            if not m or int(m[3]) > 255:
                raise ValueError(f"invalid cc trace row {line!r}")
            calls.append(dict(phase=m[1], ns=int(m[2]), code=int(m[3])))
            if m[4]:
                calls[-1]["opt"] = m[4]
        stream.truncate(0)
    return calls


def dependencies(exe: Path):
    """Inspect a freshly built local program. Fail on unresolved library paths."""
    mac = sys.platform == "darwin"
    tool = ["/usr/bin/otool", "-L"] if mac else ["/usr/bin/ldd"]
    system = ("/System/Library", "/usr/lib") if mac else ("/lib", "/lib64", "/usr/lib", "/usr/lib64")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DYLD_", "LD_"))}
    env["LC_ALL"] = "C"
    sizes = {}
    exe = exe.resolve()
    pending = [exe]
    while pending:
        current = pending.pop()
        lines = subprocess.check_output([*tool, current], env=env, text=True, timeout=30).splitlines()
        if not lines:
            raise ValueError(f"no dependency report for {current}")
        for line in (lines[1:] if mac else lines):
            name = line.strip().split(" => ")[-1].rsplit(" (", 1)[0]
            if not mac and name.startswith("linux-vdso.so."):
                continue
            if mac:
                name = name.replace("@executable_path/", str(exe.parent) + "/")
                name = name.replace("@loader_path/", str(current.parent) + "/")
            path = Path(name)
            if not path.is_absolute():
                raise ValueError(f"unresolved dependency for {current}: {line}")
            # macOS system libraries can live only in the dyld shared cache.
            path = path.resolve()
            if any(path.is_relative_to(root) for root in system):
                continue
            if not path.is_file():
                raise ValueError(f"missing dependency: {path}")
            if str(path) not in sizes:
                sizes[str(path)] = path.stat().st_size
                if mac:  # ldd already reports transitive dependencies.
                    pending.append(path)
    return sizes
