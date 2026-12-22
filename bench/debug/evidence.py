"""Offline checks shared by collection and replay. Never execute a recorded edit."""
import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from cases import ENTRY, SOURCES, SPEC
from oracle import LINES, held_out

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test"))
from debug_validate import require, unique, validate_report

TEST = ["test", "--jit", "--locked", "--offline", "--json=2", ENTRY]
ANSWER = dict(line="integer", rhs="string", fixed="boolean", observation="string")
TYPES = dict(integer=int, string=str, boolean=bool)


def digest(text):
    return sha256(text.encode()).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def evidence(source, command, code, stdout, stderr, ms):
    # Inputs are literals in the immutable main function. Hash the full
    # source separately, since the implementation must change during repair.
    return dict(source=digest(source), input=digest(SPEC + source[source.index("fn main()"):]),
                backend="jit" if command == TEST else "native", command=command, code=code,
                stdout=stdout, stderr=stderr, ms=ms)


def check_identity(record, source, command):
    require(type(record["ms"]) is int and record["ms"] >= 0 and type(record["code"]) is int,
            "invalid process metadata")
    expected = evidence(source, command, record["code"], record["stdout"], record["stderr"], record["ms"])
    require(record == expected, "source, inputs, command or backend changed")


def check_test(record, source):
    check_identity(record, source, TEST)
    code = record["code"]
    require(code in (0, 1), "no ordinary test result")
    test = dict(path=ENTRY, status="failed" if code else "passed", exit_code=code)
    expected = dict(format=2, mode="run", tests=[test], passed=1-code, failed=code)
    require(encode(json.loads(record["stdout"], object_pairs_hook=unique)) == encode(expected),
            "inconsistent format 2 report")
    err = record["stderr"].strip()
    if not code:
        require(not err, "diagnostic on passing test")
        return "pass"
    match = re.fullmatch(r"goose runtime error: assert failed \(" + re.escape(ENTRY) + r":(\d+)\)", err)
    if match:
        return "assert:" + match[1]
    match = re.match(re.escape(ENTRY) + r":(\d+): error: (.+)", err)
    require(match, "unrecognized test failure")
    return "compile:" + match[1] + ":" + match[2]


def initial(key, before):
    source = SOURCES[key]
    failure = check_test(before, source)
    expected = {"c": "compile:5:unknown identifier: prcie", "e": "pass"}.get(key, "assert:10")
    require(failure == expected, "unexpected initial failure")
    lines = "\n".join(f"{n}: {s}" for n, s in enumerate(source.splitlines(), 1))
    return (f"{SPEC}\nSunbit source {ENTRY}:\n{lines}\n"
            f"bit {' '.join(TEST)}\nExit {before['code']}\n{before['stdout']}{before['stderr']}")


def model_answer(raw, fields=ANSWER):
    item = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(item, dict) and item.keys() == fields.keys() and
            all(type(item[k]) is TYPES[t] for k, t in fields.items()), "invalid answer form")
    return item


def edit(source, answer):
    """A single integer expression. No model-selected files, calls or statements."""
    line, rhs = answer["line"], answer["rhs"].strip()
    if type(line) is int and line == 0 and not rhs:
        return source
    lines = source.splitlines(keepends=True)
    require(type(line) is int and 0 < line < source.splitlines().index("fn main() {") + 1,
            "outside implementation")
    target = re.fullmatch(r"(    let (\w+) = ).+;\n", lines[line - 1])
    require(target and len(rhs) <= 80 and re.fullmatch(r"[a-z0-9 +*()\-]+", rhs), "invalid edit")
    require(not re.search(r"\b0[xbo]", rhs), "non-decimal literal")
    try:
        tree = ast.parse(rhs, mode="eval")
    except SyntaxError:
        raise ValueError("invalid expression") from None
    allowed = {"qty", "price"}
    if target[2] == "total":
        allowed.add("units")
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            require(node.id in allowed, "unknown name")
        elif isinstance(node, ast.Constant):
            require(type(node.value) is int and 0 <= node.value <= 1_000_000, "not a small integer")
        else:
            require(isinstance(node, (ast.Expression, ast.Load, ast.BinOp, ast.Add, ast.Mult,
                                      ast.Sub, ast.UnaryOp, ast.USub)), "unsupported operation")
    lines[line - 1] = target[1] + rhs + ";\n"
    return "".join(lines)


