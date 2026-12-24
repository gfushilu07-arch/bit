r"""SUNB-179. Compare two native bit builds and Rust on identical finite countd traffic.

From the repo root with the same prerequisites as measure.py, run
    cargo fetch --locked --manifest-path bench/rust_compare/Cargo.toml
    python3 -B bench/rust_compare/countd_ab.py --before old/bit --after new/bit \
        --rounds 6 --requests 512 --output build/countd.json

Cold means an empty build cache, retaining installed SDK files, Cargo registry
sources and the OS file cache. Use --require-bundled to test a provisioned SDK.
"""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from report import positive, quantile
from measure import Project, digest, metadata, prepare, sources, standalone_environment
from runner import PAYLOAD, REQUESTS, ROOT, countd_contract, require, timed

VARIANTS = ("before", "after", "rust")


def order(index):
    # Balance each position in three rounds, and all six permutations in six.
    names = VARIANTS if index % 6 < 3 else VARIANTS[::-1]
    i = index % 3
    return names[i:] + names[:i]


def fingerprints():
    extra = (Path(__file__).resolve(), ROOT / "test/countd_service.py",
             ROOT / "test/countd_concurrency.py", Path(__file__).with_name("report.py").resolve())
    return sources() | {p.relative_to(ROOT).as_posix(): digest(p) for p in extra}


def cold_project(name, bits, work, index):
    root = work / name
    root.mkdir()
    prepare(root)
    project = Project("rust" if name == "rust" else "bit", "countd", root, bits.get(name), "release")
    require(not project.cache.exists() and not project.exe.exists(), "cold build requires an empty cache")
    cold = project.build("cold", index)
    native, artifact = project.deploy()
    require(artifact["binary_sha256"] == cold["binary_sha256"], "wrong cold binary")
    return project, native, artifact, cold


def runtime_source(cold, warm):
    require(cold["executable_fresh"] is False, "unexpected cold executable hit")
    if cold["tool"] == "rust":
        require(cold["fresh_artifacts"] == 0 and warm["executable_fresh"] is True
                and warm["fresh_artifacts"] == warm["artifacts"]
                and cold["binary_sha256"] == warm["binary_sha256"], "unexpected Cargo cache behavior")
        return "rust"
    require(cold["runtime_fresh"] is False and warm["runtime_fresh"] is True
            and warm.get("runtime_bundled", False) is False and warm["executable_fresh"] is False,
            "unexpected bit cache behavior")
    bundled = cold.get("runtime_bundled", False)
    require(isinstance(bundled, bool), "invalid runtime origin")
    return "bundled" if bundled else "compiled"


def build(name, bits, work, index):
    project, native, artifact, cold = cold_project(name, bits, work, index)
    warm = project.build("unchanged", index)
    source = runtime_source(cold, warm)
    return native, dict(variant=name, runtime=source, cold=cold, unchanged=warm, delivery=artifact)


def traffic(native, expected_sha, requests):
    # Exercise the relocated cold artifact, never a warm relink. The same runner
    # validates the wire payload, response, EOF, STOP count, stderr and exit code.
    env = standalone_environment()
    timed([native, "1"], native.parent, env, requests=1)
    tcp, _, _, _ = timed([native, str(requests)], native.parent, env, requests=requests)
    require(digest(native) == expected_sha, "native binary changed")
    latencies = tcp["request_ns"]
    require(len(latencies) == requests and all(map(positive, latencies)), "invalid TCP sample")
    # wait4 on Linux may report the pre-exec interpreter's high-water mark.
    tcp.pop("peak_bytes")
    tcp.update(requests_per_second=requests * 1e9 / sum(latencies), p95_ns=quantile(latencies))
    return tcp


def summary(rows, rounds, requests):
    require([r["variant"] for r in rows] == [name for i in range(rounds) for name in order(i)],
            "missing or out-of-order samples")
    result = {}
    for name in VARIANTS:
        samples = [r for r in rows if r["variant"] == name]
        require(len({s["runtime"] for s in samples}) == 1, "mixed runtime sources")
        delays = [ns for s in samples for ns in s["tcp"]["request_ns"]]
        require(all(len(s["tcp"]["request_ns"]) == requests for s in samples), "incomplete TCP sample")
        result[name] = dict(
            runtime=samples[0]["runtime"],
            cold_ms=median(s["cold"]["wall_ns"] for s in samples) / 1e6,
            unchanged_ms=median(s["unchanged"]["wall_ns"] for s in samples) / 1e6,
            requests_per_second=median(requests * 1e9 / sum(s["tcp"]["request_ns"]) for s in samples),
            p95_ms=quantile(delays) / 1e6,
            delivery_bytes=median(s["delivery"]["delivery_bytes"] for s in samples))
    return result


def compare(bits, work, rounds, requests, require_bundled):
    files = fingerprints()
    details = {}
    for name, bit in bits.items():
        with TemporaryDirectory(dir=work) as tmp:
            details[name] = metadata(bit, Path(tmp))
    a, b = details["before"], details["after"]
    require(a["bit"]["cc"] == b["bit"]["cc"] and a["rust"] == b["rust"], "toolchain changed")
    data = dict(format="countd-ab-1", at=a["at"], host=a["host"], revision=a["revision"],
                before=a["bit"], after=b["bit"], rust=a["rust"], files=files, checks={},
                require_bundled=require_bundled, rounds=rounds, requests=requests, payload_bytes=len(PAYLOAD),
                payload_sha256=hashlib.sha256(PAYLOAD).hexdigest(), rows=[])
    # Preflight is a throwaway build. It primes all compilers and OS caches
    # equally without lending any build artifacts to a measured invocation.
    for name in VARIANTS:
        print("preflight", name, flush=True)
        with TemporaryDirectory(dir=work) as tmp:
            _, native, _, cold = cold_project(name, bits, Path(tmp), -1)
            if name == "after" and require_bundled:
                require(cold.get("runtime_bundled") is True, "expected a bundled runtime")
            countd_contract(native, native.parent, standalone_environment())
            data["checks"][name] = ["usage", "STOP 7 3", "STOP 5 0"]
    for i in range(rounds):
        print(f"round {i+1}/{rounds}", *order(i), flush=True)
        with TemporaryDirectory(dir=work) as tmp:
            # Keep the three traffic samples adjacent. Compiling between them
            # would put each server under a different preceding compiler load.
            programs = [build(name, bits, Path(tmp), i) for name in order(i)]
            for native, row in programs:
                if row["variant"] == "after" and require_bundled:
                    require(row["runtime"] == "bundled", "expected a bundled runtime")
                row["tcp"] = traffic(native, row["cold"]["binary_sha256"], requests)
                data["rows"].append(row)
    require(files == fingerprints(), "benchmark sources changed during run")
    for name, path in bits.items():
        require(data[name]["compiler_sha256"] == digest(path), f"{name} compiler changed during run")
    data["summary"] = summary(data["rows"], rounds, requests)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--requests", type=int, default=REQUESTS, help="sequential requests per program per round")
    parser.add_argument("--require-bundled", action="store_true", help="require an SDK runtime for --after")
    args = parser.parse_args()
    require(1 <= args.rounds <= 100 and 1 <= args.requests <= 16384, "expected 1–100 rounds and 1–16384 requests")
    require(not args.output.exists(), "output must be a new file")
    bits = dict(before=args.before.resolve(strict=True), after=args.after.resolve(strict=True))
    with TemporaryDirectory(prefix="countd-ab-") as tmp:
        data = compare(bits, Path(tmp).resolve(), args.rounds, args.requests, args.require_bundled)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    main()
