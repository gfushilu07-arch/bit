"""Check rollback identities and cross-runner fixtures before extraction."""
from collections import Counter
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
from unittest.mock import patch
import zipfile

import release_rest
import release_project
from release_applications import check_missing_tls
from projtest_cli import check_report_json
from release_inventory import LogstoreInputs, REGISTRY_FILES, check_io_library, inventory, io_objects
from release_preview import (ACCEPTED, CURRENT_ROLLBACK, finite_countd_source, previous_package,
                             requires_workpool_copy, rollback_asset)
from release_project import archive_name, check_assets, check_registry_report, standalone_name
from release_reliability import check_logstore, require_previous_reader
from release_rest import check_rest, check_workpool, identities, runtime_id
from release_target import RELEASE_TARGETS
from release_vendor import HANDOFF, unpack
from stdlib_contract import changes, fingerprint, public_rows
from user_contract import PROJECTS as USER_PROJECTS


def check_manifest(root):
    # Downloading the fixture beside the archives must neither expand the
    # release inventory nor allow a missing executable to go unnoticed.
    names = [archive_name("test", target) for target in RELEASE_TARGETS]
    names += ["logq-test-" + target + (".exe" if target == "windows-x64" else "")
              for target in RELEASE_TARGETS]
    records = []
    for name in names:
        data = name.encode()
        (root / name).write_bytes(data)
        records.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    manifest = root / "SHA256SUMS"
    manifest.write_bytes("".join(records).encode())
    if list(check_assets(root, "test")) != names:
        raise AssertionError("changed release inventory")
    for target in RELEASE_TARGETS:
        pair = [archive_name("test", target), standalone_name("test", target)]
        selected = [row for row in records if row.split()[1] in pair]
        manifest.write_text("".join(selected), encoding="ascii")
        if list(check_assets(root, "test", local_target=target)) != pair:
            raise AssertionError(f"incorrect local pair for {target}")
        foreign = next(row for row in records if row not in selected)
        for scope, rows, reason in (
            (None, selected, "assets missing"),
            (target, selected[:1], "assets missing"),
            (target, selected + selected[:1], "unexpected or duplicate"),
            (target, selected + [foreign], "unexpected or duplicate"),
            (target, ["0" * 64 + selected[0][64:], selected[1]], "checksum differs"),
        ):
            manifest.write_text("".join(rows), encoding="ascii")
            try:
                check_assets(root, "test", local_target=scope)
            except ValueError as error:
                if reason not in str(error):
                    raise
            else:
                raise AssertionError(f"accepted invalid {scope} manifest: {reason}")
    (root / HANDOFF).write_bytes(b"test fixture")
    extra = f"{hashlib.sha256(b'test fixture').hexdigest()}  {HANDOFF}\n"
    for rows, reason in ((records[:-1], "assets missing"), (records + [extra], "unexpected or duplicate")):
        manifest.write_bytes("".join(rows).encode())
        try:
            check_assets(root, "test")
        except ValueError as error:
            if reason not in str(error):
                raise
        else:
            raise AssertionError("invalid release inventory accepted")


def ar_member(name, body):
    header = b"%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name, 0, 0, 0, b"100644", len(body))
    return header + body + (b"\n" if len(body) % 2 else b"")


