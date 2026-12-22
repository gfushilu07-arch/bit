"""Reconstruct the three conversations and verify the separate tool controls."""
import ast
from collections import Counter
import operator
import re
from statistics import median

from cases import ENTRY, SOURCES
from evidence import digest, edit, encode, grade, initial, model_answer, probe_args, require, snapshot
from oracle import EXPECTED, PROBES
from trial import ARMS, BUDGET, CACHES, IDENTIFIERS, PLAN, messages, parse_turn, size


def natural(n):
    return type(n) is int and n >= 0


def check_manual(record):
    for field in ("elapsed_ms", "commands", "bytes"):
        require(natural(record[field]) and record[field] > 0, "invalid manual counters")
    require(type(record["exit_code"]) is int, "missing exit status")


def control(row):
    key, arm = row["case"], row["arm"]
    result = row["result"]
    line, watch = PROBES[key]
    if arm == "interactive":
        check_manual(result)
        view = result
        pairs, received = result["pairs"], result["received"]
        # Setup (including the delimiter), inspect, next, inspect, continue, quit.
        # Both fixed stops have readable locals, so neither inspection can be skipped.
        require(natural(pairs) and pairs == 6 and result["commands"] == 15 and
                natural(received) and 0 < received < result["bytes"], "invalid exchange counters")
        commands, total, ms = result["commands"], result["bytes"], result["elapsed_ms"]
    else:
        view = snapshot(result, SOURCES[key], line, watch)
        require(view["outcome"] == "observed", "missing fixed probe")
        commands, pairs, received = 1, 1, size(result["stdout"])
        total = size("bit " + " ".join(result["command"]) + "\n") + size(result["stdout"])
        ms = result["ms"]
    expected = [dict(line=line+i, values=values) for i, values in enumerate(EXPECTED[key])]
    require(view["stops"] == expected and view["exit_code"] == int(key in "ab"), "control diverged")
    return dict(commands=commands, pairs=pairs, received=received, bytes=total, ms=ms, correct=True)


def verify_stops(key, view, plan):
    """Reject cross-fixture evidence, including a value before initialization."""
    stops = view["stops"]
    if stops:
        require(key != "c" and stops[0]["line"] == plan["line"] and len(stops) <= 2,
                "unmatched first stop")
    if len(stops) == 2:
        successors = {4: (5,), 5: (6,), 6: (9, 10), 9: (10,)}
        if key in ("d", "e"):
            successors[10] = (11,)  # Closing brace on the native success path.
        require(stops[1]["line"] in successors.get(plan["line"], ()), "unexpected step")
    for stop in stops:
        line = stop["line"]
        require(line in (4, 5, 6, 9, 10, 11), "outside fixture")
        available = {4: dict(qty="6", price="8"), 5: EXPECTED[key][0], 6: EXPECTED[key][1]}.get(line, {})
        require(all(n in plan["watch"].split(",") and available.get(n) == value and isinstance(value, str)
                    for n, value in stop["values"].items()), "wrong observed value")
    if view["exit_code"] is not None:
        require(key != "c" and type(view["exit_code"]) is int and view["exit_code"] == int(key in "ab"),
                "unexpected native exit")


def check_arithmetic(source, held):
    # Independently challenge claimed passes. Never eval, import or run a
    # model response on replay. Only inspect the immutable fixture's two
    # assignments after evidence.edit has checked the expression grammar.
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}

    def value(node, env):
        if isinstance(node, ast.Name):
            return env[node.id]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand, env)
        return ops[type(node.op)](value(node.left, env), value(node.right, env))

    for qty, price in ([(6, 8), (1, 15), (3, 17), (8, 3)] if held else [(6, 8)]):
        env = dict(qty=qty, price=price)
        for line in source.splitlines()[3:5]:
            target, rhs = line.strip()[4:-1].split(" = ", 1)
            if line == SOURCES["d"].splitlines()[3]:
                # The original JIT command supplies a .goose path. An edit
                # downstream may compensate without locating the actual fault.
                env["units"] = qty
                continue
            require("prcie" not in rhs, "unchanged compilation failure")
            env[target] = value(ast.parse(rhs, mode="eval").body, env)
        require(env["total"] == (qty - 1) * price, "test report contradicts arithmetic")


class Incomplete(Exception):
    """The last model request or debugger operation failed during collection."""


