#!/usr/bin/env python3
"""Lays out a release of the compiler from a CMake build of it, for
.github/workflows/release.yml, and as a way to try one locally.

The compiler finds what it needs beside its own binary when the build tree
it was built in is not there (main.cpp's StdlibDirs, jit.h's JitLibPath,
builtin.h's BuiltinSrcDir and BuiltinPackageLinkFile), so a release is one
directory:

  bit[.exe]            the bit lang compiler, with the blessed packages compiled in
  goose[.exe]          compatibility entry point for existing projects
  stdlib/              the standard library
  tcclib/              TinyCC's headers and support archive, for in-process runs
  pkg/<package>/       each builtin package's Goose sources, sidecar, docs and
                       license, without its vendored dependencies (third_party/);
                       lib/ holding the static libraries a `bit build` of a
                       program using it links, and link-msvc.rsp and
                       link-cc.rsp naming them relative to themselves
  examples/logq/, logq[.exe]  the JSON Lines tool and its bit lang sources
  examples/packidx/, packidx[.exe]  the Git index reader and its bit lang package
  examples/{filescan,tcp-loopback,filecopy,countd,countctl}/  source for the asynchronous I/O examples
  examples/projtest/    offline multi-project test runner
  examples/tlsecho/     verified TLS path package, optional backend and echo client
  examples/tlsprobe/    independent raw client of the same TLS package
  examples/http1/       incremental HTTP/1.1 GET response parser and offline tests
  examples/http1server/ bounded HTTP/1.1 request parsing and response encoding
  examples/{httproute,httpclient,httpsclient}/ routing and stand-alone HTTP clients
  examples/{userapi,userstore,workpool,userd,userctl}/ loopback CRUD server and client
  examples/httpread/    independent file-based consumer of the HTTP package
  examples/url/         HTTP(S) reference parsing and component encoding
  examples/urlresolve/  offline reference resolution and query inspection
  examples/getjson/     HTTPS field lookup using the TLS, HTTP and URL packages
  examples/dbtables/    read-only SQLite client and its platform library mappings
  examples/blobput/     transactional writer and scoped SQLite path package
  examples/blobget/     independent read-only consumer of the same package
  examples/logstore/    JSON Lines importer, counter and its reusable SQLite-backed library
  examples/logstored/   read-only loopback HTTP service using the same logstore library
  scripts/setup_sqlite_projects.py  create a Git library and two pinned applications
  examples/packstat/, examples/packwhere/  projects using the sibling packidx/packindex library
  examples/sumcheck/   source and lock for the release checksum verifier
  scripts/             project generators, Git registry tools and review workflow template
  test/registry_release.py  isolated package discovery, signing, rebuild and rollback drill
  test/logstore_wait.py  offline SQLite scheduling experiment and benchmark
  test/user_packages.py  isolated offline Git consumers and loopback REST checks
  docs/, samples/      as in this tree (less the samples' test harness)
  bench/               offline measurements for sumcheck, logstore waits and vendor delivery
  vscode/              the prebuilt VS Code extension
  man/bit.1, man/goose.1  the help for each entry point
  licenses/            the licenses of what the compiler and the packages'
                       libraries are built from
  README.md, LICENSE

Configure with -DGOOSE_BUILTIN_LIBS=all (or a subset) and build the configuration
given here first. Files from this tree are the ones git tracks, so nothing a run
left in samples/ or docs/ is shipped. If no packages are compiled in, the release
will omit the pkg/ directory.

  python scripts/package_release.py --build build --config Release --out dist/sunbit

To derive a separate offline installation from a verified, unpacked
release, use --minimal-from FULL --out NEW. The full tree stays intact.

For a Windows cross build, add --stage-windows on the build host. Copy the
staged directory and this script to Windows and run it with --finish --out DIR
before archiving it. The finishing step uses the staged compiler to build
both example programs and generate the compiler man pages.
"""

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