def check_programs(root):
    # Keep the directory and filename correct even when a single program
    # targets a different CPU. The outer archive checksum cannot catch that.
    arm = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0)
    x64 = struct.pack("<8I", 0xFEEDFACF, 0x01000007, 3, 2, 0, 0, 0, 0)
    elf = struct.pack("<7s9xHH44x", bytes.fromhex("7f454c46020101"), 3, 62)
    # DOS prefix, PE offset, signature, COFF and PE32+ magic.
    pe = struct.pack("<2s58xI4sH14xHHH", b"MZ", 64, b"PE", 0x8664, 2, 2, 0x20B)
    headers = {"linux-x64": elf, "macos-x64": x64, "macos-arm64": arm, "windows-x64": pe}
    downloads = []

    def programs(header):
        return [("bit", header), ("goose", header), ("logq", header + b"logq"), ("packidx", header)]

    def write(target, entries, *, mode=0o755):
        folder = f"sunbit-test-{target}"
        archive = root / archive_name("test", target)
        if target == "windows-x64":
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
                for name, data in entries:
                    out.writestr(f"{folder}/{name}" + (".exe" if "/" not in name else ""), data)
        else:
            with tarfile.open(archive, "w:gz") as out:
                for name, data in entries:
                    item = tarfile.TarInfo(f"{folder}/{name}")
                    item.mode = mode
                    item.size = len(data)
                    out.addfile(item, io.BytesIO(data))
        return archive

    def verify(require_registry=False, logstore_source=None, rest=False, local_target=None):
        paths = downloads
        if local_target is not None:
            paths = [root / archive_name("test", local_target), root / standalone_name("test", local_target)]
        records = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in paths]
        (root / "SHA256SUMS").write_bytes("".join(records).encode())
        return inventory(root, "test", require_registry=require_registry, logstore_source=logstore_source,
                         require_rest=rest, local_target=local_target)

    for target, header in headers.items():
        logq = root / standalone_name("test", target)
        logq.write_bytes(header + b"logq")
        downloads.extend([write(target, programs(header)), logq])
    summary = verify()
    if any(f"| {target} |" not in summary for target in headers):
        raise AssertionError(f"incomplete release summary: {summary}")
    for target in headers:
        local = verify(local_target=target)
        if "Local" not in local or [t for t in headers if f"| {t} |" in local] != [target]:
            raise AssertionError(f"incorrect local summary: {local}")

    def reject(entries, reason, *, require_registry=False, logstore_source=None, rest=False,
               local_target=None, **kwargs):
        write("macos-arm64", entries, **kwargs)
        try:
            verify(require_registry, logstore_source, rest, local_target)
        except ValueError as error:
            if reason not in str(error):
                raise
        else:
            raise AssertionError(f"accepted invalid archive: {reason}")

    valid = programs(arm)
    # Running the project command directly must still reject incomplete
    # packages before the first invocation of any downloaded executable.
    for target, entries, reason in (
        ("macos-arm64", valid[:-1], "missing programs"),
        ("macos-arm64", valid + [valid[0]], "duplicate"),
        ("macos-arm64", valid[:-1] + [("packidx", x64)], "packidx: expected a macos-arm64"),
        ("windows-x64", [("bit", pe + b"other")] + programs(pe)[1:], "bit and goose differ"),
        ("linux-x64", programs(elf)[:2] + [("logq", elf), ("packidx", elf)], "logq differs"),
    ):
        archive = write(target, entries)
        logq = root / standalone_name("test", target)
        records = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (archive, logq)]
        (root / "SHA256SUMS").write_text("".join(records), encoding="ascii")
        argv = ["release_project.py", "--assets", str(root), "--platform", target, "--version", "test",
                "--local-pair"]
        with patch.object(sys, "argv", argv), patch.object(release_project, "exercise") as exercise:
            try:
                with redirect_stdout(io.StringIO()):
                    release_project.main()
            except ValueError as error:
                if reason not in str(error):
                    raise
            else:
                raise AssertionError(f"project accepted invalid {target} archive: {reason}")
            exercise.assert_not_called()
        write(target, programs(headers[target]))
    for script, extra in (("release_project.py", ["--platform", "macos-arm64"]),
                          ("release_inventory.py", ["macos-arm64"])):
        cli = subprocess.run([sys.executable, Path(__file__).with_name(script), "--assets", root,
                              "--version", "test", "--local", *extra], capture_output=True)
        if cli.returncode != 2 or b"unrecognized arguments: --local" not in cli.stderr:
            raise AssertionError(f"abbreviated rehearsal flag accepted: {cli}")
    reject(valid, "missing owner execute", mode=0o644)
    reject(valid[:-1], "missing programs")
    reject(valid + [valid[0]], "duplicate")
    for scope in (None, "macos-arm64"):
        reject(valid[:-1] + [("packidx", x64)], "packidx: expected a macos-arm64", local_target=scope)
    reject([("bit", arm + b"other")] + valid[1:], "bit and goose differ")
    reject(valid[:2] + [("logq", arm), valid[3]], "logq differs")
    files = [(name, b"fixture") for name in REGISTRY_FILES]
    for target, header in headers.items():
        write(target, programs(header) + files)
    verify(require_registry=True)
    reject(valid + files[:-1], "missing registry files", require_registry=True)
    reject(valid + files + files[:1], "duplicate", require_registry=True)
    reject(valid + files[:-1] + [(files[-1][0], b"")], "empty registry file", require_registry=True)

    checkout = Path(__file__).resolve().parents[1]
    inputs = LogstoreInputs(checkout)
    sources = [(name, (checkout / name).read_bytes()) for name in sorted(inputs.files)]

    # Include both short and extended names, odd-length index padding and
    # Windows long-name offsets. Relocatable objects differ from executables.
    magic = b"!<arch>\n"
    index = ar_member(b"/", b"index")
    arm_object = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 1, 0, 0, 0, 0)
    x64_object = struct.pack("<8I", 0xFEEDFACF, 0x01000007, 3, 1, 0, 0, 0, 0)
    object_headers = {
        "macos-arm64": arm_object,
        "macos-x64": x64_object,
        "linux-x64": struct.pack("<7s9xHH44x", elf[:7], 1, 62),
        "windows-x64": struct.pack("<HH16x", 0x8664, 1),
    }

    def library(target):
        names = sorted(io_objects(target))
        assert len(names) == (37 if target == "linux-x64" else 39)
        obj = object_headers[target]
        members = []
        table = bytearray()
        for name in names:
            if target.startswith("macos-"):
                inline = name + b"\0" * (4 - len(name) % 4)
                members.append(ar_member(b"#1/%d" % len(inline), inline + obj))
            elif target == "windows-x64" or len(name) > 15:
                members.append(ar_member(b"/%d" % len(table), obj))
                table.extend(b"uv_a.dir\\Release\\" + name + b"\0" if target == "windows-x64" else name + b"/\n")
            else:
                members.append(ar_member(name + b"/", obj))
        if target.startswith("macos-"):
            prefix = ar_member(b"#1/20", b"__.SYMDEF SORTED\0\0\0\0index")
        else:
            prefix = index * (2 if target == "windows-x64" else 1) + ar_member(b"//", bytes(table))
        return magic + prefix + b"".join(members)

    def driver(target):
        libs = [b"pthread", b"m"]
        if target == "linux-x64":
            libs = [b"pthread", b"dl", b"rt", b"m"]
        elif target == "windows-x64":
            libs = b"psapi user32 advapi32 iphlpapi userenv ws2_32 dbghelp ole32 shell32 synchronization".split()
        filename = "sunbit-io.lib" if target == "windows-x64" else "sunbit-io.a"
        newline = b"\r\n" if target == "windows-x64" else b"\n"
        return [("tcclib/async/backend.json", json.dumps(inputs.backend).encode() + newline),
                ("tcclib/async/LICENSE-libuv", (checkout / "third_party/libuv/LICENSE").read_bytes()),
                ("tcclib/async/" + filename, library(target)),
                ("tcclib/async/link-cc.rsp", b"".join(b"-l" + lib + newline for lib in libs)),
                ("tcclib/async/link-msvc.rsp", b"".join(lib + b".lib" + newline for lib in libs))]

    def reject_library(target, data, reason):
        try:
            check_io_library(io.BytesIO(data), len(data), target, "fixture")
        except ValueError as error:
            if reason not in str(error):
                raise
        else:
            raise AssertionError(f"{target} accepted invalid library: {reason}")

    for target, header in headers.items():
        write(target, programs(header) + files + sources + driver(target))
        correct = library(target)
        for other, obj in object_headers.items():
            if other != target:
                reject_library(target, correct + ar_member(b"bad.o/", obj),
                               f"expected a {target} object at {len(correct)},")
        if target in ("windows-x64", "linux-x64"):
            # /1 points inside the first name, even if its basename still matches.
            obj = object_headers[target]
            bad = correct.replace(ar_member(b"/0", obj), ar_member(b"/1", obj), 1)
            reject_library(target, bad, "invalid long name offset")
    verify(require_registry=True, logstore_source=checkout)
    # Rebuild the outer SHA256SUMS on every attempt. The inner lock must
    # still match this revision even if all outer digests are valid.
    packages = valid + sources + driver("macos-arm64")
    lib = "tcclib/async/sunbit-io.a"
    original = dict(packages)[lib]
    last = ar_member(b"#1/12", b"version.c.o\0" + arm_object)
    assert original.endswith(last)
    for bad, reason in ((original[:-len(last)], "missing object files"),
                        (original + last, "duplicate object"),
                        (original.replace(b"version.c.o", b"foreign.c.o"), "unexpected object")):
        reject([(n, bad if n == lib else v) for n, v in packages], reason, logstore_source=checkout)
    for bad in (dict(driver("macos-x64"))[lib], original + ar_member(b"app/", arm),
                magic + index, original[:-1], magic + ar_member(b"#1/99", arm_object),
                original + b"short", b"invalid"):
        reject([(n, bad if n == lib else v) for n, v in packages], "sunbit-io.a:", logstore_source=checkout)
    for path in ("tcclib/async/link-cc.rsp", "tcclib/async/link-msvc.rsp"):
        other = dict(driver("linux-x64"))[path]
        reject([(n, other if n == path else v) for n, v in packages], path + ":", logstore_source=checkout)
    for path in ("examples/logstored/bit.lock", "stdlib/json.goose", "examples/http1server/tests/request_test.goose"):
        reject([(n, b"old" if n == path else v) for n, v in packages], f"{path}: differs from the candidate source",
               logstore_source=checkout)
    reject(packages + [("examples/logstored/tests/stale_test.goose", b"fn main() {}")], "unexpected build input",
           logstore_source=checkout)
    reject([(n, b"{}" if n.endswith("/backend.json") else v) for n, v in packages], "vendored libuv",
           logstore_source=checkout)
    reject([(n, b'{"version":"old",' + v[1:] if n.endswith("/backend.json") else v) for n, v in packages],
           "duplicate field in backend.json", logstore_source=checkout)
    reject([(n, b"old" if n.endswith("/LICENSE-libuv") else v) for n, v in packages],
           "LICENSE-libuv: differs", logstore_source=checkout)
    reject(packages + [sources[0]], "duplicate", logstore_source=checkout)
    reject(packages[:-1] + [(packages[-1][0], b"")], "empty logstore input", logstore_source=checkout)
    reject([(n, v) for n, v in packages if n != "tcclib/async/sunbit-io.a"], "missing logstore inputs",
           logstore_source=checkout)
    rest = LogstoreInputs(checkout, rest=True)
    sources = [(name, (checkout / name).read_bytes()) for name in sorted(rest.files)]
    other = [(n, v) for n, v in files if n not in rest.files]
    for target, header in headers.items():
        write(target, programs(header) + other + sources + driver(target))
    verify(require_registry=True, logstore_source=checkout, rest=True)
    packages = valid + sources + driver("macos-arm64")
    threads = ("examples/userapi/userapi.goose", "examples/workpool/workpool.goose",
               "examples/workpool/tests/owned_test.goose", "examples/workpool/tests/restart_test.goose")
    for path in ("examples/userd/bit.lock", "examples/userctl/userctl.goose",
                 "examples/tlsecho/tls/backend/client.c", "test/user_packages.py", *threads):
        reject([(n, b"stale" if n == path else v) for n, v in packages], f"{path}: differs",
               logstore_source=checkout, rest=True)
    for path in ("examples/httproute/bit.project", "examples/userd/bit.lock", *threads):
        reason = f"missing logstore and REST inputs: ['sunbit-test-macos-arm64/{path}']"
        for scope in (None, "macos-arm64"):
            reject([(n, v) for n, v in packages if n != path], reason,
                   logstore_source=checkout, rest=True, local_target=scope)
    reject(packages + [("examples/userctl/lib/sunbit_tls.dll", b"unexpected")], "unexpected bundled library",
           logstore_source=checkout, rest=True)


