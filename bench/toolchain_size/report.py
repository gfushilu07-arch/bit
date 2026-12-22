"""Replay four pairs of download, installation and cold run measurements."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import zlib

from package import ACCEPTED, RELEASE_TARGETS, VERSION, pack, stats, unpack
from minimal_inventory import (check_manifest, check_minimal, digest, expected_files, minimal_name,
                               verify_files)
from release_preview import rollback_asset


def require(condition, message):
    if not condition:
        raise ValueError(message)


def total(row):
    return sum(item["files"] for item in row["groups"].values())


def validate(target, pair, host):
    full, minimal = pair["full"], pair["minimal"]
    require(full["sha256"] == ACCEPTED[VERSION][1][target], "unexpected full archive")
    driver = "bit.exe" if target == "windows-x64" else "bit"
    core = {driver, "LICENSE", "licenses", "README.md", "stdlib", "tcclib"}
    require(set(minimal["groups"]) == core, "unexpected minimal layout")
    for mode in ("full", "minimal"):
        row = pair[mode]
        for item in row["groups"].values():
            require(set(item) == {"files", "installed", "deflate"} and
                    all(type(n) is int and n > 0 for n in item.values()), "invalid component size")
        require(sum(g["installed"] for g in row["groups"].values()) == row["installed"],
                "inconsistent installation total")
    for group in (driver, "LICENSE", "stdlib", "tcclib"):
        require(full["groups"][group] == minimal["groups"][group], f"changed {group}")
    for key in ("download", "normalized", "installed"):
        require(all(type(row[key]) is int for row in (minimal, full)) and 0 < minimal[key] < full[key],
                f"invalid comparison for {key}")
    require(minimal["normalized"] == minimal["download"], "unexpected repack size")
    require(host["version"] == VERSION and host["target"] == target and host["system"] and
            host["files"] == total(minimal) and host["sha256"] == minimal["sha256"] and
            re.fullmatch(r"[a-f0-9]{64}", host["sha256"]), "host does not match archive")
    require(len(host["trials"]) == 2, "expected two cold trials")
    for trial in host["trials"]:
        require(set(trial) == {"full", "minimal"}, "incomplete pair")
        for row in trial.values():
            require(set(row) == {"cache_bytes", "project_bytes"} and
                    all(type(n) is int and n >= 0 for n in row.values()), "invalid cold run bytes")


def verify_archives(assets, packages, target, pair):
    """Check the recorded bytes and exercise every single-member omission."""
    dirname, name = rollback_asset(VERSION, target)
    full = assets / name
    small = packages / minimal_name(VERSION, target)
    check_minimal(small, full, VERSION, target)
    expected = expected_files(full, VERSION, target)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        unpack(full, work)
        unpack(small, work)
        normal = work / name
        pack(work / dirname, normal)
        folder = work / f"sunbit-minimal-{VERSION}-{target}"
        require(stats(work / dirname, full, normal) == pair["full"], "full archive measurements differ")
        require(stats(folder, small, small) == pair["minimal"], "minimal archive measurements differ")
        actual = {}
        for path in folder.rglob("*"):
            if path.is_file():
                with path.open("rb") as src:
                    actual[path.relative_to(folder).as_posix()] = digest(src)
        verify_files(expected, actual)
        for path in expected:
            partial = actual.copy()
            del partial[path]
            try:
                verify_files(expected, partial)
            except ValueError:
                continue
            raise ValueError(f"accepted removal of {path}")


def render(directory, assets=None, packages=None):
    data = json.loads((directory / "sizes.json").read_text(encoding="utf-8"))
    require(data["version"] == VERSION and set(data["targets"]) == set(RELEASE_TARGETS),
            "expected the four accepted targets")
    if assets is not None:
        require(data["zlib"] == zlib.ZLIB_RUNTIME_VERSION, "use the recorded zlib for byte comparisons")
        check_manifest(packages, VERSION, RELEASE_TARGETS)
    lines = [f"# 工具链体积 · `{VERSION}`", "",
             f"单位为字节。箭头左侧为完整包，右侧为精简包。统一重打包使用 zlib {data['zlib']}。", "",
             "| 目标 | 原归档 → 精简归档 | 统一重打包后 | 安装文件总量 | 文件数 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    runs = ["", "## 初始化后首次运行", "",
            "每格是两轮独立试验，每轮以 `缓存 / 工程` 表示新增的文件字节。", "",
            "| 目标 | 完整包 | 精简包 |", "| --- | ---: | ---: |"]
    manifest = []
    for target in RELEASE_TARGETS:
        pair = data["targets"][target]
        host = json.loads((directory / f"{target}.json").read_text(encoding="utf-8"))
        validate(target, pair, host)
        full, small = pair["full"], pair["minimal"]
        manifest.append(f"{small['sha256']}  {minimal_name(VERSION, target)}")
        if assets is not None:
            verify_archives(assets, packages, target, pair)
        sizes = []
        for field in ("download", "normalized", "installed"):
            a, b = full[field], small[field]
            sizes.append(f"{a:,} → {b:,} (−{1 - b/a:.1%})")
        lines.append(f"| {target} | {' | '.join(sizes)} | {total(full)} → {total(small)} |")
        cold = [", ".join(f"{t[k]['cache_bytes']} / {t[k]['project_bytes']}" for t in host["trials"])
                for k in ("full", "minimal")]
        runs.append(f"| {target} | {' | '.join(cold)} |")
    require((directory / "SHA256SUMS").read_text(encoding="ascii").splitlines() == manifest,
            "recorded minimal checksums differ")
    return "\n".join(lines + runs) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path(__file__).with_name("results"))
    parser.add_argument("--assets", type=Path, help="recheck actual full archives")
    parser.add_argument("--packages", type=Path, help="recheck actual minimal archives")
    args = parser.parse_args()
    if bool(args.assets) != bool(args.packages):
        parser.error("provide both --assets and --packages")
    print(render(args.results, args.assets, args.packages), end="")


if __name__ == "__main__":
    main()