def conversation(row, base, identifiers):
    key, arm = row["case"], row["arm"]
    turns = iter(row["turns"])

    def read(stage, context=""):
        turn = next(turns, None)
        if turn is None:
            raise Incomplete
        prompt, fields = messages(base, arm, stage, context)
        require(turn["prompt"] == digest(prompt) and turn["sent"] == size(prompt), "wrong prompt")
        try:
            decision = parse_turn(turn["raw"], fields)
        except ValueError:
            require(stage == len(row["turns"]) - 1, "continued after broken response")
            raise Incomplete from None
        if identifiers and fields == PLAN:
            require(re.fullmatch(IDENTIFIERS, model_answer(turn["raw"], fields)["watch"]),
                    "reply outside the identifier grammar")
        return decision

    plan = read(0)
    context = "First decision: " + encode(plan)
    args = None
    probe, view = "none", dict(stops=[], exit_code=None)
    if arm != "logs":
        try:
            args = probe_args(plan["line"], plan["watch"])
        except ValueError:
            args = None
        if args is None:
            probe = "invalid_request"
            context += "\nInvalid debugger request."
        else:
            require(row["probe_input"] == digest(SOURCES[key] + encode(args)), "wrong probe identity")
            if arm == "snapshot":
                if "debug" not in row and len(row["turns"]) == 1:
                    raise Incomplete
                view = snapshot(row["debug"], SOURCES[key], plan["line"], plan["watch"])
                probe = view["outcome"]
                context += "\nNative debug: " + encode(view)
            else:
                probe = "unavailable"
    if arm == "step" and probe != "invalid_request":
        if "first" in row:
            verify_stops(key, dict(stops=[row["first"]], exit_code=None), plan)
            note = read(1, context + "\nNative stop: " + encode(row["first"]))
        else:
            note = read(1, context + "\nNo native stop was available.")
        if "manual" in row:
            result = row["manual"]
            check_manual(result)
            require(result["stops"] and row["first"] == result["stops"][0] and
                    (note["step"] or len(result["stops"]) == 1), "step mismatch")
            view = dict(stops=result["stops"], exit_code=result["exit_code"])
            context += "\nNative debug: " + encode(view)
            probe = "observed"
        else:
            context += "\nNo verified native execution."
            if "probe" not in row and row["status"] == "timeout" and len(row["turns"]) == 2:
                raise Incomplete
    else:
        note = read(1, context)
    require(("first" not in row or arm == "step" and args is not None) and
            ("probe_input" in row) == (args is not None) and probe == row.get("probe", "none") and
            ("debug" in row) == (arm == "snapshot" and args is not None) and
            ("manual" in row) == (arm == "step" and probe == "observed"), "inconsistent probe")
    verify_stops(key, view, plan)
    answer = read(2, context + "\nReview: " + encode(note))
    if "answer" not in row and row["status"] == "timeout":
        raise Incomplete
    require(encode(answer) == encode(row["answer"]), "decision mismatch")
    return view


def score(row, *, identifiers=False):
    key = row["case"]
    base = initial(key, row["before"])
    if key == "c":
        expected = (f"{ENTRY}:5: error: unknown identifier: prcie\n"
                    "    let total = units * prcie;\n                        ^~~~~\n"
                    f"  in fn invoice(i64, i64) instantiated from {ENTRY}:9\n"
                    f"  in fn main() instantiated from {ENTRY}:8\n")
        require(row["before"]["stderr"] == expected, "changed compile diagnostic")
    require(row["materials"] == digest(base) and re.fullmatch("[0-9a-f]{64}", row["lock"]),
            "missing initial materials")
    turns = row["turns"]
    require(natural(row["ms"]) and len(turns) <= BUDGET["turns"] and
            all(natural(t["sent"]) and isinstance(t["raw"], str) for t in turns), "invalid cost")
    result = dict(ms=row["ms"], turns=len(turns), bytes=sum(t["sent"] + size(t["raw"]) for t in turns),
                  status=row["status"])
    require(turns and row["ms"] >= row["before"]["ms"] and
            row["status"] in ("ok", "timeout", "invalid"), "bad status")
    duration = row.get("debug_ms", 0)
    require(("probe_input" in row) == ("debug_ms" in row) and natural(duration)
            and row.get("manual", {}).get("elapsed_ms", 0) <= duration
            and row.get("debug", {}).get("ms", 0) <= duration
            and row["ms"] + 1 >= duration + row["before"]["ms"], "invalid debugger timing")
    result["debug_ms"] = duration
    deadline = (row["ms"] > BUDGET["seconds"] * 1000 or row.get("probe") == "timeout"
                or duration > BUDGET["debugger_ms"])
    require(not deadline or row["status"] == "timeout", "unreported timeout")
    if row["status"] == "timeout" and len(turns) == 1 and "probe_input" not in row:
        require(not {"answer", "after", "held"}.intersection(row), "trial continued past timeout")
        prompt, _ = messages(base, row["arm"], 0)
        require(turns[0]["prompt"] == digest(prompt) and turns[0]["sent"] == size(prompt), "wrong prompt")
        return result
    try:
        view = conversation(row, base, identifiers)
    except Incomplete:
        require(row["status"] != "ok" and not {"answer", "after", "held"}.intersection(row),
                "inconsistent partial conversation")
        return result
    if "held" not in row:
        require(row["status"] != "ok", "missing regression")
        return result
    require(row["status"] == ("timeout" if deadline else "ok"), "incorrect timeout accounting")
    require(row["ms"] + 2 >= duration + sum(row[k]["ms"] for k in ("before", "after", "held")),
            "impossible elapsed time")
    # A valid first stop was already shown in the step decision even if
    # the later session failed. It cannot establish a verified native exit.
    seen = view["stops"] or ([row["first"]] if "first" in row else [])
    metrics = grade(row, seen)
    if metrics["original_pass"] or metrics["held_pass"]:
        src = SOURCES[key] if metrics["rejected"] else edit(SOURCES[key], row["answer"])
        check_arithmetic(src, metrics["held_pass"])
    if deadline:
        return result
    # Exit 1 alone never identifies a matching assertion. Only classify a
    # mismatch when the failing JIT fixture returned normally under native.
    return dict(result, **metrics, probe=row.get("probe", "none"),
                reached=bool(seen),
                claimed_fixed=row["answer"]["fixed"],
                fault_located=key != "e" and metrics["located"],
                fault_original_pass=key != "e" and metrics["original_pass"],
                fault_held_pass=key != "e" and metrics["held_pass"],
                control_correct=key == "e" and not metrics["control_changed"] and
                                metrics["located"] and not metrics["false_fix"],
                stopped=bool(view["stops"]), readable=any(s["values"] for s in seen),
                native_exit_known=view["exit_code"] is not None,
                fault_native_exit_known=key != "e" and view["exit_code"] is not None,
                not_reproduced=key != "e" and view["exit_code"] == 0)