def check_registry_drill():
    def report(stages):
        lines = [f"{stage} {kind} lock {'a' * 64} offline OK" for stage in stages
                 for kind in ("path", "direct", "private", "public", "vendored")]
        return "\r\n".join([*lines, "registry drill passed, original mirror settings restored"])

    single = report(["candidate"])
    full = report(["baseline", "candidate", "rollback"])
    check_registry_report(single, False)
    check_registry_report(full, True)
    for invalid in ("", single, full.replace("rollback private", "rollback public"),
                    full.replace("rollback direct lock a", "rollback direct lock b")):
        try:
            check_registry_report(invalid, True)
        except ValueError:
            continue
        raise AssertionError("accepted incomplete or inconsistent Git registry report")


def check_handoff(root):
    optimized = subprocess.run([sys.executable, "-O", Path(__file__).with_name("release_vendor.py"),
                                "--help"], capture_output=True)
    if not optimized.returncode or b"requires Python assertions" not in optimized.stderr:
        raise AssertionError("vendor tests must reject disabled assertions")
    # A missing job output must not silently disable the cross-runner tests.
    cli = subprocess.run([sys.executable, Path(__file__).with_name("release_project.py"),
                          "--platform", "linux-x64", "--assets", root, "--version", "test",
                          "--vendor-sha256", ""], capture_output=True)
    if cli.returncode != 2 or b"--vendor-sha256 requires" not in cli.stderr:
        raise AssertionError(f"expected an invalid handoff digest diagnostic: {cli}")
    archive = root / HANDOFF
    destination = root / "received"
    inputs = [f"{project}/{name}" for project in ("format1", "format3")
              for name in ("bit.lock", "bit.project", "main.goose", "tests/", "tests/value_test.goose",
                           "vendor/", "vendor/FORMAT", "vendor/objects/", "vendor/src/")]
    src = "format3/vendor/src/"
    for names, reason in (
        (inputs, "differs from the producing job"),
        (inputs[1:], "missing handoff member: format1/bit.lock"),
        (["format1/bit.lock", "format3/bit.lock"], "missing handoff member"),
        (inputs + [inputs[0]], "unexpected handoff member"),
        (inputs + [src + "../extra"], "nonportable name"),
        (inputs + [src + "aux.txt"], "nonportable name"),
        (inputs + [src + "é", src + "e\u0301"], "unexpected handoff member"),
        (inputs[:-1] + [src.rstrip("/")], "wrong handoff member type"),
        (inputs + [src + "file", src + "file/child"], "missing or invalid handoff directory"),
    ):
        with tarfile.open(archive, "w") as tar:
            for name in names:
                member = tarfile.TarInfo(name.rstrip("/"))
                if name.endswith("/"):
                    member.type = tarfile.DIRTYPE
                tar.addfile(member)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if names == inputs:
            unpack(archive, digest, root / "valid")
            archive.write_bytes(b"changed after upload")
        try:
            unpack(archive, digest, destination)
        except ValueError as error:
            if reason not in str(error):
                raise
        else:
            raise AssertionError(f"invalid transfer accepted: {names}")
        if destination.exists():
            raise AssertionError("failed handoff verification extracted files")


