"""Contracts exercised with the unpacked Sunbit preview, outside its source tree."""
import hashlib
from pathlib import Path
import argparse
import sys
import tarfile
import zipfile

from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

HERE = Path(__file__).resolve().parent
# A run and its independently verified inner archive digests travel together.
CURRENT_ROLLBACK = "snapshot-49df6ca"
ACCEPTED = {
    "snapshot-49df6ca": (51296588716, {
        "linux-x64": "3e1be1581356051de1caa6ecab0783b2d5946f0b6b84363e0c62d0f5b79b63d1",
        "windows-x64": "7cc58d3331a498f4637f07d84e662915704041d93842890896ef487d0dd12c60",
        "macos-x64": "b401c3091d4e586d16668d2cc3dd85557366c0ae9adabf7cccb438c5110e4bcf",
        "macos-arm64": "980076eef3f995a3a8abbf16984afb9e8f5e69012b8cf7524e4e9a93e805fd2f",
    }),
    "snapshot-949caaa": (49773690542, {
        "windows-x64": "a7153b8a834dfd02435a011284d3f6dd0e2c61ee89253d1e6526fcf355fe8ea0",
        "linux-x64": "5d2ba1d5cb99ec9f076bc2a3ef3d3283ec1e2d63c144f1a87a885cc5e7947d47",
        "macos-arm64": "ecabeb89cc5950d0ccd3370d58fb718a049b9e110d699c4e6b16f485124399c0",
        "macos-x64": "52726a0fdb5abc5f865736e868be1c756046384e4785e27cde8451d8e07eacd5",
    }),
    "snapshot-bf7427e": (49765033024, {
        "windows-x64": "aedd96341b6dd32c4bdc1df72ee4e9fa8ba573a75da486b1424a1d0291520c17",
        "linux-x64": "4e1f8b0ab947c8c532d73c9b6f87d7bafef663dc9a1fc65f2b87819dbc06c8ac",
        "macos-arm64": "9ef2130e6591621549336ab4e62cea5784ff3aa4ef2fc6fee2f9e2036b9efdb6",
        "macos-x64": "3cd2ed70bbf5a78dbf2a05c91874ed789eca183dbd4022f869d72d618d2dc507",
    }),
    "snapshot-6196c60": (49498896281, {
        "windows-x64": "28df71889806fe8043008c6e50bf2ab2cbe0f7ef0fa861659ceae5f1dfbb0a3b",
        "linux-x64": "8fbcf56a1b105f9b3f81b6327fc70ed06579cab03cdc17af9c537399a64980db",
        "macos-arm64": "9e96bbca97f6bbc9325eaba27542b60e58ec30d5d0edb53422ae54d7e012866f",
        "macos-x64": "bccd6c80e5aa36e9476b53afaf08191023108e4157159a2d0499fb7527df119f",
    }),
    "snapshot-69be123": (49485985590, {
        "windows-x64": "92a6d0501706e07eb1dfe8638ff92cb4b6653a91889bb3848f759bafb501bdee",
        "linux-x64": "7484bd852b3969d5f078d5d7f840e9f01686fa128930ea8de2417ee2acceced1",
        "macos-arm64": "607c972f2c65dc70e6815d481212e85abe697432ff58df3a51ee33224a10dc4d",
        "macos-x64": "9306a93a48b55b17a4350eadab098c28b2b59155f42948ea7ab856d5061a4502",
    }),
    "snapshot-54c07c9": (49469272440, {
        "windows-x64": "f3b1a65265fe6f91f6a2824b56efe6f642b88d826890a36f716fdc0d34f40306",
        "linux-x64": "e9311051ef4752c2e2a76f199a9f47dcebfa416aa3c4d2df9228cbeaa6bc5c67",
        "macos-arm64": "6d2e0aa75c48655d0cc628cd1df5547354c154b0d468175148f5a8cf6b4668d2",
        "macos-x64": "79fec8ef522f14c5eb0bda945224ea05b6e345cb7c1dd3df3b6b1568ca924abb",
    }),
    "snapshot-039c79b": (49072606464, {
        "windows-x64": "760e70570ed8ea3bc0d2e838013b0760a2391e14c1fafd4805f97fd912cbd8b2",
        "linux-x64": "29858734def63a94a8cc4e941a5975b386e11ae15169bfaac75fb3a707ff5cf4",
        "macos-arm64": "33d5be6d20b9efa6f676bad23b78804a54cd4bde32c7d80c25b883e34782e82f",
        "macos-x64": "16bbfa6e22ec5351b505504df413d0d26627a2af627e4997928ff028bc1a3a67",
    }),
    "snapshot-10d9ee0": (48509949267, {
        "windows-x64": "ab16050718c0494e18fa9e2910b8954d431d264aa6f1a7a6bb4c338278ab324a",
        "linux-x64": "b14d15c4ce1a1006493f4e54925d79be8fd56f85a936caa9aeaaa891b0196a14",
        "macos-arm64": "b73fafbc033378c105fb07f457fe0e3ba417c0534a628ae1fdcf567c218919a5",
        "macos-x64": "2e990b9b85dfc8b6c72d77d030e5c3f5e578fc29196f6c15f869189dcc458621",
    }),
    "snapshot-9e1eecd": (48226504386, {
        "windows-x64": "9d140cb6ceebdb42312b38a8fb3a7a8f53b54f31942bb9bd5a0251d84560ba61",
        "linux-x64": "93618ce72c30110ddab97381a43becdda8654301c52bcd308764b76edffd63f0",
        "macos-arm64": "4ce5d53306b6eb6404daf8bbcfb19312a4f17912596fb3fce30eeab4f895c5b4",
        "macos-x64": "aa737d708a65e31b94108ba18f4477f71e7d47fd42afcc87b5ab2f3d63a1932d",
    }),
    "snapshot-97d00b2": (48278359755, {
        "windows-x64": "c12f302d3ca4ae99def92f6bae503d6d9a09e5b776743b6751cb79ffa9613ca0",
        "linux-x64": "ef8a36c4b73891b63e4250b5e529893a4c274e7fbcf648e2ebe9f1e9cd52dbd8",
        "macos-arm64": "827e7b385832cbd7403eab6c4e58a46d8c49f537199519d778a9c2e8b5999f54",
        "macos-x64": "65335e04458b83375f395da4eaec6a8e3afa9300be563fd68afc2279e48455ba",
    }),
    "snapshot-cad2e06": (48299809995, {
        "windows-x64": "6ca3b3f89dc1dac44518fa226c1b2e206f3fbddcc974f985c1e59ad9b0586bea",
        "linux-x64": "e48f77195a5b2d1dd4f75ba289408a7d365a13791d0b8b6626210e9be7140d54",
        "macos-arm64": "00aa1fddc229f6a518104e8a10aceda0dffadc16c35fd1102a62a26d7f94e1cf",
        "macos-x64": "72fd6cac70678b8d004fd5c2494a111fe247f4763596ee5ada4c7bef2dc0dc55",
    }),
}