def summarize(header, rows):
    allowed = {"format", "kind", "protocol", "platform", "machine", "bit", "budget", "debugger", "model"}
    if "grammar" in header:
        require(header["kind"] == "blind" and header["grammar"] == "identifiers", "unknown grammar")
        allowed.add("grammar")
    if header["kind"] == "tools":
        allowed.add("meter")
    require(set(header) == allowed, "unknown public metadata")
    blind = header["kind"] == "blind"
    model = header["model"]
    if blind:
        require(re.fullmatch("[a-f0-9]{64}", model["sha256"]) and
                re.fullmatch(r"[0-9.]+ \(build \d+, commit [a-f0-9]+\)", model["version"]) and
                encode(model) == encode(dict(engine="llama-completion", version=model["version"], sha256=model["sha256"],
                              template="qwen3-no-think", context=4096, tokens=BUDGET["tokens_per_turn"],
                              seed=42, temperature=0, gpu_layers=99, threads=4)), "model configuration")
        require(len({r["lock"] for r in rows}) == 1, "changed lock")
        for key in SOURCES:
            require(len({r["materials"] for r in rows if r["case"] == key}) == 1, "unequal initial evidence")
    else:
        require(model is None, "a tool control cannot supply model results")
    for field, pattern in (("bit", "[a-f0-9]{64}"), ("debugger", r"lldb-[0-9.]+"),
                           ("machine", "arm64|x86_64"), ("platform", "[0-9.]+")):
        require(re.fullmatch(pattern, header[field]), "bad environment metadata")
    samples = [dict(case=r["case"], cache=r["cache"], arm=r["arm"],
                    **(score(r, identifiers="grammar" in header) if blind else control(r))) for r in rows]
    totals = []
    for cache in CACHES:
        for arm in (ARMS if blind else ("interactive", "snapshot")):
            group = [s for s in samples if s["cache"] == cache and s["arm"] == arm]
            costs = ("turns", "bytes", "ms") if blind else ("commands", "pairs", "received", "bytes", "ms")
            counts = Counter({k: 0 for s in samples for k, v in s.items() if type(v) is bool})
            for s in group:
                counts.update(k for k, v in s.items() if v is True)
            if blind:
                counts.update(dict(decisions=sum(s["status"] == "ok" for s in group),
                                   timeout=sum(s["status"] == "timeout" for s in group),
                                   invalid=sum(s["status"] == "invalid" for s in group),
                                   faults=sum(s["case"] != "e" for s in group)))
            totals.append(dict(cache=cache, arm=arm, n=len(group), **counts,
                               **{"median_" + k: median(s[k] for s in group) for k in costs}))
    return dict(metadata=header, totals=totals, samples=samples)
