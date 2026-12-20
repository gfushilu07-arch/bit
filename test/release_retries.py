"""Exercise failed staging and finalization with the compiler from this build."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGER = ROOT / "scripts/package_release.py"
sys.path.insert(0, str(ROOT / "scripts"))
import package_release


def check_installed_threads(exe, staged, root):
    # The release project job checks out the driver and fixtures, but no examples.
    sparse = root / "sparse"
    for rel in ("test/thread_diagnostics.py", "test/lsp_protocol.py",
                "test/runtime/fixtures/logstore_query.goose", "scripts/toolchain.py"):
        (sparse / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, sparse / rel)
    examples = staged / "examples"
    flags = ["--exe", exe, "--examples", examples]
    subprocess.run([sys.executable, "-I", "-B", sparse / "test/thread_diagnostics.py", *flags],
                   cwd=sparse, timeout=480, check=True)
    # Even a full source checkout must not supply a module missing from the package.
    for module in ("workpool", "userapi"):
        path = examples / module / (module + ".goose")
        path.unlink()
        missing = subprocess.run([sys.executable, "-I", "-B", ROOT / "test/thread_diagnostics.py", *flags],
                                 cwd=ROOT, capture_output=True, timeout=30)
        assert missing.returncode == 2 and b"missing example" in missing.stderr, missing
        assert path.name.encode() in missing.stderr and not missing.stdout, missing
        shutil.copyfile(ROOT / path.relative_to(staged), path)


def check_move(root):
    original = Path.rename
    src, dest = root / "stage", root / "installed"
    src.mkdir()
    (src / "old").write_text("previous")

    def locked(code):
        error = PermissionError("directory is busy")
        error.winerror = code
        return error

    errors = [locked(5), locked(32), locked(33)]

    def temporary(path, target):
        if errors:
            raise errors.pop(0)
        return original(path, target)

    with patch.object(Path, "rename", temporary), patch.object(package_release.time, "sleep") as delay:
        package_release.install_release(src, dest)
        assert delay.call_count == 3
    src.mkdir()
    (src / "new").write_text("replacement")

    def fail_stage(path, target):
        if path == src:
            raise locked(5)
        return original(path, target)

    with patch.object(Path, "rename", fail_stage), patch.object(package_release.time, "sleep") as delay:
        try:
            package_release.install_release(src, dest)
        except PermissionError as error:
            assert error.winerror == 5 and delay.call_count == 6
        else:
            raise AssertionError("persistent access failure ignored")
    assert (dest / "old").read_text() == "previous" and not list(root.glob(".sunbit-previous-*"))

    def competing(path, target):
        if path == src:
            target.mkdir()
            (target / "other").write_text("another publisher")
            raise locked(32)
        return original(path, target)

    with patch.object(Path, "rename", competing), patch.object(package_release.time, "sleep"):
        try:
            package_release.install_release(src, dest)
        except RuntimeError as error:
            prior, = root.glob(".sunbit-previous-*/release")
            assert str(prior) in str(error) and (prior / "old").read_text() == "previous"
        else:
            raise AssertionError("overwrote another publisher's output")
    assert (dest / "other").read_text() == "another publisher"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    exe = parser.parse_args().exe.resolve()
    suffix = exe.suffix
    with TemporaryDirectory() as tmp:
        check_move(Path(tmp))
    with TemporaryDirectory(prefix="sunbit release retry ") as work:
        root = Path(work)
        out = root / "release"
        out.mkdir()
        marker = out / "prior"
        marker.write_bytes(b"prior release")
        build = root / "build"
        (build / "generated").mkdir(parents=True)
        (build / "tcclib/include").mkdir(parents=True)
        (build / "tcclib/include/stddef.h").touch()
        # Staging reads the binary but never executes it.
        (build / "bit.exe").touch()
        pkg = root / "fixture"
        pkg.mkdir()
        (pkg / "fixture.goose").touch()
        (build / "generated/builtin_packages.h").write_text(
            f'{{ "fixture", goose_symbols_fixture, "{pkg.as_posix()}/", "rsp/" GOOSE_BUILD_CONFIG }},\n',
            encoding="utf-8")
        args = [sys.executable, PACKAGER, "--out", out]
        failed = subprocess.run(args + ["--stage-windows", "--build", build], capture_output=True)
        assert failed.returncode and b"sunbit-io.lib" in failed.stderr, failed.stderr
        assert marker.read_bytes() == b"prior release"
        io = build / "tcclib/async"
        io.mkdir()
        for component in ("sunbit-io.lib", "backend.json", "LICENSE-libuv", "link-cc.rsp", "link-msvc.rsp"):
            (io / component).touch()
        failed = subprocess.run(args + ["--stage-windows", "--build", build], capture_output=True)
        assert failed.returncode and b"link-msvc.rsp is missing" in failed.stderr, failed.stderr
        assert list(out.iterdir()) == [marker] and marker.read_bytes() == b"prior release"

        # Git hooks can provide an index belonging to another working tree.
        # A cross-platform staging pass must still ship Sunbit's tracked files.
        (build / "generated/builtin_packages.h").write_text("", encoding="utf-8")
        staged = root / "staged"
        env = {**os.environ, "GIT_INDEX_FILE": str(root / "empty-index")}
        subprocess.run([sys.executable, PACKAGER, "--stage-windows", "--build", build, "--out", staged],
                       env=env, check=True)
        vsix = Path("vscode", "sunbit-language.vsix")
        assert (staged / vsix).read_bytes() == (ROOT / vsix).read_bytes()
        assert list((staged / "vscode").glob("*.vsix")) == [staged / vsix]
        for rel in ("docs/design/sunbit-vendor.md", "bench/vendor_delivery_results.json",
                    "docs/design/sunbit-host-bundles-and-package-scopes.md", "stdlib/os.goose", "examples/logq/query.goose", "examples/logq/input.goose",
                    "examples/logq/bit.project", "examples/logq/bit.lock",
                    "examples/packidx/bit.project", "examples/packidx/bit.lock",
                    "examples/packidx/packindex/packindex.goose", "examples/filescan/main.goose",
                    "examples/tcp-loopback/main.goose"):
            assert (staged / rel).read_bytes() == (ROOT / rel).read_bytes(), rel
        for name in ("filecopy", "packstat", "packwhere", "sumcheck", "countd", "userd", "userctl"):
            for filename in ("README.md", "main.goose", "bit.project", "bit.lock"):
                rel = Path("examples", name, filename)
                assert (staged / rel).read_bytes() == (ROOT / rel).read_bytes(), rel
        for name in ("setup_pack_projects.py", "check_registry.py", "registry_proposal.py", "registry-review.yml",
                     "accept_registry.py", "public_registry_pre_receive.py", "verify_registry_restore.py",
                     "registry_replicas.py"):
            rel = Path("scripts", name)
            assert (staged / rel).read_bytes() == (ROOT / rel).read_bytes(), rel

        # The generated comparison table can still pass when a whole
        # package test is missing. Require the shipped negative cases too.
        from url_cli import run_suite
        package = staged / "examples/url"
        (package / "tests/errors_test.goose").unlink()
        try:
            run_suite(exe, package, os.environ, "--jit", "-O0", set())
        except AssertionError as error:
            if "tests/errors_test.goose" not in str(error):
                raise
        else:
            raise AssertionError("accepted URL package without negative tests")

        # Resolve imports with the packaged scripts alone, outside the source tree.
        check_installed_threads(exe, staged, root)
        subprocess.run([sys.executable, "-I", "-B", staged / "test/user_packages.py", "--help"],
                       cwd=staged, capture_output=True, timeout=20, check=True)
        for name in ("registry_replicas.py", "verify_registry_restore.py"):
            subprocess.run([sys.executable, "-I", staged / "scripts" / name, "--help"],
                           cwd=staged, capture_output=True, timeout=20, check=True)

        # Use the installed layout and an existing directory at the final
        # destination to exercise a failed replacement on both Windows and POSIX.
        for name in ("bit", "goose"):
            shutil.copy2(exe, out / (name + suffix))
        shutil.copytree(ROOT / "stdlib", out / "stdlib")
        shutil.copytree(ROOT / "examples/logq", out / "examples/logq")
        man = out / "man"
        man.mkdir()
        (man / "bit.1").write_bytes(b"previous manual")
        logq = out / ("logq" + suffix)
        logq.write_bytes(b"previous executable")
        packidx = out / ("packidx" + suffix)
        # The second example is missing. The successful first build stays private.
        failed = subprocess.run(args + ["--finish"], capture_output=True)
        assert failed.returncode and not packidx.exists(), failed
        assert logq.read_bytes() == b"previous executable"
        assert (man / "bit.1").read_bytes() == b"previous manual"
        shutil.copytree(ROOT / "examples/packidx", out / "examples/packidx")
        # Fail the last replacement, after the new logq and manuals were installed.
        packidx.mkdir()
        failed = subprocess.run(args + ["--finish"], capture_output=True)
        assert failed.returncode, failed.stdout
        assert (man / "bit.1").read_bytes() == b"previous manual"
        assert not (man / "goose.1").exists()
        assert logq.read_bytes() == b"previous executable"
        packidx.rmdir()
        subprocess.run(args + ["--finish"], check=True)
        for program in (logq, packidx):
            usage = subprocess.check_output([program, "--help"])
            assert usage.startswith(f"usage: {program.stem} ".encode()), usage
        assert (man / "bit.1").read_bytes().startswith(b".TH BIT 1")
        assert (man / "goose.1").read_bytes().startswith(b".TH GOOSE 1")
        assert not list(root.rglob(".sunbit-*"))
        # The checkout must not mask a missing module in an installed toolchain.
        (out / "stdlib/records.goose").unlink()
        probe = root / "probe.goose"
        probe.write_text("import records;\nfn main() {}\n", encoding="ascii")
        check = subprocess.run([out / exe.name, "check", probe], cwd=ROOT,
                               env=dict(os.environ, GOOSE_STDLIB=""), capture_output=True, timeout=30)
        assert check.returncode == 1 and b"cannot find the module records" in check.stderr, check
        missing = subprocess.run([sys.executable, "-I", ROOT / "test/records_cli.py", "--exe", out / exe.name],
                                 env=dict(os.environ, GOOSE_STDLIB=str(ROOT / "stdlib")),
                                 capture_output=True, timeout=30)
        assert missing.returncode == 2 and b"missing standard module" in missing.stderr, missing
        assert b"records.goose" in missing.stderr and not missing.stdout, missing
    print("release retry checks passed")


if __name__ == "__main__":
    main()