def check_report_contract(root):
    expected = [{"code": 0, "report": {"format": 1}}]
    check_report_json(b'[{"report":{"format":1}, "code":0}]', expected)
    for invalid in (b'[{"code":false,"report":{"format":1}}]',
                    b'[{"code":0,"report":{"format":1.0}}]',
                    b'[{"code":0,"report":{"format":2,"format":1}}]'):
        try:
            check_report_json(invalid, expected)
        except ValueError:
            continue
        raise AssertionError(f"ambiguous test report accepted: {invalid!r}")
    try:
        require_previous_reader("snapshot-10d9ee0", root)
    except ValueError as error:
        if "projtest" not in str(error) or "--require-reliability" not in str(error):
            raise
    else:
        raise AssertionError("missing previous report reader accepted")
    project = root / "examples/projtest"
    project.mkdir(parents=True)
    (project / "bit.project").touch()
    require_previous_reader("snapshot-039c79b", root)


def check_backend_diagnostic():
    libraries = {"windows-x64": b"C:\\app\\lib\\sunbit_tls.dll", "linux-x64": b"/app/lib/libsunbit_tls.so",
                 "macos-arm64": b"/app/lib/libsunbit_tls.dylib", "macos-x64": b"/app/lib/libsunbit_tls.dylib"}
    for target in RELEASE_TARGETS:
        error = b"cannot load tls (" + libraries[target] + b"): check the library location"
        check_missing_tls(subprocess.CompletedProcess([], 1, b"", error), target)
        other = error.replace(b"sunbit_tls", b"other")
        for code, out, err in ((0, b"", error), (1, b"partial", error), (1, b"", b"cannot connect"),
                               (1, b"", other), (1, b"", other + b"\n" + error.replace(b"load tls", b"load net"))):
            try:
                check_missing_tls(subprocess.CompletedProcess([], code, out, err), target)
            except ValueError:
                continue
            raise AssertionError(f"{target}: accepted unrelated TLS failure {code, out, err}")


