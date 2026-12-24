"""Replay raw paired observations. Missing cases never count as zero-cost operations."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

from measure import APPS, LINES, PAYLOAD, PROFILES, RECORDS, REQUESTS, TOOLS, require, workloads


def quantile(values):
    return sorted(values)[(95 * len(values) - 1) // 100]


def positive(n):
    return type(n) is int and n > 0


def checksum(text):
    return isinstance(text, str) and re.fullmatch("[0-9a-f]{64}", text)


def expected(rounds):
    for app in APPS:
        for profile in PROFILES:
            yield app, profile, "cold", "build", 0
            for i in range(rounds):
                yield app, profile, "unchanged", "build", i
                for case in ("startup", "throughput"):
                    yield app, profile, case, "native", i
    for i in range(rounds):
        yield "logq", "dev", "diagnostic", "check", i
        yield "logq", "dev", "repair", "check", i
        yield "logq", "test", "repair", "test", i
        for case in ("leaf", "dependency"):
            for action in ("check", "build", "native", "run"):
                yield "logq", "dev", case, action, i


def validate(data):
    n = data["rounds"]
    require(positive(n) and n <= 1000 and data["format"] == 1, "invalid format or iteration count")
    require(data["inputs"] == dict(lines=LINES, records_sha256=workloads.sha(RECORDS), requests=REQUESTS,
                                   payload_sha256=workloads.sha(PAYLOAD),
                                   tiny_sha256=workloads.sha(workloads.RECORDS.encode())), "unexpected input")
    require(data["files"] and all(checksum(d) for d in data["files"].values()), "bad source fingerprints")
    for name in TOOLS:
        require(checksum(data[name]["compiler_sha256"]) and data[name]["version"], "missing compiler identity")
        require(data["checks"][name + "_logq"] == 22 and data["checks"][name + "_countd"] ==
                ["usage", "STOP 7 3", "STOP 5 0"], "contract check missing")
    artifacts = {}
    for item in data["artifacts"]:
        key = item["tool"], item["app"], item["profile"]
        require(key not in artifacts and positive(item["executable_bytes"]) and not item["external"]
                and item["delivery_bytes"] == item["executable_bytes"] and positive(item["cache_bytes"])
                and checksum(item["binary_sha256"]), f"bad delivery record {key}")
        artifacts[key] = item
    require(set(artifacts) == {(t, a, p) for t in TOOLS for a in APPS for p in PROFILES}, "missing artifacts")

    groups = defaultdict(dict)
    diagnostic_lines = {}
    keys = set(expected(n))
    for row in data["rows"]:
        name, app, profile, case, action, i = (row[k] for k in ("tool", "app", "profile", "case", "action", "pair"))
        logical = "test" if action == "test" else "dev" if action == "run" else profile
        if action in ("test", "run"):
            require(profile == ("jit" if name == "bit" else logical), "wrong execution mode")
        key = app, logical, case, action, i
        require(type(i) is int and key in keys and name in TOOLS and name not in groups[key],
                f"unexpected or duplicate sample {name} {key}")
        groups[key][name] = row
        require(positive(row["wall_ns"]) and positive(row["peak_bytes"]) and type(row["cpu_ns"]) is int
                and row["cpu_ns"] >= 0, f"invalid measurements {key}")
        if case == "throughput" and data["host"]["target"] == "linux-x64":
            require(positive(row.get("wait4_peak_bytes")) and row["peak_bytes"] % 1024 == 0,
                    "Linux throughput requires an independent GNU time peak RSS sample")
        if action in ("native", "run") or case == "diagnostic":
            stamp = row["ready_ns"] if app == "countd" else row["first_ns"]
            # A small command can finish before the pipe reader is scheduled.
            require(positive(stamp), f"invalid first observation {key}")
        expected_code = (1 if name == "bit" else 101) if case == "diagnostic" else 0
        require(row["code"] == expected_code, f"wrong exit code {key}")
        if case == "diagnostic":
            require(positive(row["line"]) and positive(row["first_ns"]), "missing failure position")
            require(diagnostic_lines.setdefault(name, row["line"]) == row["line"],
                    f"inconsistent diagnostic line for {name}")
        if action == "build":
            require(checksum(row["binary_sha256"]), "missing binary digest")
            if case == "cold":
                require(artifacts[name, app, profile]["binary_sha256"] == row["binary_sha256"], "wrong delivery")
            require(type(row["executable_fresh"]) is bool and
                    (not row["executable_fresh"] or name == "rust" and case == "unchanged"), "unexpected cache hit")
            if name == "bit":
                require(row["runtime_fresh"] is (case != "cold"), "unexpected bit runtime rebuild")
                bundled = row.get("runtime_bundled", False)
                require(type(bundled) is bool and (not bundled or case == "cold"),
                        "unexpected bundled runtime")
            else:
                fresh, total = row["fresh_artifacts"], row["artifacts"]
                # The executable itself is one of the compiler artifacts.
                require(positive(total) and type(fresh) is int and 0 <= fresh <= total and
                        (fresh >= 1 if row["executable_fresh"] else fresh < total), "invalid cargo cache counts")
        if action == "test":
            require(row["passed"] == 1, "expected a real test")
        if action in ("native", "run") and app == "logq":
            value = {"leaf": 10002 + i, "dependency": 2 * (30000 + i), "startup": 2, "throughput": 100}[case]
            require(positive(row["first_ns"]) and row["observed"] == value, f"wrong edit or count {key}")
        if action == "native" and app == "countd":
            count = 1 if case == "startup" else REQUESTS
            require(len(row["request_ns"]) == count and all(positive(ns) for ns in row["request_ns"])
                    and positive(row["ready_ns"]), "missing service response")
    require(set(groups) == keys and all(set(pair) == set(TOOLS) for pair in groups.values()), "incomplete pairs")
    for key, pair in groups.items():
        app, profile, case, action, i = key
        if case == "unchanged" and pair["rust"]["executable_fresh"]:
            previous, index = ("unchanged", i - 1) if i else ("cold", 0)
            prior = groups[app, profile, previous, "build", index]["rust"]
            require(pair["rust"]["binary_sha256"] == prior["binary_sha256"],
                    f"cached binary changed {key}")
        if action != "native":
            continue
        for name, row in pair.items():
            if case in ("startup", "throughput"):
                binary = artifacts[name, app, profile]
            else:
                binary = groups[app, profile, case, "build", i][name]
            require(binary["binary_sha256"] == row["binary_sha256"], f"wrong executable {name} {key}")
    return artifacts, groups


def render(data):
    artifacts, pairs = validate(data)
    host = data["host"]
    lines = [f"# SUNB-151 · {host['target']}", "",
             f"{host['system']} · {host['cpu']} · {data['at']}", "",
             data["bit"]["version"] + " · " + data["rust"]["version"].splitlines()[0], "",
             f"{data['rounds']} 次热测，冷构建每组一次。少于 20 对时只用于短程对照。"
             "每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。"
             "每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。", "",
             "## 编译、诊断与首次有效输出", "",
             "| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |",
             "| --- | --- | --- | --- | ---: | ---: | ---: |"]
    def summary(values):
        return f"{median(values) / 1e6:.3f} / {quantile(values) / 1e6:.3f}"
    batches = defaultdict(list)
    for key in expected(data["rounds"]):
        batches[key[:-1]].append(pairs[key])
    for (app, profile, case, action), pairs in batches.items():
        if case == "throughput":
            continue
        if case == "diagnostic" or action in ("run", "native"):
            metric = "ready_ns" if app == "countd" else "first_ns"
        else:
            metric = "wall_ns"
        left, right = [[pair[tool][metric] for pair in pairs] for tool in TOOLS]
        diff = median(a - b for a, b in zip(left, right))
        if action in ("test", "run"):
            profile = "JIT / " + profile
        if case == "cold" and pairs[0]["bit"].get("runtime_bundled"):
            case = "cold (bit SDK 预编运行时)"
        lines.append(f"| {app} | {profile} | {case} | {action} | {summary(left)} | {summary(right)} | {diff / 1e6:+.3f} |")

    rss_note = ("Linux 峰值由 GNU time 复跑同一负载记录，吞吐和延迟取无包装器的原始轮。"
                if host["target"] == "linux-x64" else "")
    lines.extend(["", "## 运行与交付", "",
                  "logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，"
                  "单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。" + rss_note, "",
                  "| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |",
                  "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for app in APPS:
        for profile in PROFILES:
            for tool in TOOLS:
                rows = [p[tool] for p in batches[app, profile, "throughput", "native"]]
                builds = [p[tool] for p in batches[app, profile, "unchanged", "build"]]
                if app == "countd":
                    requests = [ns for row in rows for ns in row["request_ns"]]
                    rate = median(REQUESTS * 1e9 / sum(row["request_ns"]) for row in rows)
                    latency = f"{quantile(requests) / 1e6:.3f}"
                else:
                    rate = median(LINES * 1e9 / row["wall_ns"] for row in rows)
                    latency = "—"
                cpu = median(row["cpu_ns"] for row in rows) / 1e6
                rss = median(row["peak_bytes"] for row in rows) / (1 << 20)
                total = artifacts[tool, app, profile]["delivery_bytes"]
                hits = sum(row["executable_fresh"] for row in builds)
                lines.append(f"| {app} | {profile} | {tool} | {rate:.0f} | {latency} | {cpu:.3f} | {rss:.2f} | "
                             f"{total} | {hits}/{len(builds)} |")
    lines.extend(["", "## 本机安装文件", "",
                  f"bit 解包目录 {data['bit']['installed_bytes'] or '未提供独立 SDK'}，"
                  f"Rust sysroot {data['rust']['installed_bytes']}，单位为字节。"
                  "两边预装内容不同，均不计外部工具和依赖缓存。"])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, nargs="+")
    print("\n\n".join(render(json.loads(path.read_bytes())) for path in parser.parse_args().samples))