def rollback_asset(version, target):
    folder = f"sunbit-{version}-{target}"
    return folder, folder + (".zip" if target == "windows-x64" else ".tar.gz")


def requires_workpool_copy(version, target, digest):
    # Only these two logstore candidates predate send_copy. Never use the
    # rollback version or a missing file to weaken checks on a new package.
    if version not in ("snapshot-bf7427e", "snapshot-949caaa"):
        return True
    if digest != ACCEPTED[version][1][target]:
        raise ValueError(f"{version}: digest differs from the accepted {target} candidate")
    return False


def previous_package(archive, work, target):
    for version, (_, pins) in ACCEPTED.items():
        folder, filename = rollback_asset(version, target)
        if archive.name == filename:
            break
    else:
        raise ValueError(f"unrecognized rollback archive for {target}: {archive.name}")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != pins[target]:
            raise ValueError(f"{archive.name}: digest differs from accepted rollback toolchain")
        stream.seek(0)
        if archive.suffix == ".zip":
            with zipfile.ZipFile(stream) as z:
                z.extractall(work)
        else:
            with tarfile.open(fileobj=stream, mode="r:gz") as t:
                t.extractall(work, filter="data")
    return version, work / folder


# Original finite service from 8bf32123. Later versions share its manifest and lock.
FINITE_COUNTD_DIGESTS = {
    "bit.lock": "bb4893aaa66aa218b94caee6b75cc9577f296ec6966b256091ee47b0c65c2586",
    "bit.project": "3533c199333e6065e4930391d81795fdafdbd85cb092090bd5649cdf256df06e",
    "main.goose": "8771d1efca96e55e61a79e5c13506d796d9e68113e0f58e0e4439ee035bed555",
}


def finite_countd_source(original):
    files = {}
    for name, expected in FINITE_COUNTD_DIGESTS.items():
        data = (original / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"countd: unexpected original {name}")
        files[name] = data
    return files


