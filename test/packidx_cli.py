"""Exercise the Sunbit pack-index reader against Git and rebuild a pinned copy offline."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer

from release_target import RELEASE_TARGETS, check_release_target

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
APP = EXAMPLES / "packidx"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def run(cmd, *, cwd, env, data=b"", code=0):
    p = subprocess.run(cmd, cwd=cwd, env=env, input=data, capture_output=True, timeout=120)
    assert p.returncode == code, (cmd, p.returncode, p.stdout, p.stderr)
    return p


def make_index(root, algorithm, env):
    repo = root / algorithm
    repo.mkdir()

    def git(*args, data=b""):
        return run(["git", *args], cwd=repo, env=env, data=data).stdout

    git("init", "-q", f"--object-format={algorithm}")
    ids = [git("hash-object", "-w", "--stdin", data=f"record {i}\n".encode()).strip() for i in range(24)]
    # Force wide offsets even for this tiny pack so both table layouts are exercised.
    threshold = "2,0" if algorithm == "sha256" else "2"
    pack = git("pack-objects", f"--index-version={threshold}", "sample", data=b"\n".join(ids) + b"\n")
    idx = repo / f"sample-{pack.decode().strip()}.idx"
    rows = git("show-index", f"--object-format={algorithm}", data=idx.read_bytes()).splitlines()
    expected = {row.split()[1].decode(): row.split()[0] for row in rows}
    assert set(expected) == {oid.decode() for oid in ids}
    return idx, expected


def exercises(root, env, programs, indexes):
    def expect(args, code, output, error=b"", *, data=b""):
        for command in programs:
            p = run([*command, *args], cwd=root, env=env, code=code, data=data)
            assert p.stdout == output and p.stderr == error, (command, args, p.stdout, p.stderr)

    for idx, entries in indexes:
        ids = list(reversed(entries))
        expect([idx, *(oid.upper() for oid in ids)], 0, b"".join(entries[oid] + b"\n" for oid in ids))
        expect([idx, "0" * len(ids[0]), ids[0]], 1, b"-\n" + entries[ids[0]] + b"\n")
        batch = [idx, "--stdin", "sha1" if len(ids[0]) == 40 else "sha256"]
        oid = ids[0].upper().encode()
        hit = entries[ids[0]] + b"\n"
        expect(batch, 0, b"")
        expect(batch, 0, hit * 2, data=oid + b"\r\n" + oid)
        expect(batch, 1, b"-\n" + hit, data=b"0" * len(oid) + b"\n" + oid)
        expect(batch, 2, hit, b"packidx: stdin:2: wrong object ID length\n", data=oid + b"\n\n")
        expect(batch, 2, b"", b"packidx: stdin:1: wrong object ID length\n", data=oid + b"x" * 100000 + b"\n")
        expect(batch, 2, b"", b"packidx: stdin:1: invalid hexadecimal object ID\n", data=b"z" * len(oid))
    idx, entries = indexes[0]
    oid = next(iter(entries))
    # A client can submit the next query after receiving the first answer,
    # with stdin still open. Bound the wait if a future reader waits for EOF.
    for command in programs:
        with subprocess.Popen([*command, idx, "--stdin", "sha1"], cwd=root, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            timeout = Timer(60, proc.kill)
            timeout.start()
            try:
                proc.stdin.write(oid.encode() + b"\n")
                proc.stdin.flush()
                assert proc.stdout.readline() == entries[oid] + b"\n"
                out, err = proc.communicate(b"0" * 40 + b"\n")
                assert (proc.returncode, out, err) == (1, b"-\n", b""), (command, proc.returncode, out, err)
            finally:
                timeout.cancel()
    usage = b"usage: packidx INDEX OBJECT_ID [OBJECT_ID ...]\n       packidx INDEX --stdin sha1|sha256\n"
    for args in ([idx, "--stdin"], [idx, "--stdin", "sha512"], [idx, "--stdin", "sha1", oid]):
        expect(args, 2, b"", usage)
    expect([idx, "--stdin", "sha256"], 2, b"", b"packidx: invalid v2 pack index for this object ID width\n")
    expect([idx, oid, "z" * 40], 2, b"", b"packidx: invalid hexadecimal object ID\n")
    expect([idx, oid, "0" * 64], 2, b"", b"packidx: object IDs must have the same length\n")
    expect(["absent.idx", oid], 2, b"", b"packidx: cannot read absent.idx\n")

    # One record, first bucket, with a 64-bit offset beyond the 32-bit range.
    fanout = struct.pack(">256I", *([1] * 256))
    header = bytes.fromhex("ff744f6300000002")
    tables = header + fanout + bytes(20 + 4)
    wide = tables + struct.pack(">IQ", 0x80000000, 0x100000007) + bytes(40)
    sample = root / "structural.idx"
    sample.write_bytes(wide)
    expect([sample, "0" * 40], 0, b"4294967303\n")
    sample.write_bytes(header + bytes(1024 + 40))
    expect([sample, "0" * 40], 1, b"-\n")
    # Bad version, truncation, decreasing fanout, names out of order, invalid
    # large-offset reference, or an unreferenced extra slot.
    invalid = [b"", wide[:7] + b"\x01" + wide[8:], wide[:-1],
               wide[:12] + bytes(4) + wide[16:],
               tables + struct.pack(">I", 0x80000001) + wide[-48:],
               tables + bytes(4) + wide[-48:]]
    raw = idx.read_bytes()
    first = 8 + 256 * 4
    invalid.append(raw[:first] + raw[first + 20:first + 40] + raw[first:first + 20] + raw[first + 40:])
    # Two names in the same bucket. Wide references must enumerate their
    # slots in name order, even when all slots are in range and accounted for.
    pair = header + struct.pack(">256I", *([2] * 256)) + bytes(39) + b"\x01" + bytes(8)
    trailer = struct.pack(">QQ", 0x8000000000000000, 0xffffffffffffffff) + bytes(40)
    sample.write_bytes(pair + struct.pack(">II", 0x80000000, 0x80000001) + trailer)
    expect([sample, "0" * 40, "0" * 39 + "1"], 0, b"9223372036854775808\n18446744073709551615\n")
    for a, b in ((1, 0), (0, 0)):
        invalid.append(pair + struct.pack(">II", 0x80000000 | a, 0x80000000 | b) + trailer)
    for content in invalid:
        sample.write_bytes(content)
        expect([sample, "0" * 40], 2, b"", b"packidx: invalid v2 pack index for this object ID width\n")


def check(exe, root, env, indexes):
    src = APP / "main.goose"
    run([exe, "check", "--offline", src], cwd=root, env=env)

    # Publish the unmodified reader plus a test-only module that identifies
    # each revision at runtime. The project pins the full commit.
    origin = root / "package source"
    shutil.copytree(APP / "packindex", origin)

    def git(*args):
        return run(["git", "-c", "user.name=Sunbit test", "-c", "user.email=test@example.invalid",
                    *args], cwd=origin, env=env).stdout.decode().strip()

    git("init", "-q", "--object-format=sha1")
    marker = origin / "revision.goose"
    marker.write_text("namespace packindex;\nfn revision() -> i64 { 1 }\n", encoding="utf-8")
    git("add", "packindex.goose", "revision.goose")
    git("commit", "-qm", "Pack index reader")
    rev = git("rev-parse", "HEAD")
    uri = origin.as_uri()
    local_import = 'import packindex from "./packindex";'
    source = src.read_text(encoding="utf-8")
    assert source.count(local_import) == 1
    pinned = root / "main.goose"
    pinned.write_text(source.replace(local_import, f'import packindex from "{uri}@{rev}";'), encoding="utf-8")
    cold = run([exe, "check", "--offline", pinned], cwd=root, env=env, code=1)
    assert b"is not fetched" in cold.stderr, cold.stderr
    run([exe, "fetch", pinned], cwd=root, env=env)

    # Upgrade the test package's revision module. Fetching the first
    # revision must not satisfy an offline request for the second revision.
    marker.write_text("namespace packindex;\nfn revision() -> i64 { 2 }\n", encoding="utf-8")
    git("add", "revision.goose")
    git("commit", "-qm", "Update the revision module")
    rev2 = git("rev-parse", "HEAD")
    upgraded = root / "upgraded.goose"
    upgraded.write_text(source.replace(local_import, f'import packindex from "{uri}@{rev2}";\n'
                                       'import packindex.revision;'), encoding="utf-8")
    cold = run([exe, "check", "--offline", upgraded], cwd=root, env=env, code=1)
    assert b"is not fetched" in cold.stderr and rev2.encode() in cold.stderr, cold.stderr
    run([exe, "fetch", upgraded], cwd=root, env=env)
    origin.rename(root / "detached origin")
    idx, entries = indexes[0]
    oid = next(iter(entries))
    updated = run([exe, "run", "--offline", upgraded, "--", idx, oid], cwd=root, env=env)
    assert updated.stdout == entries[oid] + b"\n" and not updated.stderr, updated
    native = root / ("packidx" + EXE_SUFFIX)
    run([exe, "build", "--offline", "-o", native, pinned], cwd=root, env=env)
    exercises(root, env, [[exe, "run", "--offline", pinned, "--"], [native]], indexes)

    # The companion project's toolchain and stdlib also suffice offline.
    logq = root / ("logq" + EXE_SUFFIX)
    run([exe, "build", "--offline", "-o", logq, EXAMPLES / "logq" / "main.goose"], cwd=root, env=env)
    p = run([logq, "--level", "error", "--count"], cwd=root, env=env, data=b'{"level":"error"}\n')
    assert p.stdout == b"1\n" and not p.stderr, p

    # A transitive request for a different ref must warn and run the root's
    # chosen revision in either direction, with the origin still unavailable.
    for chosen, other, expected in ((rev, rev2, b"1\n"), (rev2, rev, b"2\n")):
        (root / "consumer.goose").write_text(f'import packindex from "{uri}@{other}";\n', encoding="utf-8")
        probe = root / "probe.goose"
        probe.write_text(f'import packindex from "{uri}@{chosen}";\nimport packindex.revision;\n'
                         'import consumer;\nfn main() { print(packindex::revision()); }\n', encoding="utf-8")
        conflict = run([exe, "run", "--offline", probe], cwd=root, env=env)
        assert conflict.stdout == expected, conflict
        assert other.encode() in conflict.stderr and f"declares at {chosen}".encode() in conflict.stderr, conflict


def check_release(package, target, root, env, indexes):
    exe = package / ("bit" + EXE_SUFFIX)
    check_release_target(exe, target)
    # Rebuild using the path dependency exactly as it ships, outside both
    # the checkout and the unpacked toolchain, with a fresh offline cache.
    project = root / "copied sources"
    shutil.copytree(package / "examples" / "packidx", project)
    src = project / "main.goose"
    run([exe, "check", "--offline", src], cwd=root, env=env)
    exercises(root, env, [[exe, "run", "--offline", src, "--"]], indexes)
    rebuilt = project / ("rebuilt-packidx" + EXE_SUFFIX)
    run([exe, "build", "--offline", "-O2", "-o", rebuilt, src], cwd=root, env=env)
    shipped = package / "examples" / "packidx"
    snapshot = (shipped / "bit.lock").read_bytes()
    locked = root / ("locked-packidx" + EXE_SUFFIX)
    run([exe, "build", "--locked", "--offline", "-O2", "-o", locked], cwd=shipped, env=env)
    assert (shipped / "bit.lock").read_bytes() == snapshot
    deployed = root / "standalone"
    deployed.mkdir()
    runtime_env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    runtime_env["PATH"] = ""
    for binary in (rebuilt, locked, package / ("packidx" + EXE_SUFFIX)):
        standalone = deployed / binary.name
        shutil.copy2(binary, standalone)
        check_release_target(standalone, target)
        exercises(deployed, runtime_env, [[standalone]], indexes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--exe", type=Path, help="test a source checkout and pinned Git packages")
    mode.add_argument("--release", type=Path, help="test only the packidx sources and binaries in this unpacked toolchain")
    parser.add_argument("--release-platform", choices=RELEASE_TARGETS)
    args = parser.parse_args()
    if bool(args.release) != bool(args.release_platform):
        parser.error("--release and --release-platform must be used together")
    with TemporaryDirectory(prefix="sunbit packidx ") as tmp:
        root = Path(tmp).resolve()
        # Only the disposable repos may receive objects, refs or index writes,
        # including Git subprocesses launched by the compiler during fetch.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.pop("SUNBIT_CACHE_DIR", None)
        env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="file",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        indexes = [make_index(root, algorithm, env) for algorithm in ("sha1", "sha256")]
        if args.release:
            env.pop("GOOSE_STDLIB", None)
            env.pop("GOOSE_TCCLIB", None)
            check_release(args.release.resolve(), args.release_platform, root, env, indexes)
            print(f"packidx passed unpacked JIT, offline rebuild and standalone checks for {args.release_platform}")
        else:
            check(args.exe.resolve(), root, env, indexes)
            print("packidx passed Git format, CLI and offline package checks")


if __name__ == "__main__":
    main()