def check_standard_changes():
    first = ("fn", "f", "fn f(n: i64)")
    second = ("fn", "f", "fn f(n: bool)")
    third = ("fn", "f", "fn f(n: u8)")
    before = {"m": Counter([first, second]), "gone": Counter()}
    after = {"m": Counter([third, first]), "new": Counter()}
    diff = list(changes(before, after))
    if diff != ["removed module gone", "added module new",
                "- m fn f | fn f(n: bool)", "+ m fn f | fn f(n: u8)"]:
        raise AssertionError(diff)
    if (fingerprint([first, second]) != fingerprint([second, first])
            or fingerprint([first]) == fingerprint([first, first])):
        raise AssertionError("signature fingerprints must preserve overloads, not order")

    def item(kind, name, **extra):
        return dict(file="test.goose", kind=kind, name=name, signature=name, **extra)

    def rows(*items):
        return public_rows(Path("test.goose"), items)

    x, y = item("field", "P.x"), item("field", "P.y")
    left, right = item("variant", "T.A"), item("variant", "T.B")
    value = item("field", "T.A.value")
    call = item("fn", "f", c_import="native_f")
    original = rows(x, y, left, value, right, call)
    if original != rows(call, left, value, right, dict(x, line=10), y):
        raise AssertionError("moving a whole declaration changed the catalog")
    for changed in (rows(y, x, left, value, right, call),
                    rows(x, y, right, left, value, call),
                    rows(x, y, left, value, right, dict(call, c_import="other"))):
        if changed == original:
            raise AssertionError("missed a field, tag or native binding change")