def check_countd_rollback(previous_bit, bit, original, current, work, env, target, previous_version, run):
    """Rebuild the same finite service before upgrade, after upgrade and on rollback."""
    from countd_service import request, server

    baseline = finite_countd_source(original)
    project = work / "source"
    project.mkdir(parents=True)
    for name, data in baseline.items():
        (project / name).write_bytes(data)
    if previous_version == "snapshot-97d00b2":
        # This release predates group readiness. A different failure is not evidence
        # for the advertised minimum toolchain version.
        result = run([previous_bit, "check", "--project", current / "bit.project",
                      "--locked", "--offline"], work, env, expected_code=1)
        if b"unknown function or member: below" not in result.stderr:
            raise ValueError(f"unexpected old countd diagnostic: {result.stderr!r}")
    for stage, compiler in (("baseline", previous_bit), ("upgrade", bit), ("rollback", previous_bit)):
        app = work / (stage + bit.suffix)
        cache = str(work / (stage + "-cache"))
        run([compiler, "build", "--project", project / "bit.project", "--locked", "--offline",
             "-O2", "-o", app], work, dict(env, SUNBIT_HOME=cache, GOOSE_HOME=cache))
        check_release_target(app, target)
        with server([app, "3"], work, standalone_environment()) as (proc, address):
            request(address, [], 0)
            request(address, [b"before", b" and after"], 16)
            request(address, [bytes(range(256)), b"\xff"], 257)
            out, err = proc.communicate(timeout=15)
            if (proc.returncode, out.splitlines(), err) != (0, [b"STOP 3 0"], b""):
                raise ValueError(f"countd {stage}: {proc.returncode}, {out!r}, {err!r}")
        if any((project / name).read_bytes() != data for name, data in baseline.items()):
            raise ValueError(f"countd {stage} changed its original project")
        print(f"countd {stage}: replies 0, 16, 257, STOP 3 0, lock {FINITE_COUNTD_DIGESTS['bit.lock']}", flush=True)


def check_preview(bit, work, env, target, run):
    fixture = HERE / "codegen/async_bundle_cleanup.goose"
    expected = (HERE / "expected/async_bundle_cleanup.out").read_bytes()
    for level in ("-O0", "-O2"):
        jit = run([bit, "run", level, fixture], work, env)
        app = work / ("bundle-" + level[1:] + bit.suffix)
        run([bit, "build", level, "-o", app, fixture], work, env)
        check_release_target(app, target)
        native = run([app], work, standalone_environment())
        for result in (jit, native):
            if result.stdout != expected or result.stderr:
                raise ValueError(f"{level} bundle cleanup differs: {result}")
    print("Bundle cleanup: JIT and native at -O0 and -O2 matched normal, early and cancelled closes", flush=True)
    # Run the protocol client in its own process with the same clean package environment.
    result = run([sys.executable, HERE / "project_lsp.py", "--exe", bit, "--trial-only"], work, env)
    if result.stdout.splitlines() != [b"Sunbit project LSP checks passed"] or result.stderr:
        raise ValueError(f"missing packaged CLI/LSP result: {result}")
    print("CLI/LSP: project, manifest, lock and resource diagnostics matched in UTF-8 and UTF-16", flush=True)


def check_parallel_sumcheck(app, assets, work, env, expected, run):
    result = run([app, "--jobs", "4", assets / "SHA256SUMS"], work, env)
    if result.stdout.splitlines() != expected or result.stderr:
        raise ValueError(f"parallel candidate checksums differ: {result}")
    folder = work / "damaged input"
    folder.mkdir()
    (folder / "first").write_bytes(b"a")
    (folder / "second").write_bytes(b"b")
    digest = hashlib.sha256(b"b").hexdigest()
    manifest = folder / "SHA256SUMS"
    manifest.write_text(f"{digest}  first\n{digest}  second\n", encoding="ascii")
    result = run([app, "--jobs", "4", manifest], work, env, expected_code=1)
    if result.stdout.splitlines() != [b"first: FAILED", b"second: OK"] or result.stderr:
        raise ValueError(f"parallel mismatch handling differs: {result}")
    print(f"sumcheck --jobs 4: {len(expected)} downloads verified in order; corrupt then intact returned exit 1",
          flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Locate the accepted archive for a new candidate comparison.")
    parser.add_argument("--rollback-target", required=True, choices=RELEASE_TARGETS)
    args = parser.parse_args()
    artifact, archive = rollback_asset(CURRENT_ROLLBACK, args.rollback_target)
    print(f"run={ACCEPTED[CURRENT_ROLLBACK][0]}")
    print(f"artifact={artifact}")
    print(f"archive={archive}")
