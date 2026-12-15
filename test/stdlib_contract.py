"""Audit a minimal Sunbit installation, optionally against the accepted rollback archive."""
import argparse
from collections import Counter
import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import tempfile

from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

# Project entry points need a real bit.project. Keep them below the
# single-file test discovery depth (test/*/*.goose).
FIXTURES = Path(__file__).resolve().with_suffix("") / "fixtures"
CATALOG = Path(__file__).resolve().parents[1] / "docs/stdlib-modules.tsv"
INTERNAL = "slice_pool_internal"
SAMPLES = {"core": None, "current": "path", "bounded": "records", "calendar": "datetime"}
# 039c79b has no doc command. Freeze its *reviewed* surface independently:
# dropping a name from the new reader must not silently drop it on both sides.
BASE_039C79B = "e13c83d0221027451471153de93e7d30f2e95abd4726d5e18586a177aca9286d"


def stage(bit, stdlib, root):
    """Only copy the compiler and required files. No pkg, examples, SQLite or TLS backend."""
    root.mkdir()
    compiler = root / bit.name
    shutil.copy2(bit, compiler)
    shutil.copytree(stdlib.resolve(), root / "stdlib")
    tcc = bit.parent / "tcclib"
    if not tcc.is_dir() and bit.parent != stdlib.parent:  # Visual Studio build/Debug
        tcc = bit.parent.parent / "tcclib"
    if not (tcc / "include/tccdefs.h").is_file():
        raise ValueError(f"incomplete compiler installation: {tcc}")
    shutil.copytree(tcc, root / "tcclib")
    return compiler


def environment(bit, cache):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(GOOSE_HOME=str(cache), SUNBIT_HOME=str(cache), GIT_ALLOW_PROTOCOL="",
               GOOSE_STDLIB=str(bit.parent / "stdlib"), GOOSE_TCCLIB=str(bit.parent / "tcclib"))
    if os.name == "nt":
        env["GOOSE_CC"] = "msvc"
    return env


def invoke(cmd, cwd, env, *, rejection=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=180)
    if rejection is not None:
        if r.returncode == 1 and rejection in r.stderr and not r.stdout:
            return
    elif r.returncode == 0:
        return r
    raise ValueError(f"{cmd} exited {r.returncode}: {r.stderr[:1200]!r} {r.stdout[:200]!r}")


def public_rows(path, declarations):
    # bit doc orders items by source location. Preserve declaration order
    # within each visible layout, never across unrelated types or overloads.
    positions = Counter()
    rows = Counter()
    for item in declarations:
        if item["file"] != path.name:
            raise ValueError(f"{path.stem} leaked a declaration from {item['file']}")
        kind, name, signature = item["kind"], item["name"], item["signature"]
        if kind in ("field", "variant"):
            owner, sep, _ = name.rpartition(".")
            if not sep or not owner:
                raise ValueError(f"{path}: missing owner of {name}")
            key = kind, owner
            signature += f" [{kind} {positions[key]}]"
            positions[key] += 1
        for binding in ("c_import", "c_export"):
            if binding in item:
                signature += f" [{binding} {json.dumps(item[binding])}]"
        rows[kind, name, signature] += 1
    return rows


def inventory(reader, toolchain):
    # 039c79b predates bit doc. Read both trees with the same parser and
    # visibility policy. Only request modules actually present in each tree.
    root = toolchain.parent / "stdlib"
    env = environment(toolchain, toolchain.parent / "doc-cache")
    modules = {}
    for path in sorted(root.rglob("*.goose")):
        if path.parent != root or path.stem in modules:
            raise ValueError(f"unexpected module path: {path}")
        module = path.stem
        command = [reader, "doc", "--std", module, "--json"]
        if module == INTERNAL:
            invoke(command, root.parent, env, rejection=b"no public standard module")
            modules[module] = Counter()
            continue
        doc = json.loads(invoke(command, root.parent, env).stdout)
        if (doc["format"], doc["scope"], doc["package"]) != (1, "std", module) or not doc["items"]:
            raise ValueError(f"invalid standard documentation for {path}")
        modules[module] = public_rows(path, doc["items"])
    return modules