def check_log_precision(root):
    from user_ops import read_events
    log = root / "userd.jsonl"
    for suffix in ("", ".7", ".123456", ".747079078"):
        event = {"at": f"2026-12-16T06:46:36{suffix}Z", "event": "ready"}
        log.write_text(json.dumps(event))
        if read_events(log) != [event]:
            raise AssertionError("lost timestamp precision")
    for suffix in (".", ".0123456789", ".45a"):
        event["at"] = f"2026-12-16T06:46:36{suffix}Z"
        log.write_text(json.dumps(event))
        try:
            read_events(log)
        except (AssertionError, ValueError):
            continue
        raise AssertionError(f"invalid fractional seconds accepted: {suffix}")


def check_thread_contract(work):
    for target in RELEASE_TARGETS:
        for version in ("snapshot-bf7427e", "snapshot-949caaa"):
            digest = ACCEPTED[version][1][target]
            if requires_workpool_copy(version, target, digest):
                raise AssertionError(f"{version} predates send_copy")
            if not requires_workpool_copy("snapshot-next", target, digest):
                raise AssertionError("a new version inherited the rollback package's contract")
            try:
                requires_workpool_copy(version, target, "0" * 64)
            except ValueError as error:
                if "digest" not in str(error):
                    raise
            else:
                raise AssertionError("unverified candidate skipped the workpool checks")

    bit = work / "installed/bit"
    calls = []

    def capture(argv, cwd, env, **kwargs):
        output = b""
        if argv[0] == bit:
            output = f"fn {argv[-2]}::{argv[-1]}(".encode()
        elif any(Path(arg).name == "thread_diagnostics.py" for arg in argv):
            calls.append(argv[argv.index("--exe"):])
        return subprocess.CompletedProcess(argv, 0, output, b"")

    with redirect_stdout(io.StringIO()):
        check_logstore(bit, work / "previous/bit", work / "current", {}, "linux-x64", capture)
        check_logstore(bit, None, work / "legacy", {}, "linux-x64", capture, workpool_copy=False)
    if calls != [["--exe", bit, "--examples", bit.parent / "examples"], ["--exe", bit, "--logstore-only"]]:
        raise AssertionError(f"unexpected installed diagnostic inputs: {calls}")

    pool = bit.parent / "examples/workpool"
    (pool / "tests").mkdir(parents=True)
    (pool / "tests/pool_test.goose").touch()
    try:
        check_workpool(bit, pool, {}, None, workpool_copy=True)
    except ValueError as error:
        if not all(name in str(error) for name in ("owned_test.goose", "restart_test.goose")):
            raise
    else:
        raise AssertionError("accepted a current workpool with only the old test")


