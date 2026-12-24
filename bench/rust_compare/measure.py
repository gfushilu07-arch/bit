"""SUNB-151. Build matched offline programs and record a paired, local comparison."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from runner import ROOT, REQUESTS, PAYLOAD, WINDOWS, countd_contract, logq_contract, require, timed
from release_target import check_release_target, standalone_environment
sys.path.insert(0, str(ROOT / "bench/app_size"))
from inspect_binary import inspect_file
sys.path.insert(0, str(ROOT / "bench/edit_build"))
import workloads

HERE = Path(__file__).resolve().parent
TOOLS = ("bit", "rust")
APPS = ("logq", "countd")
PROFILES = ("release", "dev", "small")
LOCKED = ["--locked", "--offline"]
CC = "msvc" if WINDOWS else "/usr/bin/cc"
EXE = ".exe" if WINDOWS else ""
INFO = b'{"level":"info","msg":"0123456789"}\n'
WARN = INFO.replace(b"info", b"warn")
RECORDS = (INFO * 999 + WARN) * 100
LINES = 100_000
DIAGNOSTIC = b"missing_bit_rust_151"
BIT_OPTIONS = {"dev": ["--profile", "dev-fast"], "release": [], "small": ["--profile", "small"]}
RUST_OPTIONS = {"dev": [], "release": ["--release"], "small": ["--profile", "small"]}
TARGET = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}[platform.system()] + (
    "-arm64" if platform.machine().lower() in ("arm64", "aarch64") else "-x64")


def environment(home):
    ignored = ("SUNBIT_", "GOOSE_", "DYLD_", "LD_", "CARGO_PROFILE_", "CARGO_TARGET_")
    excluded = {"CL", "_CL_", "LINK", "_LINK_", "RUSTFLAGS", "RUSTC", "CARGO_ENCODED_RUSTFLAGS",
                "CARGO_BUILD_TARGET", "CARGO_INCREMENTAL", "RUSTC_WORKSPACE_WRAPPER"}
    env = {k: v for k, v in os.environ.items() if not k.startswith(ignored) and k not in excluded}
    env.update(SUNBIT_HOME=str(home), GOOSE_HOME=str(home), CCACHE_DISABLE="1", RUSTC_WRAPPER="",
               RUSTC_WORKSPACE_WRAPPER="", CARGO_NET_OFFLINE="true", CARGO_TERM_COLOR="never",
               RUSTUP_AUTO_INSTALL="0", NO_COLOR="1", GIT_ALLOW_PROTOCOL="")
    if WINDOWS:
        env["RUSTFLAGS"] = "-C target-feature=+crt-static"
    return env


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_bytes(path):
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def sources():
    files = [HERE / p for p in ("Cargo.toml", "Cargo.lock", "query_test.goose", "measure.py", "runner.py")]
    for app in APPS:
        files += [HERE / app / "Cargo.toml", *sorted((HERE / app / "src").glob("*.rs"))]
        files += [ROOT / "examples" / app / p for p in ("bit.lock", "bit.project", "main.goose")]
    files += [ROOT / "examples/logq" / p for p in ("query.goose", "input.goose")]
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in files}


def metadata(bit, work):
    require(not sys.flags.optimize, "tests require Python assertions")
    check_release_target(bit, TARGET)
    env = environment(work / "info")
    def read(*args):
        return subprocess.check_output(args, cwd=work, env=env, timeout=60).decode().strip()
    cc = json.loads(read(bit, "toolchain", "--json", "--cc", CC))["cc"]
    rust = read("rustc", "-vV")
    sysroot = Path(read("rustc", "--print", "sysroot"))
    rustc = sysroot / "bin" / ("rustc" + EXE)
    require(rustc.is_file(), "use a rustup toolchain")
    check_release_target(rustc, TARGET)
    # A CMake development build is not an SDK. Do not count an entire checkout.
    root = bit.parent
    sdk = (root / "stdlib/os.goose").is_file() and (root / "tcclib").is_dir()
    build = read(bit, "version")
    try:
        revision = read("git", "-C", ROOT, "rev-parse", "HEAD") if (ROOT / ".git").exists() else None
    except (FileNotFoundError, subprocess.CalledProcessError):
        revision = None
    host = dict(target=TARGET, system=platform.platform(), machine=platform.machine(), cpu=platform.processor(),
                logical_cpus=os.cpu_count(), python=platform.python_version())
    if sys.platform == "darwin":
        host["cpu"] = read("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
        host["arm_capable"] = read("/usr/sbin/sysctl", "-in", "hw.optional.arm64") == "1"
    elif sys.platform == "linux":
        cpu = re.search(r"^model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text(), re.M)
        host["cpu"] = cpu[1] if cpu else host["cpu"]
    return dict(format=1, host=host, revision=revision, files=sources(),
                at=datetime.now(timezone.utc).isoformat(), rows=[], artifacts=[], checks={},
                bit=dict(version=build, compiler_sha256=digest(bit), cc={k: cc[k] for k in ("name", "style", "version")},
                         installed_bytes=tree_bytes(root) if sdk else None),
                rust=dict(version=rust, cargo=read("cargo", "-V"), compiler_sha256=digest(rustc),
                          installed_bytes=tree_bytes(sysroot), flags=env.get("RUSTFLAGS", "")),
                inputs=dict(records_sha256=workloads.sha(RECORDS), lines=LINES,
                            payload_sha256=workloads.sha(PAYLOAD), requests=REQUESTS,
                            tiny_sha256=workloads.sha(workloads.RECORDS.encode())))


def prepare(work):
    rust = work / "rust"
    rust.mkdir()
    for file in ("Cargo.toml", "Cargo.lock"):
        shutil.copy2(HERE / file, rust / file)
    for app in APPS:
        shutil.copytree(HERE / app, rust / app, ignore=shutil.ignore_patterns("target"))
        b = work / "bit" / app
        b.mkdir(parents=True)
        for p in (ROOT / "examples" / app).iterdir():
            if p.suffix == ".goose" or p.name in ("bit.project", "bit.lock"):
                shutil.copy2(p, b / p.name)
    tests = work / "bit/logq/tests"
    tests.mkdir()
    shutil.copy2(HERE / "query_test.goose", tests)
    (work / "tiny.jsonl").write_bytes(workloads.RECORDS.encode())
    (work / "logs.jsonl").write_bytes(RECORDS)


class Project:
    def __init__(self, tool, app, work, bit, profile):
        self.tool, self.app, self.bit, self.profile = tool, app, bit, profile
        self.cwd = work / tool / app
        self.cache = work / f"cache-{app}-{profile}-{tool}"
        self.env = environment(self.cache)
        self.env["CARGO_TARGET_DIR"] = str(self.cache)
        self.exe = self.cwd / (app + EXE) if tool == "bit" else (
            self.cache / ("debug" if profile == "dev" else profile) / (app + EXE))
        self.lock = self.cwd / "bit.lock" if tool == "bit" else self.cwd.parent / "Cargo.lock"
        self.original = digest(self.lock)
        self.work = work
        self.lang = "goose" if tool == "bit" else "rs"

    def command(self, action, extra=()):
        if self.tool == "bit":
            return [self.bit, action, *LOCKED, *extra]
        return ["cargo", action, *LOCKED, "--package", self.app, *extra]

    def record(self, data, case, pair, action, profile=None):
        require(digest(self.lock) == self.original, f"{self.tool} lock changed")
        data.update(tool=self.tool, app=self.app, profile=profile or self.profile,
                    case=case, pair=pair, action=action)
        return data

    def build(self, case, pair):
        if self.tool == "bit":
            command = self.command("build", [*BIT_OPTIONS[self.profile], "--cc", CC, "-v", "-o", self.exe])
        else:
            command = self.command("build", [*RUST_OPTIONS[self.profile], "--message-format=json"])
        stats, out, err, _ = timed(command, self.cwd, self.env)
        if self.tool == "bit":
            # Keep runtime-object reuse distinct from reusing a whole executable.
            trace = out + err
            require(b"main.c" in trace and b"goose_runtime." in trace, trace[-600:])
            bundled = any(line.startswith(b"using bundled runtime ") for line in trace.splitlines())
            # A preprocessor probe can also mention goose_runtime.c. A bundled
            # object still has to be installed on the first, empty-cache build.
            stats["runtime_bundled"] = bundled
            stats["runtime_fresh"] = not bundled and b"goose_runtime.c" not in trace
            stats["executable_fresh"] = False
        else:
            messages = [json.loads(line) for line in out.splitlines()]
            artifacts = [msg for msg in messages if msg["reason"] == "compiler-artifact"]
            program, = [msg for msg in artifacts if msg["executable"] and msg["target"]["name"] == self.app]
            require(Path(program["executable"]).resolve() == self.exe.resolve(), program["executable"])
            stats["executable_fresh"] = program["fresh"]
            stats["fresh_artifacts"] = sum(msg["fresh"] for msg in artifacts)
            stats["artifacts"] = len(artifacts)
        stats["binary_sha256"] = digest(self.exe)
        return self.record(stats, case, pair, "build")

    def deploy(self):
        info = inspect_file(self.exe, TARGET)
        require(not info["external"], f"unexpected non-system libraries: {info['external']}")
        directory = self.work / "delivery" / self.app / self.profile / self.tool
        directory.mkdir(parents=True)
        native = directory / self.exe.name
        shutil.copy2(self.exe, native)
        require(digest(native) == digest(self.exe), "relocation changed the binary")
        item = dict(app=self.app, tool=self.tool, profile=self.profile, binary_sha256=digest(native),
                    executable_bytes=native.stat().st_size, system=info["imports"],
                    external=info["external"], delivery_bytes=native.stat().st_size + sum(info["external"].values()))
        return native, item

    def run(self, native, case, pair, marker=2):
        before = digest(native)
        if self.app == "countd":
            count = 1 if case == "startup" else REQUESTS
            command = [native, str(count)]
        else:
            count = 0
            if case == "throughput":
                args, expected = ["--level", "warn", "--count", self.work / "logs.jsonl"], b"100\n"
            else:
                args, expected = ["--count", self.work / "tiny.jsonl"], f"{marker}\n".encode()
            command = [native, *args]

        def execute(argv):
            stats, out, err, first = timed(argv, native.parent, standalone_environment(), requests=count)
            if not count:
                require(first and out == expected and not err, (out, err))
                stats["observed"] = int(out)
            stats["first_ns"] = first
            return stats

        stats = execute(command)
        if sys.platform == "linux" and case == "throughput":
            # wait4() can retain this Python interpreter's pre-exec high-water
            # mark. Repeat the same workload under a small native parent and
            # retain its child's peak only. Never mix wrapper time into latency.
            rss = self.work / "maxrss-kib"
            rss.unlink(missing_ok=True)
            execute(["/usr/bin/time", "-f", "%M", "-o", rss, "--", *command])
            stats["wait4_peak_bytes"] = stats["peak_bytes"]
            stats["peak_bytes"] = int(rss.read_text(encoding="ascii").strip()) * 1024
            require(stats["peak_bytes"] > 0, "GNU time returned no peak RSS")
        require(digest(native) == before, "binary changed during execution")
        stats["binary_sha256"] = before
        return self.record(stats, case, pair, "native")

    def edit(self, case, pair, marker):
        main = self.cwd / ("main.goose" if self.tool == "bit" else "src/main.rs")
        query = self.cwd / ("query.goose" if self.tool == "bit" else "src/query.rs")
        if self.tool == "bit":
            old, new = "var matches = 0;", f"var matches = {marker};"
            before, after = "    return 1;\n}", f"    return {marker};\n}}"
        else:
            old, new = "let mut matches = 0_u64;", f"let mut matches = {marker}_u64;"
            before, after = "    Ok(1)\n}", f"    Ok({marker})\n}}"
        if case == "diagnostic":
            new = old.split(" = ")[0] + " = " + DIAGNOSTIC.decode() + "();"
        path, source, dest = (query, before, after) if case == "dependency" else (main, old, new)
        base = (ROOT / "examples/logq" / path.name if self.tool == "bit" else
                HERE / "logq/src" / path.name).read_text(encoding="utf-8")
        require(base.count(source) == 1, f"source edit no longer unique in {path}")
        changed = base.replace(source, dest) if marker is not None else base
        path.write_bytes(changed.encode())
        if case == "diagnostic":
            action = "check"
            command = self.command(action, [] if self.tool == "bit" else ["--quiet"])
            stats, _, err, first = timed(command, self.cwd, self.env, diagnostic=DIAGNOSTIC)
            line = changed[:changed.index(DIAGNOSTIC.decode())].count("\n") + 1
            require(f"main.{self.lang}:{line}:".encode() in err, err)
            stats.update(first_ns=first, line=line)
            return self.record(stats, case, pair, action)
        return path

    def check(self, case, pair):
        stats, _, _, _ = timed(self.command("check"), self.cwd, self.env)
        return self.record(stats, case, pair, "check")

    def test(self, case, pair):
        stats, out, _, _ = timed(self.command("test", ["--json"] if self.tool == "bit" else ["--quiet"]),
                                 self.cwd, self.env)
        if self.tool == "bit":
            require(json.loads(out)["tests"] == [dict(path="tests/query_test.goose", status="passed", exit_code=0)], out)
        else:
            require(b"1 passed; 0 failed; 0 ignored" in out, out)
        stats["passed"] = 1
        return self.record(stats, case, pair, "test", "jit" if self.tool == "bit" else "test")

    def run_source(self, case, pair, marker):
        extra = [] if self.tool == "bit" else ["--quiet"]
        command = self.command("run", [*extra, "--", "--count", self.work / "tiny.jsonl"])
        stats, out, err, first = timed(command, self.cwd, self.env)
        require(first and out == f"{marker}\n".encode() and not err, (out, err))
        stats.update(first_ns=first, observed=int(out))
        return self.record(stats, case, pair, "run", "jit" if self.tool == "bit" else "dev")


def tools(pair):
    return TOOLS if pair % 2 == 0 else TOOLS[::-1]


def measure_edits(projects, rounds, rows):
    # This is a separate copy of logq for "run", so Cargo cannot just reuse
    # the binary from the native build trial (or vice versa).
    dev, source = projects
    for name in TOOLS:
        p, run = dev[name], source[name]
        p.check("warmup", 0)
        p.test("warmup", 0)
        run.run_source("warmup", 0, 2)
    for pair in range(rounds):
        for name in tools(pair):
            p = dev[name]
            rows.append(p.edit("diagnostic", pair, pair))
            p.edit("repair", pair, None)
            rows.append(p.test("repair", pair))
            rows.append(p.check("repair", pair))

    for case, offset in (("leaf", 10000), ("dependency", 30000)):
        for pair in range(rounds):
            marker = offset + pair
            expected = marker + 2 if case == "leaf" else 2 * marker
            for name in tools(pair):
                p, run = dev[name], source[name]
                p.edit(case, pair, marker)
                run.edit(case, pair, marker)
                rows.append(p.check(case, pair))
                rows.append(p.build(case, pair))
                rows.append(p.run(p.exe, case, pair, expected))
                rows.append(run.run_source(case, pair, expected))
        if case == "leaf":
            for name in TOOLS:
                p, run = dev[name], source[name]
                p.edit(case, 0, None)
                run.edit(case, 0, None)
                p.check("warmup", 0)
                p.build("warmup", 0)
                run.run_source("warmup", 0, 2)


def compare(bit, work, rounds):
    data = metadata(bit, work)
    data["rounds"] = rounds
    rows = data["rows"]
    prepare(work)
    # Each profile and app has an independent cache. Retain the OS file cache.
    for number, app in enumerate(APPS):
        for index, profile in enumerate(PROFILES):
            print(f"{app} {profile}", flush=True)
            projects = {k: Project(k, app, work, bit, profile) for k in TOOLS}
            binaries = {}
            for name in tools(number + index):
                p = projects[name]
                rows.append(p.build("cold", 0))
                native, item = p.deploy()
                binaries[name] = native
                data["artifacts"].append(item)
                if profile == "release":
                    if app == "logq":
                        passed = logq_contract(native, native.parent, standalone_environment())
                        data["checks"][name + "_logq"] = passed
                    else:
                        countd_contract(native, native.parent, standalone_environment())
                        data["checks"][name + "_countd"] = ["usage", "STOP 7 3", "STOP 5 0"]
            # Only release has already executed during the contract checks.
            # Prime every relocated binary with the exact startup workload.
            for name in tools(index + number):
                projects[name].run(binaries[name], "startup", 0)
            for pair in range(rounds):
                for name in tools(pair + index + number):
                    p = projects[name]
                    rows.append(p.build("unchanged", pair))
                    # Relocated release binaries have their own checksums. Relinking
                    # unchanged sources may legitimately write different bytes.
                    rows.append(p.run(binaries[name], "startup", pair))
                    rows.append(p.run(binaries[name], "throughput", pair))
            for item in data["artifacts"][-2:]:
                p = projects[item["tool"]]
                item["cache_bytes"] = tree_bytes(p.cache)
            if profile == "dev" and app == "logq":
                dev = projects
    print("logq edits, failure and recovery", flush=True)
    extra = work / "source"
    extra.mkdir()
    prepare(extra)
    source = {name: Project(name, "logq", extra, bit, "dev") for name in TOOLS}
    measure_edits((dev, source), rounds, rows)
    require(sources() == data["files"], "comparison sources changed during run")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    require(1 <= args.rounds <= 1000, "--rounds must be between 1 and 1000")
    require(not args.output.exists(), "output must be a new file")
    with TemporaryDirectory(prefix="bit-rust-") as tmp:
        data = compare(args.bit.resolve(), Path(tmp).resolve(), args.rounds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Wrote {len(data['rows'])} samples to {args.output}")


if __name__ == "__main__":
    main()
