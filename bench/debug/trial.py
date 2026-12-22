"""Collect private evidence for one independent model trial or fixed tool control."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from cases import ENTRY, SOURCES
from evidence import (ANSWER, TEST, digest, edit, encode, evidence, initial, model_answer,
                      probe_args, require, snapshot)
from oracle import PROBES, held_out

IDENTIFIERS = "^[a-zA-Z_][a-zA-Z_0-9]*(,[a-zA-Z_][a-zA-Z_0-9]*)*$"
PLAN = dict(line="integer", watch="string")
THINK = dict(note="string")
STEP = dict(step="boolean")
BUDGET = dict(seconds=120, turns=3, tokens_per_turn=192, debugger_ms=30000)
ARMS = ("logs", "step", "snapshot")
CACHES = ("cold", "warm")
FINAL = ("""Give the smallest correction. Return a JSON object with these fields:
line: integer source line of the faulty assignment, or 0 for no defect.
rhs: only its new right-hand side, without a semicolon. Use existing local integers,
decimal constants, parentheses and + - * only. Use an empty string for no edit.
fixed: boolean, true only if you claim your edit fixes the bug.
observation: a single name=value pair actually visible in a debugger stop,
or an empty string if none. Never present an inference as an observation.""")


def messages(base, arm, stage, context=""):
    prefix = "Diagnose this test. Do not change the test or hard-code its result.\n" + base + "\n"
    if stage == 0:
        if arm == "logs":
            return prefix + 'Read the log. Give a brief diagnosis in JSON field "note".', THINK
        mode = "pause, then decide whether to step over" if arm == "step" else "pause and step over once"
        return (prefix + f"Use one native debugger run to {mode}. Find the cause of the result. Choose an executable line and "
                'integer variables in scope there (no functions). Return JSON with integer "line" and string "watch" '
                "(comma-separated distinct source identifiers without spaces)."), PLAN
    prefix += context + "\n"
    if stage == 1:
        if arm == "step":
            return prefix + 'Step over one line now? Return JSON boolean field "step".', STEP
        return prefix + 'Review your diagnosis. Give a brief explanation in JSON field "note".', THINK
    return prefix + FINAL, ANSWER


def ms(start):
    return round((monotonic() - start) * 1000)


def size(text):
    return len(text.encode())


def invoke(bit, args, cwd, env, timeout=45):
    return subprocess.run([bit, *args], cwd=cwd, env=env, capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


@contextmanager
def workspace(bit, cache):
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
        env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="", DEBUGINFOD_URLS="")
        app = root / "demo"
        require(invoke(bit, ["init", "--with-tests", "demo"], root, env).returncode == 0, "init")
        lock = (app / "bit.lock").read_bytes()
        if cache == "warm":
            # Prime only a separate, unlabelled, passing project test.
            for flags in (["--jit"], ["--native", "-g", "-O0"]):
                args = ["test", *flags, "--locked", "--offline", "tests/logic_test.goose"]
                require(invoke(bit, args, app, env).returncode == 0, "warmup failed")
        yield app, env
        require((app / "bit.lock").read_bytes() == lock, "lock changed")


def execute(bit, app, env, source, args):
    file = app / ENTRY
    file.write_text(source, encoding="utf-8")
    start = monotonic()
    p = invoke(bit, args, app, env)
    elapsed = ms(start)
    require(file.read_text(encoding="utf-8") == source, "source changed")
    out = p.stdout.decode("utf-8")
    err = p.stderr.decode("utf-8").replace(str(app) + os.sep, "")
    return evidence(source, args, p.returncode, out, err, elapsed)


def collect_snapshot(bit, key, cache):
    with workspace(bit, cache) as (app, env):
        result = execute(bit, app, env, SOURCES[key], probe_args(*PROBES[key]))
    return dict(case=key, cache=cache, arm="snapshot", result=result)


def parse_turn(raw, fields):
    answer = model_answer(raw, fields)
    if fields == PLAN:
        answer["watch"] = ",".join(n.strip() for n in answer["watch"].split(","))
    return answer


def collect(bit, key, cache, arm, model):
    with workspace(bit, cache) as (app, env):
        source = SOURCES[key]
        start = monotonic()
        before = execute(bit, app, env, source, TEST)
        base = initial(key, before)
        turns = []
        row = dict(case=key, cache=cache, arm=arm, before=before, turns=turns, status="ok",
                   materials=digest(base), lock=digest((app / "bit.lock").read_text()))

        deadline = start + BUDGET["seconds"]

        @contextmanager
        def debug_request():
            # Include the model decision, cleanup, and failed handoffs even
            # when no debugger report survives to provide its own duration.
            begin = monotonic()
            try:
                yield min(deadline, begin + BUDGET["debugger_ms"] / 1000)
            finally:
                row["debug_ms"] = ms(begin)
            if row["debug_ms"] > BUDGET["debugger_ms"] or row.get("probe") == "timeout":
                raise TimeoutError

        def ask(context="", until=deadline):
            prompt, fields = messages(base, arm, len(turns), context)
            schema = dict(type="object", required=list(fields), additionalProperties=False,
                          properties={k: dict(type=v) for k, v in fields.items()})
            turn = dict(prompt=digest(prompt), sent=size(prompt), raw="")
            turns.append(turn)
            left = until - monotonic()
            if left <= 0:
                raise TimeoutError
            turn["raw"] = model.ask(prompt, schema, timeout=left)
            if monotonic() > until:
                raise TimeoutError
            return parse_turn(turn["raw"], fields)

        def diagnose():
            plan = ask()
            context = "First decision: " + encode(plan)
            if arm == "logs":
                note = ask(context)
            else:
                try:
                    args = probe_args(plan["line"], plan["watch"])
                except ValueError:
                    row["probe"] = "invalid_request"
                    args = None
                if args is not None:
                    row["probe_input"] = digest(source + encode(args))
                if args is None:
                    context += "\nInvalid debugger request."
                    note = ask(context)
                elif arm == "snapshot":
                    with debug_request():
                        record = execute(bit, app, env, source, args)
                        row["debug"] = record
                        observation = snapshot(record, source, plan["line"], plan["watch"])
                        row["probe"] = observation["outcome"]
                    context += "\nNative debug: " + encode(observation)
                    note = ask(context)
                else:
                    from interactive import run
                    def decide(stop):
                        row["first"] = stop
                        return ask(context + "\nNative stop: " + encode(stop), until)["step"]
                    with debug_request() as until:
                        try:
                            row["manual"] = run(bit, app, env, ENTRY, plan["line"], plan["watch"], decide)
                            row["probe"] = "observed"
                        except ValueError:
                            row["probe"] = "unavailable"
                    if len(turns) == 1:
                        ask(context + "\nNo native stop was available.")
                    note = model_answer(turns[1]["raw"], STEP)
                    if "manual" in row:
                        result = row["manual"]
                        view = dict(stops=result["stops"], exit_code=result["exit_code"])
                        context += "\nNative debug: " + encode(view)
                    else:
                        context += "\nNo verified native execution."
            return ask(context + "\nReview: " + encode(note))

        try:
            answer = diagnose()
            require((app / ENTRY).read_text(encoding="utf-8") == source, "changed during debugging")
            row["answer"] = answer
            try:
                patched = edit(source, answer)
            except ValueError:
                patched = source
            row["after"] = execute(bit, app, env, patched, TEST)
            if monotonic() > deadline:
                raise TimeoutError
            row["held"] = execute(bit, app, env, held_out(patched), TEST)
        except (TimeoutError, subprocess.TimeoutExpired):
            row["status"] = "timeout"
        except (ValueError, RuntimeError):
            row["status"] = "invalid"
        row["ms"] = ms(start)
        if (row["ms"] > 1000 * BUDGET["seconds"] or row.get("probe") == "timeout"
                or row.get("debug_ms", 0) > BUDGET["debugger_ms"]):
            row["status"] = "timeout"
        return row