def check_rest_identity(work):
    root = Path(__file__).resolve().parents[1]
    version = "snapshot-test"
    abi = runtime_id(root)
    reported = f"bit lang {version} (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build {version}, runtime {abi})"
    compat = f"goose {version} (runtime {abi})"
    identities(version, reported, compat)
    legacy = "snapshot-949caaa"
    identities(legacy, reported.replace(version, legacy).replace("bit lang", "Sunbit"), compat.replace(version, legacy))
    # An older archive may still support projtest but have no logstored.
    try:
        check_rest(work / "bit", work / "old/bit", work / "rest", {}, "linux-x64", version, reported, None)
    except ValueError as error:
        if "original logstored project" not in str(error):
            raise
    else:
        raise AssertionError("REST rollback accepted a missing baseline service")
    # D07 has no userd. Every newer baseline must supply its own locks,
    # even when the candidate has all its own locks.
    old = work / "old/bit"
    current = work / "candidate/bit"
    args = (current, old, work / "rollback", {}, "linux-x64", None)
    for tool in (old, current):
        for name in USER_PROJECTS:
            if tool == old and name == "userd":
                continue
            directory = tool.parent / "examples" / name
            directory.mkdir(parents=True)
            (directory / "bit.lock").touch()
    with patch.object(release_rest, "original_service") as readonly:
        release_rest.check_rest_rollback(*args, previous_version="snapshot-bf7427e")
        readonly.assert_called_once_with(*args)
        for version in ("snapshot-949caaa", "snapshot-next"):
            try:
                release_rest.check_rest_rollback(current, old, work / version, {}, "linux-x64", None,
                                                 previous_version=version)
            except ValueError as error:
                if "missing userd/bit.lock" not in str(error):
                    raise
            else:
                raise AssertionError(f"{version} silently skipped writable rollback")
    for primary, alternate in ((reported.replace("bit lang", "Sunbit"), compat),
                               (reported.replace(abi, "wrong"), compat),
                               (reported.replace("build snapshot-test", "build other"), compat),
                               (reported, compat.replace(abi, "wrong"))):
        try:
            identities(version, primary, alternate)
        except ValueError as error:
            if "compiler or runtime mismatch" not in str(error):
                raise
        else:
            raise AssertionError("mixed toolchains accepted")