REPO_ROOT = Path(__file__).resolve().parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
EXAMPLE_PROGRAMS = ("logq", "packidx")

# What the samples directory holds for the test suite rather than for people.
SAMPLES_HARNESS = {"run_samples.py", "expected"}

LICENSE_NAME = re.compile(r"^(LICEN[CS]E|COPYING|RELICENSING)", re.IGNORECASE)


def fail(msg):
    sys.exit(f"package_release: {msg}")


def tracked(subdir):
    """The files git tracks under `subdir` of this tree, relative to it."""
    # A caller such as a Git hook can select another repository or index
    # even when ls-files uses -C. Use Git's own list of repository overrides.
    local = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], cwd=REPO_ROOT,
                                    text=True, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    env = os.environ.copy()
    for name in local.splitlines():
        env.pop(name, None)
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", subdir],
                         env=env, check=True, capture_output=True).stdout
    return [Path(p) for p in out.decode("utf-8").split("\0") if p]


def copy_file(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def copy_tracked(subdir, out, skip=()):
    for rel in tracked(subdir):
        parts = rel.relative_to(subdir).parts
        if parts[0] in skip:
            continue
        copy_file(REPO_ROOT / rel, out / rel)


def builtin_packages(build):
    """Name, source directory and native link requirement for each built-in,
    from the header cmake/package.cmake generated for it."""
    header = build / "generated" / "builtin_packages.h"
    if not header.exists():
        fail(f"{header} is missing: configure {build} first")
    rows = re.findall(r'\{ "(\w+)", (\w+), "([^"]*)",', header.read_text(encoding="utf-8"))
    return [(name, Path(srcdir), symbols != "nullptr") for name, symbols, srcdir in rows]


def rsp_items(path):
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if len(line) > 1 and line[0] == '"' and line[-1] == '"':
            line = line[1:-1]
        if line:
            items.append(line)
    return items


def rsp_text(items):
    return "".join((f'"{i}"' if " " in i else i) + "\n" for i in items)


def under(path, root):
    try:
        path.resolve().relative_to(root)
        return True
    except ValueError:
        return False


def package_libraries(name, rspdir, build, out):
    """Copies the libraries of the package's link closure that its build
    made into out/lib/ and writes its response files naming them there,
    relative to the response files; system libraries stay as they are."""
    build = build.resolve()
    copied = {}
    for style in ("msvc", "cc"):
        rsp = rspdir / f"link-{style}.rsp"
        if not rsp.exists():
            fail(f"{rsp} is missing: build the compiler in this configuration first")
        items = []
        for item in rsp_items(rsp):
            path = Path(item)
            if path.is_absolute() and path.is_file() and under(path, build):
                rel = f"lib/{path.name}"
                if copied.setdefault(rel, path.resolve()) != path.resolve():
                    fail(f"package {name}: two libraries named {path.name}")
                item = rel
            elif build.as_posix().lower() in item.replace("\\", "/").lower():
                fail(f"package {name}: {rsp} names the build tree in {item!r}, "
                     f"which a release cannot carry")
            items.append(item)
        (out / f"link-{style}.rsp").write_text(rsp_text(items), encoding="utf-8", newline="\n")
    for rel, src in copied.items():
        copy_file(src, out / rel)


def package_sources(name, srcdir, out):
    """The package as its repository has it, less version control and its
    vendored dependencies, whose license files go to licenses/."""
    if not (srcdir / f"{name}.goose").exists():
        fail(f"package {name}: {srcdir} has no {name}.goose")
    for entry in sorted(srcdir.iterdir()):
        if entry.name.startswith(".git") or entry.name == "third_party":
            continue
        if entry.is_dir():
            shutil.copytree(entry, out / entry.name)
        else:
            copy_file(entry, out / entry.name)


def collect_licenses(third_party, out):
    if not third_party.is_dir():
        return
    for dep in sorted(third_party.iterdir()):
        if not dep.is_dir():
            continue
        for f in sorted(dep.iterdir()):
            if f.is_file() and LICENSE_NAME.match(f.name):
                copy_file(f, out / dep.name / f.name)


def finish_release(out):
    exe = out / ("bit" + EXE_SUFFIX)
    if not exe.is_file():
        fail(f"missing {exe} for this platform")
    # Publish the generated files only after both builds and manuals succeed.
    with TemporaryDirectory(prefix=".sunbit-release-", dir=out) as work:
        temp = Path(work)
        env = {**os.environ, "SUNBIT_HOME": str(temp / "cache")}
        env.pop("SUNBIT_CACHE_DIR", None)
        env.pop("GOOSE_STDLIB", None)
        outputs = [Path("man/bit.1"), Path("man/goose.1")]
        for name in EXAMPLE_PROGRAMS:
            program = Path(name + EXE_SUFFIX)
            subprocess.run([exe, "build", "--locked", "--offline", "-O2", "-o", temp / program],
                           cwd=out / "examples" / name, env=env, check=True)
            outputs.append(program)
        for name in ("bit", "goose"):
            man = subprocess.run([out / (name + EXE_SUFFIX), "help", "--man"], capture_output=True)
            if man.returncode or not man.stdout.startswith(f".TH {name.upper()} 1".encode()):
                fail(f"{name} help --man failed:\n{man.stderr.decode(errors='replace')}")
            (temp / (name + ".1")).write_bytes(man.stdout)
        (out / "man").mkdir(exist_ok=True)
        backup = temp / "previous"
        written = []
        try:
            for rel in outputs:
                dest = out / rel
                if dest.exists():
                    copy_file(dest, backup / rel)
                (temp / rel.name).replace(dest)
                written.append(rel)
        except OSError:
            for rel in reversed(written):
                if (backup / rel).exists():
                    (backup / rel).replace(out / rel)
                else:
                    (out / rel).unlink()
            raise


def stage_release(build, config, exe, suffix, out):
    for name in ("bit", "goose"):
        copy_file(exe, out / (name + suffix))
    tcclib = build / "tcclib"
    if not (tcclib / "include" / "stddef.h").exists():
        fail(f"{tcclib} is incomplete: build the compiler first")
    archive = "sunbit-io.lib" if suffix == ".exe" else "sunbit-io.a"
    for name in (archive, "backend.json", "LICENSE-libuv", "link-cc.rsp", "link-msvc.rsp"):
        if not (tcclib / "async" / name).is_file():
            fail(f"missing asynchronous I/O component: {tcclib / 'async' / name}")
    shutil.copytree(tcclib, out / "tcclib")

    packages = builtin_packages(build)
    for name, srcdir, needs_link in packages:
        pkgout = out / "pkg" / name
        package_sources(name, srcdir, pkgout)
        if needs_link:
            rspdir = build / "pkg" / name / config
            package_libraries(name, rspdir, build, pkgout)
        collect_licenses(srcdir / "third_party", out / "licenses" / name)
        print(f"package {name}: from {srcdir}")

    copy_tracked("stdlib", out)
    copy_tracked("docs", out)
    # Offline evidence linked from the packaged guides.
    copy_tracked("bench/sumcheck", out, skip=("compare.py",))
    copy_tracked("bench/logstore_wait", out)
    copy_tracked("bench/userd", out)
    copy_file(REPO_ROOT / "bench/vendor_delivery_results.json", out / "bench/vendor_delivery_results.json")
    copy_tracked("samples", out, skip=SAMPLES_HARNESS)
    for rel in ("README.md", "LICENSE", "docs/sunbit-spec.md", "docs/design/sunbit-direction.md",
                "vscode/sunbit-language.vsix", "vscode/README.md", "vscode/LICENSE",
                "scripts/setup_pack_projects.py", "scripts/setup_sqlite_projects.py",
                "scripts/check_registry.py", "scripts/registry_proposal.py", "scripts/registry-review.yml",
                "scripts/accept_registry.py", "scripts/public_registry_pre_receive.py",
                "scripts/verify_registry_restore.py", "scripts/registry_replicas.py",
                "test/registry_release.py", "test/registry_lab.py", "test/registry_https.py",
                "test/public_registry.py", "test/logstore_wait.py", "test/release_target.py",
                "scripts/toolchain.py", "test/lsp_protocol.py", "test/countd_stop.py", "test/logstored_service.py",
                "test/user_contract.py", "test/user_store.py", "test/user_service.py", "test/user_stop.py",
                "test/user_ops.py", "test/user_sessions.py", "test/user_client.py", "test/user_packages.py"):
        copy_file(REPO_ROOT / rel, out / rel)
    for name in (*EXAMPLE_PROGRAMS, "filescan", "tcp-loopback", "filecopy", "countd", "countctl",
                 "dbtables", "packstat", "packwhere", "sumcheck", "projtest", "tlsecho", "tlsprobe",
                 "http1", "http1server", "httpread", "url", "urlresolve", "getjson", "blobput", "blobget",
                 "logstore", "logstored", "httproute", "httpclient", "httpsclient", "userapi",
                 "userstore", "workpool", "userd", "userctl"):
        copy_tracked(f"examples/{name}", out)
    collect_licenses(REPO_ROOT / "third_party", out / "licenses")


def stage_minimal(full, out):
    """Select installed files without running the target or mixing in a local SDK."""
    def required(pattern):
        files = tracked(pattern)
        if not files:
            fail(f"no tracked files for {pattern}, use a matching source checkout")
        return files

    drivers = [p for p in ("bit", "bit.exe") if (full / p).is_file()]
    if len(drivers) != 1:
        fail(f"expected one compiler in {full}")
    driver, = drivers
    windows = driver == "bit.exe"
    if not (full / ("goose.exe" if windows else "goose")).is_file():
        fail(f"expected the complete release in {full}")
    if not windows and os.name != "nt" and not (full / driver).stat().st_mode & stat.S_IXUSR:
        fail("the installed bit is not executable")

    # Enumerate the headers CMake installs. An incomplete installation must
    # not silently redefine what is required, nor should local cache files ship.
    tiny = Path("third_party/tinycc")
    headers = {p.relative_to(tiny) for p in required("third_party/tinycc/include")}
    support = Path("lib") if windows else Path()
    if windows:
        for pattern in ("third_party/tinycc/win32/include", "third_party/tinycc/win32/lib/*.def"):
            headers.update(p.relative_to(tiny / "win32") for p in required(pattern))
    headers.update(Path("goose/include", h) for h in ("math.h", "stdint.h", "stdlib.h", "string.h"))
    headers.update(support / h for h in ("libtcc1.a", "runmain.o"))
    headers.update(Path("async", h) for h in ("backend.json", "LICENSE-libuv", "link-cc.rsp",
                                             "link-msvc.rsp", "sunbit-io.lib" if windows else "sunbit-io.a"))
    paths = {Path(driver), Path("LICENSE"), Path("licenses/libuv/LICENSE"),
             Path("licenses/tinycc/COPYING"), Path("licenses/tinycc/RELICENSING")}
    paths.update(required("stdlib"))
    paths.update(Path("tcclib") / h for h in headers)
    # Native code stays in the compiler even when package sources and
    # link libraries are omitted. Keep the package and dependency notices.
    for name in ("gfx", "physics"):
        if (full / "pkg" / name).exists() or (full / "licenses" / name).exists():
            paths.add(Path("pkg", name, "LICENSE"))
            notices = ("SDL/LICENSE.txt", "nuklear/LICENSE") if name == "gfx" else ("box3d/LICENSE",)
            paths.update(Path("licenses", name, item) for item in notices)
    for rel in sorted(paths):
        src = full / rel
        if (any((full / parent).is_symlink() for parent in rel.parents)
                or src.is_symlink() or not src.is_file() or not src.stat().st_size):
            fail(f"missing or invalid minimal component: {src}")
        dest = Path("licenses") / rel.relative_to("pkg") if rel.parts[0] == "pkg" else rel
        copy_file(src, out / dest)
    # Use the matching guide from full releases that ship it. The accepted
    # snapshot predates the guide and needs the original text for byte replay.
    guide = full / "docs/minimal.md"
    if (full / "docs").is_symlink() or guide.is_symlink():
        fail(f"invalid minimal guide: {guide}")
    if not guide.exists():
        guide = REPO_ROOT / "bench/toolchain_size/results/minimal-949caaa.md"
    if not guide.is_file() or not guide.stat().st_size:
        fail(f"invalid minimal guide: {guide}")
    copy_file(guide, out / "README.md")


def move_release(source, dest):
    # A freshly executed compiler can briefly prevent moving its parent
    # directory on Windows. Never replace a new arrival during a retry.
    for delay in (0, .025, .05, .1, .2, .4, .8):
        if delay:
            time.sleep(delay)
        if os.path.lexists(dest):
            raise FileExistsError(dest)
        try:
            source.rename(dest)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            last = exc
    raise last


def install_release(stage, out):
    if not out.exists():
        move_release(stage, out)
        return
    # Keep the old release outside the auto-cleaned staging area. A failure
    # to restore it must leave the original files available for recovery.
    backup = Path(mkdtemp(prefix=".sunbit-previous-", dir=out.parent))
    previous = backup / "release"
    try:
        move_release(out, previous)
        try:
            move_release(stage, out)
        except BaseException:
            try:
                move_release(previous, out)
            except OSError as exc:
                raise RuntimeError(f"cannot restore {out}; previous release retained at {previous}") from exc
            raise
        shutil.rmtree(previous)
    finally:
        if not previous.exists():
            backup.rmdir()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", default="build", help="the CMake build directory")
    ap.add_argument("--config", default="Release", help="the configuration that was built")
    ap.add_argument("--out", required=True, help="release directory (replaced when staging a build)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--minimal-from", type=Path, metavar="FULL",
                      help="copy the offline subset of an unpacked release into a new directory")
    mode.add_argument("--stage-windows", action="store_true",
                      help="stage Windows binaries and resources for --finish on the target")
    mode.add_argument("--finish", action="store_true",
                      help="use the staged compiler to complete the release on its target platform")
    args = ap.parse_args()

    build = Path(args.build).resolve()
    out = Path(args.out).resolve()
    if args.minimal_from:
        full = args.minimal_from.resolve()
        if os.path.lexists(args.out) or under(out, full):
            fail("minimal --out must be a new directory outside the full installation")
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".sunbit-stage-", dir=out.parent) as work:
            stage = Path(work) / "minimal"
            stage_minimal(full, stage)
            move_release(stage, out)
        print(f"wrote {out}")
        return
    if args.finish:
        finish_release(out)
        print(f"finished {out}")
        return
    suffix = ".exe" if args.stage_windows else EXE_SUFFIX
    exe_name = "bit" + suffix
    exe = next((p for p in (build / args.config / exe_name, build / exe_name) if p.exists()), None)
    if not exe:
        fail(f"no {exe_name} under {build} for {args.config}")
    if (out.exists() and not out.is_dir()) or under(build, out) or under(REPO_ROOT, out):
        fail(f"cannot replace release output {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".sunbit-stage-", dir=out.parent) as work:
        stage = Path(work) / "release"
        stage.mkdir()
        stage_release(build, args.config, exe, suffix, stage)
        if not args.stage_windows:
            finish_release(stage)
        install_release(stage, out)
    if args.stage_windows:
        print(f"staged {out}; run --finish on Windows before archiving")
    else:
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
