"""Markdown summaries for validated paired edit/build records."""
from collections import defaultdict
from statistics import median

TOOLS = ("previous", "candidate")
CASES = ("cold", "unchanged", "leaf", "dependency", "error", "repair")
OPS = ("check", "run", "build-O0", "start-O0", "build-O2", "start-O2")
PHASES = ("probe", "compile", "link", "compile_link")


def _ms(ns):
    return f"{ns / 1_000_000:.3f}"


def _summary(rows, metric):
    values = sorted(r[metric] for r in rows)
    # ceil(0.95 * n) in one-based ranks.
    p95 = values[(95 * len(values) - 1) // 100]
    peak = median(r["peak_bytes"] for r in rows)
    return f"{_ms(median(values))} | {_ms(p95)} | {peak / (1 << 20):.2f}"


def _stages(rows):
    # Aggregate each command before taking medians. In particular, a
    # combined compiler/linker invocation cannot be split after the fact.
    elapsed = []
    for row in rows:
        parts = dict.fromkeys(PHASES, 0)
        for call in row["cc"]:
            parts[call["phase"]] += call["ns"]
        host = sum(parts.values())
        elapsed.append((*parts.values(), host, row["wall_ns"] - host, 100 * host / row["wall_ns"]))
    return [median(column) for column in zip(*elapsed)]


def _sizes(rows):
    def sizes(row):
        app = row["artifact"]
        deps = sum(app["dependencies"].values())
        return app["bytes"], deps, app["bytes"] + deps, row["cache_bytes"]

    return " | ".join(str(median(c)) for c in zip(*(sizes(r) for r in rows)))


def render(data):
    """Render a validated run. Keep trial pairing independent of file order."""
    groups = defaultdict(lambda: {tool: {} for tool in TOOLS})
    for row in data["rows"]:
        if row["case"] == "prepare":
            continue
        group = groups[row["case"], row["app"], row["op"]][row["tool"]]
        if row["pair"] in group:
            raise ValueError("duplicate timing sample")
        group[row["pair"]] = row

    report = [f"# Edit and build measurements · {data['target']}", "",
              "| Tool | Version | Archive bytes | Installed bytes |", "| --- | --- | ---: | ---: |"]
    for tool in TOOLS:
        t = data["tools"][tool]
        report.append(f"| {tool} | {t['version']} | {t['archive_bytes']} | {t['installed_bytes']} |")
    if data["rounds"] < 20 or any(len(g["previous"]) < 20 for (case, _, _), g in groups.items()
                                  if case in ("leaf", "dependency")):
        report.extend(["", "**Smoke run only.** A hot edit baseline needs at least 20 pairs per group."])

    report.extend(["", "## Paired observations", "",
                   "Times are in ms. P95 uses nearest rank. Δ is the median of candidate minus previous "
                   "within each pair. Peak is the median wait4 peak RSS in MiB. First measures arrival "
                   "of the first complete line or countd READY. Start measures the first launch of a "
                   "newly built program. Error rows measure time to rejection."])
    stages = []
    sizes = []
    section = None
    for case, app, op in sorted(groups, key=lambda k: (CASES.index(k[0]), k[1], OPS.index(k[2]))):
        previous, candidate = (groups[case, app, op][tool] for tool in TOOLS)
        if previous.keys() != candidate.keys():
            raise ValueError(f"incomplete pair in {app} {case} {op}")
        if case != section:
            section = case
            report.extend(["", f"### {case}", "",
                           "| App | Command | Clock | Pairs | Previous median | P95 | Peak "
                           "| Candidate median | P95 | Peak | Paired Δ |",
                           "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        first = case != "error" and (op == "run" or op.startswith("start-"))
        metric = "first_ns" if first else "wall_ns"
        delta = median(candidate[i][metric] - previous[i][metric] for i in previous)
        report.append(f"| {app} | {op} | {'first' if first else 'wall'} | {len(previous)} | "
                      f"{_summary(previous.values(), metric)} | {_summary(candidate.values(), metric)} | "
                      f"{_ms(delta)} |")
        if op.startswith("build-") and case in ("leaf", "dependency"):
            rows = candidate.values()
            stages.append((median(r["wall_ns"] for r in rows), app, case, op, len(rows), _stages(rows)))
        if op.startswith("build-") and case == "cold":
            for tool, samples in (("previous", previous), ("candidate", candidate)):
                sizes.append(f"| {app} | {op} | {tool} | {len(samples)} | {_sizes(samples.values())} |")

    if stages:
        report.extend(["", "## Candidate hot builds", "",
                       "Sorted by descending median wall time in ms. Each phase sums calls per build. "
                       "Host totals include probes. Other covers everything outside host calls, "
                       "including compiler work and process overhead. Host share is the median of the "
                       "individual host / wall ratios. Each median is independent.", "",
                       "| App | Edit | Command | N | Wall | Probe | Compile | Link | Compile + link | Host | Other | Host share |",
                       "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for wall, app, edit, op, n, parts in sorted(stages, key=lambda s: -s[0]):
            report.append(f"| {app} | {edit} | {op} | {n} | {_ms(wall)} | "
                          + " | ".join(map(_ms, parts[:-1])) + f" | {parts[-1]:.1f}% |")
    if sizes:
        report.extend(["", "## Cold build sizes", "",
                       "Median bytes. Delivery includes the executable and required non-system dependencies.", "",
                       "| App | Command | Tool | N | Executable | Dependencies | Delivery | First build cache |",
                       "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |", *sizes])
    return "\n".join(report) + "\n"