def main():
    check_backend_diagnostic()
    check_registry_drill()
    check_standard_changes()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        check_thread_contract(root)
        check_rest_identity(root)
        check_log_precision(root)
        check_report_contract(root)
        check_handoff(root)
        check_manifest(root)
        check_programs(root)
        # The original manifest and lock also describe other, valid implementations.
        # A successful build of one of those is not an upgrade of the finite service.
        (root / "bit.project").write_bytes(b'format = 1;\nname = "countd";\nentry = "main.goose";\n')
        (root / "bit.lock").write_bytes(b'{\n  "format": 1,\n  "project": {"name":"countd","entry":"main.goose"},'
                                        b'\n  "roots": [],\n  "packages": []\n}\n')
        (root / "main.goose").write_bytes(b"fn main() {}\n")
        try:
            finite_countd_source(root)
        except ValueError as error:
            if str(error) != "countd: unexpected original main.goose":
                raise
        else:
            raise AssertionError("substituted countd source passed verification")
        for target in RELEASE_TARGETS:
            cli = subprocess.check_output([sys.executable, Path(__file__).with_name("release_preview.py"),
                                           "--rollback-target", target], text=True)
            record = dict(line.split("=", 1) for line in cli.splitlines())
            name, archive = rollback_asset(CURRENT_ROLLBACK, target)
            expected = {"run": str(ACCEPTED[CURRENT_ROLLBACK][0]), "artifact": name, "archive": archive}
            if record != expected:
                raise AssertionError((target, record, expected))
            # Even two copies in separate directories exercise just one
            # compiler version. Reject that claim before reading any assets.
            same = subprocess.run(
                [sys.executable, Path(__file__).with_name("release_project.py"),
                 "--platform", target, "--version", CURRENT_ROLLBACK, "--assets", root / "new",
                 "--previous-archive", root / "old" / archive],
                capture_output=True, timeout=15)
            if same.returncode != 2 or b"different toolchain version" not in same.stderr:
                raise AssertionError(f"same-version rollback: {same}")
            for version, (_, pins) in ACCEPTED.items():
                if set(pins) != set(RELEASE_TARGETS):
                    raise AssertionError(f"incomplete rollback targets for {version}: {sorted(pins)}")
                damaged = root / rollback_asset(version, target)[1]
                damaged.write_bytes(b"changed archive")
                try:
                    previous_package(damaged, root / "unpacked", target)
                except ValueError as error:
                    if "digest differs" not in str(error):
                        raise
                else:
                    raise AssertionError(f"{damaged.name} passed verification")
            try:
                previous_package(root / "unknown.tar.gz", root / "unpacked", target)
            except ValueError as error:
                if "unrecognized rollback archive" not in str(error):
                    raise
            else:
                raise AssertionError("unrecognized archive accepted")
        if (root / "unpacked").exists():
            raise AssertionError("failed verification created an extraction directory")
    print("Rollback selection, archive digests, vendor handoff and finite countd source verified")


if __name__ == "__main__":
    main()