def fingerprint(rows):
    # Preserve overload multiplicity. Exclude source positions, comments and line endings.
    data = json.dumps(sorted(rows), separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def changes(before, after):
    for name in sorted(before.keys() - after.keys()):
        yield f"removed module {name}"
    for name in sorted(after.keys() - before.keys()):
        yield f"added module {name}"
    for name in sorted(before.keys() | after.keys()):
        left, right = before.get(name, Counter()), after.get(name, Counter())
        lost, added = left - right, right - left
        for side, items in (("-", lost), ("+", added)):
            for kind, symbol, signature in sorted(items.elements()):
                yield f"{side} {name} {kind} {symbol} | {signature}"


def verify(modules, root, report):
    catalog = {}
    for line in CATALOG.read_text(encoding="ascii").splitlines():
        if line.startswith("#"):
            continue
        name, backend, size, digest = line.split("\t")
        if name in catalog:
            raise ValueError(f"duplicate module {name}")
        catalog[name] = backend, int(size), digest
    imports = {line[7:-1] for sample in SAMPLES
               for line in (FIXTURES / (sample + ".goose")).read_text(encoding="utf-8").splitlines()
               if line.startswith("import ")}
    if imports != catalog.keys() - {INTERNAL}:
        raise ValueError(f"unmatched standard imports: {sorted(imports ^ (catalog.keys() - {INTERNAL}))}")
    if modules.keys() != catalog.keys():
        raise ValueError(f"missing modules {sorted(catalog.keys() - modules.keys())}, "
                         f"unexpected modules {sorted(modules.keys() - catalog.keys())}")
    report.append("source | direct native dependency | public declarations | signature SHA-256")
    drift = []
    for name, items in modules.items():
        backend, size, digest = catalog[name]
        source = (root / (name + ".goose")).read_text(encoding="utf-8")
        native = any(line.startswith("extern fn ") for line in source.splitlines())
        if native != (backend != "source"):
            raise ValueError(f"{name}: review native dependency {backend}")
        actual = fingerprint(items.elements())
        count = sum(items.values())
        report.append(f"stdlib/{name}.goose | {backend} | {count} | {actual}")
        if (size, digest) != (count, actual):
            drift.append(name)
    if drift:
        raise ValueError(f"review public signatures in {drift} against stdlib-modules.tsv")


def exercise(bit, project, sample, stage_name, report, *, unavailable=None):
    lock = project / "bit.lock"
    cache = project / (stage_name + "-cache")
    cache.mkdir()
    env = environment(bit, cache)
    flags = ["--locked", "--offline"]
    prefix = f"{stage_name}/{sample}"
    report.append(f"{prefix} check")
    original = lock.read_bytes()
    if unavailable:
        invoke([bit, "check", *flags], project, env, rejection=f"cannot find the module {unavailable}".encode())
        report.append(f"{prefix} requires the new {unavailable} module; retain the old source on the previous toolchain")
    else:
        invoke([bit, "check", *flags], project, env)
        binary = project / (stage_name + bit.suffix)
        expected = [(sample + " ok").encode()]
        for opt in ("-O0", "-O2"):
            jit = dict(env, PATH="", GOOSE_CC=str(cache / "no-compiler"))
            report.append(f"{prefix} {opt} run (JIT)")
            result = invoke([bit, "run", *flags, opt], project, jit)
            if result.stdout.splitlines() != expected or result.stderr:
                raise ValueError(f"{prefix} JIT: {result}")
            report.append(f"{prefix} {opt} build and run (native)")
            invoke([bit, "build", *flags, opt, "-o", binary], project, env)
            result = invoke([binary], project, standalone_environment())
            if result.stdout.splitlines() != expected or result.stderr:
                raise ValueError(f"{prefix} native: {result}")
    if lock.read_bytes() != original:
        raise ValueError(f"{prefix} changed the lock")


def check_contract(bit, stdlib, work, previous, report_file):
    report = [f"Standard library | actual host: {platform.system()} {platform.machine()}",
              "Supported targets: " + ", ".join(RELEASE_TARGETS)]
    work.mkdir()
    try:
        if bit.parent == stdlib.parent:
            shipped = bit.parent / "docs" / CATALOG.name
            if shipped.read_text(encoding="ascii") != CATALOG.read_text(encoding="ascii"):
                raise ValueError(f"{shipped}: packaged catalog differs from the audited source")
        current = stage(bit, stdlib, work / "current")
        old = stage(previous, previous.parent / "stdlib", work / "previous") if previous else None
        identities = {}
        for compiler in (old, current):
            if compiler:
                identity = invoke([compiler, "version"], work, environment(compiler, work / "version-cache"))
                identities[compiler] = identity.stdout.decode().strip()
                report.append(identities[compiler])
        api = inventory(current, current)
        legacy = False
        if old:
            legacy = identities[old].startswith("Sunbit snapshot-039c79b (")
            base = inventory(current if legacy else old, old)
            delta = list(changes(base, api))
            report.append(f"Previous: {len(base)} modules, {sum(sum(c.values()) for c in base.values())} declarations")
            report.extend(delta)
            if legacy:
                rows = [(m, *item) for m, items in base.items() for item in items.elements()]
                if fingerprint(rows) != BASE_039C79B:
                    raise ValueError("039c79b public baseline changed; check the reader and visibility policy")
            if any(line.startswith(("-", "removed")) for line in delta):
                raise ValueError("lost or changed previous public signatures; review migration")
        verify(api, current.parent / "stdlib", report)
        for sample, required in SAMPLES.items():
            project = work / (sample + " project")
            project.mkdir()
            (project / "bit.project").write_text('format = 1;\nname = "smoke";\nentry = "main.goose";\n',
                                                 encoding="ascii")
            shutil.copyfile(FIXTURES / (sample + ".goose"), project / "main.goose")
            # Use the original compiler to lock the shared application. The
            # newer application cannot even resolve imports on 039c79b.
            author = old if old and sample == "core" else current
            invoke([author, "lock", "--offline"], project, environment(author, project / "lock-cache"))
            if old:
                exercise(old, project, sample, "previous", report,
                         unavailable=required if required not in base else None)
            exercise(current, project, sample, "candidate", report)
        report.append(f"PASS: {len(api)} modules, {sum(sum(c.values()) for c in api.values())} public declarations")
    except Exception as error:
        report.append(f"FAIL: {error}")
        raise
    finally:
        text = "\n".join(report) + "\n"
        print(text, end="", flush=True)
        if report_file:
            report_file.write_text(text, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--stdlib", type=Path, help="stdlib source directory for a development build")
    parser.add_argument("--previous-archive", type=Path)
    parser.add_argument("--platform", choices=RELEASE_TARGETS)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    bit = args.exe.resolve()
    if args.platform:
        check_release_target(bit, args.platform)
    with tempfile.TemporaryDirectory(prefix="sunbit stdlib ") as tmp:
        root = Path(tmp)
        previous = None
        if args.previous_archive:
            if not args.platform:
                parser.error("--previous-archive requires --platform")
            from release_preview import previous_package
            _, old = previous_package(args.previous_archive, root / "unpacked", args.platform)
            previous = old / bit.name
            check_release_target(previous, args.platform)
        check_contract(bit, (args.stdlib or bit.parent / "stdlib").resolve(), root / "audit", previous, args.report)


if __name__ == "__main__":
    main()