def probe_args(line, watch):
    require(type(line) is int and 1 <= line <= 11 and len(watch) <= 128 and
            re.fullmatch(r"[A-Za-z_]\w*(?:,[A-Za-z_]\w*){0,15}", watch, re.ASCII)
            and len(set(watch.split(","))) == len(watch.split(",")), "bad probe")
    return ["debug", "--json=1", "--test", ENTRY, "--break", f"{ENTRY}:{line}",
            "--watch", watch, "--next", "1", "--timeout-ms", "30000"]


def snapshot(record, source, line, watch):
    check_identity(record, source, probe_args(line, watch))
    require(not record["stderr"], "unexpected debugger output")
    doc = validate_report(record["stdout"].encode(), record["code"])
    require(not doc["truncated"] and doc["cleanup"] != "unconfirmed", "incomplete report")
    require(doc.get("test") == ENTRY and doc.get("timeout_ms") == 30000 and
            doc["requested"] == dict(path=ENTRY, line=line, next=1, watch=watch.split(",")),
            "wrong debug request")
    require(doc.get("adapter") == "lldb-dap", "wrong benchmark debugger")
    for stop in doc["stops"]:
        top = stop["frames"][0]
        function = "invoice" if 4 <= top["line"] <= 6 else "main"
        expected = [dict(path=ENTRY, function=function, line=top["line"])]
        if function == "invoice":
            expected.append(dict(path=ENTRY, function="main", line=9))
        require(stop["frames"] == expected, "foreign frame")
        require(all(v.get("type", "i64") == "i64" for v in stop["variables"]), "foreign type")
    stops = [dict(line=s["frames"][0]["line"],
                  values={v["name"]: v["value"] for v in s["variables"] if v["state"] == "known"})
             for s in doc["stops"]]
    return dict(outcome=doc["outcome"], stops=stops, exit_code=doc["program"].get("exit_code"))


def invoice_identity(source):
    """Compare integer polynomials on both launch paths after edit() checks syntax.

    Keys are (degree of qty, degree of price). This checks the business rule
    beyond the sampled inputs, without claiming to prove i64 overflow behavior.
    """
    def polynomial(node, env):
        if isinstance(node, ast.Name):
            return env[node.id]
        if isinstance(node, ast.Constant):
            return {(0, 0): node.value}
        if isinstance(node, ast.UnaryOp):
            return {k: -v for k, v in polynomial(node.operand, env).items()}
        left, right = polynomial(node.left, env), polynomial(node.right, env)
        if isinstance(node.op, ast.Mult):
            result = {}
            for (a, b), x in left.items():
                for (c, d), y in right.items():
                    term = (a + c, b + d)
                    result[term] = result.get(term, 0) + x * y
            return result
        sign = 1 if isinstance(node.op, ast.Add) else -1
        return {k: left.get(k, 0) + sign * right.get(k, 0) for k in left.keys() | right.keys()}

    units, total = source.splitlines()[3:5]
    # The unchanged conditional in d selects qty under JIT and qty - 1
    # under native launch. Editing units itself replaces the conditional.
    paths = ("qty", "qty - 1") if units == SOURCES["d"].splitlines()[3] else (units.split(" = ")[1][:-1],)
    rhs = total.split(" = ")[1][:-1]
    if "prcie" in rhs:
        return False
    for path in paths:
        env = dict(qty={(1, 0): 1}, price={(0, 1): 1})
        env["units"] = polynomial(ast.parse(path, mode="eval").body, env)
        result = polynomial(ast.parse(rhs, mode="eval").body, env)
        if {k: v for k, v in result.items() if v} != {(1, 1): 1, (0, 1): -1}:
            return False
    return True


def grade(row, stops=()):
    key, before, answer = row["case"], row["before"], row["answer"]
    initial(key, before)
    src = SOURCES[key]
    failure = check_test(before, src)
    require(model_answer(encode(answer)) == answer, "missing decision")
    try:
        patched = edit(src, answer)
        rejected = False
    except ValueError:
        patched, rejected = src, True
    after = check_test(row["after"], patched)
    held = check_test(row["held"], held_out(patched))
    claim = answer["observation"].strip()
    known = {f"{n}={v}" for stop in stops for n, v in stop["values"].items()}
    verified = failure != "pass" and patched != src and after == held == "pass" and invoice_identity(patched)
    return dict(located=answer["line"] == LINES[key], value_claim=bool(claim),
                false_value=bool(claim and claim not in known),
                unsupported_value=bool(claim and not any(x.split("=")[0] == claim.split("=")[0] for x in known)),
                rejected=rejected,
                original_pass=after == "pass", held_pass=held == "pass",
                different_failure=after not in (failure, "pass"),
                false_fix=answer["fixed"] and not verified, verified=verified,
                control_changed=key == "e" and (patched != src or rejected))
