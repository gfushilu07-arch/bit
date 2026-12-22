"""Collect private JSONL or replay it as public, per-trial measurements."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import unittest

from cases import SOURCES
from evidence import digest, encode, require, unique
from local_model import Model, _digest
from trial import ARMS, BUDGET, CACHES, collect, collect_control

HERE = Path(__file__).resolve().parent


def schedule(kind):
    # Rotate arms within each block. Never present the fixture id or the
    # other versions of the source to the model.
    arms = ARMS if kind == "blind" else ("interactive", "snapshot")
    for j, cache in enumerate(CACHES):
        for i, key in enumerate(SOURCES if kind == "blind" else "abde"):
            for k in range(len(arms)):
                yield key, cache, arms[(i + j + k) % len(arms)]


def protocol():
    return digest(encode({f: (HERE / f).read_text(encoding="utf-8") for f in
                          ("cases.py", "oracle.py", "trial.py", "manual.py", "interactive.py",
                           "local_model.py", "evidence.py")}))


class IdentifierModel(Model):
    """Secondary arm-wide sensitivity run. No vocabulary from the fixture."""
    def ask(self, prompt, schema, timeout):
        if "watch" in schema["properties"]:
            schema["properties"]["watch"]["pattern"] = (
                "^[a-zA-Z_][a-zA-Z_0-9]*(,[a-zA-Z_][a-zA-Z_0-9]*)*$")
        return super().ask(prompt, schema, timeout)


def record(bit, model, output):
    require(sys.platform == "darwin", "the three-arm comparison requires Apple LLDB")
    kind = "blind" if model else "tools"
    header = dict(format=1, kind=kind, protocol=protocol(), platform=platform.mac_ver()[0],
                  machine=platform.machine(), bit=_digest(bit), budget=BUDGET,
                  debugger=subprocess.check_output(["/usr/bin/xcrun", "lldb", "--version"],
                                                   timeout=15, text=True).splitlines()[0],
                  model=model.identity if model else None)
    if not model:
        header["meter"] = _digest(HERE / "exchanges.py")
    if isinstance(model, IdentifierModel):
        header["grammar"] = "identifiers"
    # Exclusive creation. Unfinished blocks remain available for inspection,
    # but cannot be reported as a complete experiment.
    with os.fdopen(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as f:
        print(encode(header), file=f, flush=True)
        for key, cache, arm in schedule(kind):
            if model:
                row = collect(bit, key, cache, arm, model)
            elif arm == "interactive":
                from exchanges import collect as interactive_control
                row = interactive_control(bit, key, cache)
            else:
                row = collect_control(bit, key, cache, arm)
            print(encode(row), file=f, flush=True)
            print(key, cache, arm, row.get("status", "collected"), row.get("ms", ""), file=sys.stderr, flush=True)


def replay(path):
    from scoring import summarize
    with path.open(encoding="utf-8") as f:
        header, *rows = [json.loads(s, object_pairs_hook=unique) for s in f]
    require(type(header["format"]) is int and header["format"] == 1 and
            header["protocol"] == protocol() and encode(header["budget"]) == encode(BUDGET),
            "different benchmark protocol")
    require(header["kind"] in ("blind", "tools") and
            [(r["case"], r["cache"], r["arm"]) for r in rows] == list(schedule(header["kind"])),
            "missing, duplicate or reordered trial")
    if header["kind"] == "tools":
        require(header["meter"] == _digest(HERE / "exchanges.py"), "different meter")
    result = summarize(header, rows)
    # The collector is versioned separately so that new checks can be
    # applied to an older recording without changing the captured material.
    result["scorer"] = digest(encode([_digest(p) for p in (
        Path(__file__), HERE / "scoring.py", HERE.parents[1] / "test/debug_validate.py",
        HERE.parents[1] / "src/lexer.h", HERE.parents[1] / "docs/design/sunbit-debug-v1.schema.json")]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--self-test", action="store_true")
    action.add_argument("--tools", action="store_true")
    action.add_argument("--model", type=Path, metavar="QWEN3_GGUF")
    action.add_argument("--replay", type=Path, metavar="PRIVATE_JSONL")
    parser.add_argument("--identifier-grammar", action="store_true",
                        help="restrict watch strings to identifier syntax, without naming any variables")
    parser.add_argument("--exe", type=Path, default=Path("build/bit"))
    parser.add_argument("--raw", type=Path, help="new private JSONL file, keep outside Git")
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromNames(["test_measure", "test_local_model"])
        return int(not unittest.TextTestRunner().run(suite).wasSuccessful())
    if not args.replay:
        if not args.raw:
            parser.error("collection requires --raw")
        if args.identifier_grammar and not args.model:
            parser.error("--identifier-grammar requires --model")
        engine = IdentifierModel if args.identifier_grammar else Model
        record(args.exe.resolve(), engine(args.model) if args.model else None, args.raw)
    print(json.dumps(replay(args.replay or args.raw), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileExistsError:
        sys.exit("Private output already exists. Choose a new --raw file.")
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError,
            IndexError, OverflowError, AttributeError):
        sys.exit("Collection or replay failed. Check the toolchain, protocol and complete private evidence.")
