"""Validate a complete pairing and compute deployment sizes and wall-time medians."""
import argparse
import json
from pathlib import Path
import re
from statistics import median

from probe import flags, workloads

SYSTEMS = {"macos-arm64": ("darwin", "Mach-O"), "macos-x64": ("darwin", "Mach-O"),
           "linux-x64": ("linux", "ELF"), "windows-x64": ("win32", "PE")}
EXPECTED = {
    "hello": ("Hello, Sunbit!\n", ""),
    "logq": ("100000\n", "records.jsonl:3: expected a JSON object\n"),
    "countd": ("STOP 1 0\n", "usage: countd [positive-request-count]\n"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value, minimum=1):
    return type(value) is int and value >= minimum


def schedule(rounds):
    for pair in range(rounds):
        for index, app in enumerate(workloads.BASE):
            modes = ("default", "small")
            for mode in (modes if (index + pair) % 2 == 0 else reversed(modes)):
                yield app, mode, pair


def validate(data):
    require(number(data["format"]) and data["format"] == 1 and data["revision"] == workloads.REV
            and data["fixtures"] == workloads.BASE
            and re.fullmatch("[a-f0-9]{64}", data["bit"]), "changed inputs")
    require(all(isinstance(data["host"].get(k), str) and data["host"][k].strip()
                for k in ("compiler", "version", "os")), "incomplete host description")
    system, kind = SYSTEMS[data["target"]]
    rounds = data["rounds"]
    rows = data["samples"]
    require(number(rounds) and len(rows) == rounds * 6, "incomplete blocks")
    generated, runtimes, imports, identities = {}, {}, {}, {}
    bundled = {}
    for row, (app, mode, pair) in zip(rows, schedule(rounds), strict=True):
        require((row["app"], row["mode"], row["pair"]) == (app, mode, pair)
                and number(row["pair"], 0), "missing, duplicate or reordered sample")
        cf, ld = flags(mode == "small" and system != "darwin", mode == "small", system)
        require(row["flags"] == [cf, cf + ld], "wrong compiler flags")
        require(all(number(row[k]) for k in ("generated_c", "runtime_object", "build_ns"))
                and number(row["separate_symbols"], 0) and row["separate_symbols"] == 0,
                "missing build measurements or unexpected symbol file")
        require(generated.setdefault(app, row["generated_c"]) == row["generated_c"],
                "generated source size changed between paired builds")
        config = "default" if system == "darwin" else mode
        sdk = row.get("runtime_bundled", False)
        require(isinstance(sdk, bool) and (not sdk or (system != "win32" and config == "default"))
                and bundled.setdefault(config, sdk) == sdk, "inconsistent runtime origin")
        require(runtimes.setdefault(config, row["runtime_object"]) == row["runtime_object"],
                "runtime object size changed within a configuration")
        variants = row["variants"]
        require(set(variants) == ({"original"} if kind == "PE" else {"original", "stripped"}),
                "inconsistent stripping")
        for name, binary in variants.items():
            require(binary["format"] == kind and number(binary["entry"]) and binary["debug"] is False
                    and number(binary["exports"], 0) and number(binary["symbols"], 0)
                    and binary["external"] == {} and binary["imports"] == sorted(set(binary["imports"]))
                    and binary["imports"] and all(isinstance(lib, str) and lib for lib in binary["imports"]),
                    "incomplete binary inspection")
            require(number(binary["bytes"]) and number(binary["total"]) and binary["total"] == binary["bytes"]
                    and re.fullmatch("[a-f0-9]{64}", binary["sha256"]), "wrong delivery accounting")
            require(binary["bytes"] >= 64 and (kind != "Mach-O" or binary["entry"] < binary["bytes"]),
                    "impossible executable size or entry offset")
            require(imports.setdefault(app, binary["imports"]) == binary["imports"],
                    "system dependencies changed between builds")
            metadata = tuple(binary[k] for k in ("bytes", "entry", "imports", "exports", "symbols"))
            require(identities.setdefault(binary["sha256"], metadata) == metadata,
                    "one binary digest has inconsistent metadata")
            if name == "stripped":
                orig = variants["original"]
                require(all(orig[k] == binary[k] for k in ("entry", "imports", "exports"))
                        and binary["symbols"] < orig["symbols"], "strip changed program or retained symbols")
            if kind == "PE":
                require(binary["symbols"] == 0, "unexpected COFF symbol table")
            for phase in ("first", "repeat"):
                result = binary[phase]
                require((result["output"], result["failure"]) == EXPECTED[app]
                        and number(result["start_ns"]) and number(result["run_ns"]), "invalid run")
                if app == "hello":
                    require(result["start_ns"] == result["run_ns"], "hello uses one timed command")


def render(data):
    validate(data)
    host = data["host"]

    def size(variants):
        return str(median(v["total"] for v in variants)).removesuffix(".0")

    lines = [f"## {data['target']} · {host['compiler']} {host['version']} · {data['rounds']} 轮",
             "", "| 应用 | 模式 | 交付 B | 剥离后 B | 冷构建 ms | 首启 ms | 再启 ms | 再次运行 ms |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for app in workloads.BASE:
        for mode in ("default", "small"):
            group = [r for r in data["samples"] if r["app"] == app and r["mode"] == mode]
            originals = [r["variants"]["original"] for r in group]
            stripped = "—" if data["target"] == "windows-x64" else size(
                r["variants"]["stripped"] for r in group)
            durations = [median(r["build_ns"] for r in group)]
            for phase, metric in (("first", "start_ns"), ("repeat", "start_ns"), ("repeat", "run_ns")):
                durations.append(median(r[phase][metric] for r in originals))
            label = mode + (" (SDK 预编运行时)" if group[0].get("runtime_bundled") else "")
            lines.append(f"| {app} | {label} | {size(originals)} | {stripped} | " +
                         " | ".join(f"{ns / 1e6:.3f}" for ns in durations) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, nargs="+")
    print("\n\n".join(render(json.loads(path.read_bytes())) for path in parser.parse_args().samples))
