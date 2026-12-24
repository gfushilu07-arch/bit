"""Verify raw countd-ab-1 measurements and recalculate the comparison."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from countd_ab import VARIANTS, runtime_source, summary
from report import checksum, positive, quantile
from runner import PAYLOAD, require


def validate(data):
    require(data["format"] == "countd-ab-1" and positive(data["rounds"])
            and positive(data["requests"]), "invalid countd run")
    require(data["payload_bytes"] == len(PAYLOAD) and data["payload_sha256"] == sha256(PAYLOAD).hexdigest(),
            "unexpected TCP payload")
    require(data["before"]["cc"] == data["after"]["cc"], "system compiler changed")
    for name in VARIANTS:
        require(data["checks"][name] == ["usage", "STOP 7 3", "STOP 5 0"]
                and checksum(data[name]["compiler_sha256"]), "missing preflight or compiler")
    rows, requests = data["rows"], data["requests"]
    for index, row in enumerate(rows):
        name = row["variant"]
        tool = "rust" if name == "rust" else "bit"
        for stage in ("cold", "unchanged"):
            b = row[stage]
            require((b["code"], b["case"], b["pair"], b["tool"], b["app"], b["profile"], b["action"]) ==
                    (0, stage, index // 3, tool, "countd", "release", "build")
                    and positive(b["wall_ns"]) and checksum(b["binary_sha256"]), "invalid build")
        require(row["runtime"] == runtime_source(row["cold"], row["unchanged"]), "runtime origin")
        if name == "after" and data["require_bundled"]:
            require(row["runtime"] == "bundled", "SDK object missing")
        app = row["delivery"]
        require((app["tool"], app["app"], app["profile"]) == (tool, "countd", "release")
                and app["binary_sha256"] == row["cold"]["binary_sha256"] and not app["external"]
                and positive(app["delivery_bytes"]) and app["delivery_bytes"] == app["executable_bytes"],
                "mismatched delivery")
        tcp = row["tcp"]
        ns = tcp["request_ns"]
        require(tcp["code"] == 0 and len(ns) == requests and all(map(positive, ns))
                and tcp["p95_ns"] == quantile(ns) and tcp["requests_per_second"] == requests * 1e9 / sum(ns)
                and tcp["wall_ns"] >= sum(ns) and tcp["cpu_ns"] >= 0, "invalid traffic")
    require(data["summary"] == summary(rows, data["rounds"], requests), "summary mismatch")


def render(data):
    validate(data)
    lines = ["| 版本 | 冷构建 ms | 未改动 ms | 请求/s | P95 ms | CPU µs/请求 | 交付 B |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name in VARIANTS:
        m = data["summary"][name]
        cpu = median(r["tcp"]["cpu_ns"] for r in data["rows"] if r["variant"] == name)
        lines.append(f"| {name} | {m['cold_ms']:.1f} | {m['unchanged_ms']:.1f} | "
                     f"{m['requests_per_second']:.0f} | {m['p95_ms']:.3f} | "
                     f"{cpu / data['requests'] / 1000:.1f} | {m['delivery_bytes']:.0f} |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    for path in parser.parse_args().files:
        print(path)
        print(render(json.loads(path.read_text(encoding="utf-8"))))
