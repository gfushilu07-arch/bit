"""The scorer must distrust evidence even when the model claims success."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cases import ENTRY, SOURCES
from oracle import EXPECTED, FIXES, LINES
from evidence import (TEST, check_test, digest, edit, encode, evidence, grade, initial,
                      model_answer, probe_args, snapshot)
from scoring import check_arithmetic, control, score, verify_stops
from trial import messages, size


def event(source, code, diagnostic=""):
    status = "failed" if code else "passed"
    data = dict(format=2, mode="run", tests=[dict(path=ENTRY, status=status, exit_code=code)],
                passed=1-code, failed=code)
    return evidence(source, TEST, code, json.dumps(data), diagnostic, 1)


def sample(case="a", rhs=None):
    from oracle import held_out
    src = SOURCES[case]
    ans = dict(line=LINES[case], rhs=FIXES[case] if rhs is None else rhs, fixed=True, observation="")
    patched = edit(src, ans)
    return dict(case=case, before=event(src, 1, f"goose runtime error: assert failed ({ENTRY}:10)"),
                answer=ans, after=event(patched, 0), held=event(held_out(patched), 0))


class Scoring(unittest.TestCase):
    def test_passing_jit_is_not_a_general_repair(self):
        from oracle import held_out
        for key, rhs, valid in (
            ("d", "(units - 1) * price", False),  # Makes the native branch give two free items.
            ("a", "units*price+(qty-6)*(qty-1)*(qty-3)*(qty-8)", False),
            ("d", "qty * price - price", True),
            ("a", "units * price + qty * price - price * qty", True),
        ):
            with self.subTest(key=key, rhs=rhs):
                row = sample(key)
                row["answer"].update(line=5, rhs=rhs)
                src = edit(SOURCES[key], row["answer"])
                row.update(after=event(src, 0), held=event(held_out(src), 0))
                result = grade(row)
                self.assertTrue(result["original_pass"] and result["held_pass"])
                self.assertEqual(result["verified"], valid)
                self.assertEqual(result["false_fix"], not valid)
        for key in ("b", "d"):
            self.assertTrue(grade(sample(key, "qty + (-1)"))["verified"])

    def test_outcomes(self):
        good = sample()
        self.assertTrue(grade(good)["verified"])
        for key in ("before", "after", "held"):
            for field, value in (("backend", "native"), ("input", ""), ("source", "x"),
                                 ("stdout", "{}"), ("command", TEST[:-1]), ("code", True)):
                bad = copy.deepcopy(good)
                bad[key][field] = value
                with self.subTest(key=key, field=field), self.assertRaises(ValueError):
                    grade(bad)
        bad = sample()
        bad["before"]["stderr"] = f"goose runtime error: assert failed ({ENTRY}:11)"
        with self.assertRaises(ValueError):
            grade(bad)
        bad = sample()
        bad["before"] = sample("b")["before"]
        with self.assertRaises(ValueError):
            grade(bad)

    def test_claims(self):
        from oracle import held_out
        bad = sample(rhs="40")
        bad["held"] = event(held_out(edit(SOURCES["a"], bad["answer"])), 1,
                            f"goose runtime error: assert failed ({ENTRY}:11)")
        self.assertTrue(grade(bad)["false_fix"])
        self.assertFalse(grade(bad)["verified"])
        bad = sample()
        bad["after"] = event(edit(SOURCES["a"], bad["answer"]), 1,
                             f"{ENTRY}:5: error: unknown identifier: prcie")
        self.assertTrue(grade(bad)["different_failure"])
        self.assertFalse(grade(bad)["verified"])
        bad = sample()
        bad["answer"]["observation"] = "total=53"
        self.assertTrue(grade(bad)["false_value"])

    def test_only_local_arithmetic(self):
        for rhs in ("1; exit(0)", "invoice(1, 2)", "40 //", "qty\n}", "qty / price", "qty ** 3", "1 < 2", "0x28", "0b11"):
            with self.subTest(rhs=rhs), self.assertRaises(ValueError):
                edit(SOURCES["a"], dict(line=5, rhs=rhs))
        for i in (0, 9, 10, -1, True):
            with self.assertRaises(ValueError):
                edit(SOURCES["a"], dict(line=i, rhs="40"))
        for raw in ("{}", '{"line":3,"line":5}', "null", "garbage"):
            with self.assertRaises(ValueError):
                model_answer(raw)

    def test_initial_material(self):
        row = sample()
        text = initial("a", row["before"])
        self.assertIn("assert failed", text)
        self.assertNotIn("held_out", text)
        self.assertNotIn("breakpoint", text)
        self.assertNotIn("units * price;", text)
        raw = row["before"]["stdout"]
        for bad in (raw + "{}", raw.replace('"format": 2', '"format": 2,"format": 2'),
                    raw.replace('"failed": 1', '"failed": true')):
            with self.assertRaises(ValueError):
                check_test(dict(row["before"], stdout=bad), SOURCES["a"])



def logged():
    row = sample()
    base = initial("a", row["before"])
    row.update(status="ok", ms=10, cache="cold", arm="logs", turns=[], lock=digest("a lock"), materials=digest(base))
    context = ""
    for i, reply in enumerate((dict(note="first"), dict(note="second"), row["answer"])):
        prompt, _ = messages(base, "logs", i, context)
        row["turns"].append(dict(prompt=digest(prompt), raw=encode(reply), sent=size(prompt)))
        context += ("First decision: " if not i else "\nReview: ") + encode(reply)
    return row


class Replay(unittest.TestCase):
    def test_conversation(self):
        ok = logged()
        self.assertTrue(score(ok)["verified"])
        for key, wrong in (("prompt", ""), ("sent", 1), ("raw", "{}")):
            row = logged()
            row["turns"][1][key] = wrong
            with self.assertRaises(ValueError):
                score(row)
        for field in ("materials", "lock"):
            with self.assertRaises(ValueError):
                score(dict(ok, **{field: ""}))
        for state in ("timeout", "invalid"):
            with self.assertRaises(ValueError):
                score(dict(ok, status=state))
            partial = logged()
            for field in ("answer", "after", "held"):
                del partial[field]
            partial["turns"] = partial["turns"][:1]
            partial["turns"][0]["raw"] = ""
            partial["status"] = state
            self.assertNotIn("verified", score(partial))
            partial["turns"][0]["sent"] = 999999
            with self.assertRaises(ValueError):
                score(partial)
        self.assertNotIn("verified", score(dict(ok, status="timeout", ms=120001)))
        with self.assertRaises(ValueError):
            score(dict(ok, ms=120001))
        with self.assertRaises(ValueError):
            score(dict(ok, arm="snapshot"))

    def test_downstream_compensation(self):
        check_arithmetic(edit(SOURCES["d"], dict(line=5, rhs="(qty - 1) * price")), True)
        with self.assertRaises(ValueError):
            check_arithmetic(SOURCES["d"], False)

    def test_contradictory_pass(self):
        fake = sample(rhs="40")
        row = dict(logged(), **fake)
        row["turns"][-1]["raw"] = encode(row["answer"])
        with self.assertRaises(ValueError):
            score(row)

    def test_native_evidence(self):
        end = dict(stops=[dict(line=i, values={}) for i in (10, 11)], exit_code=0)
        verify_stops("d", end, dict(line=10, watch="price"))
        with self.assertRaises(ValueError):
            verify_stops("a", end, dict(line=10, watch="price"))
        plan = dict(line=5, watch="units,total")
        view = dict(stops=[dict(line=5, values=dict(units="5")),
                           dict(line=6, values=dict(total="53"))], exit_code=1)
        verify_stops("a", view, plan)
        for key in "bcde":
            with self.assertRaises(ValueError):
                verify_stops(key, view, plan)
        view["stops"][0]["values"]["total"] = "53"
        with self.assertRaises(ValueError):
            verify_stops("a", view, plan)
        bad = evidence(SOURCES["a"], probe_args(5, "units,total"), 0, '{"format":1}\n', "", 10)
        with self.assertRaises(ValueError):
            snapshot(bad, SOURCES["a"], 5, "units,total")
        for names in ("a,a", "qty;quit", "var()", "../", "1", "a," * 20 + "b"):
            with self.assertRaises(ValueError):
                probe_args(5, names)

    def test_exchange_counters(self):
        stops = [dict(line=line, values=values) for line, values in enumerate(EXPECTED["a"], 5)]
        result = dict(stops=stops, exit_code=1, elapsed_ms=1000, commands=15, pairs=6,
                      bytes=3361, received=2907)
        row = dict(case="a", arm="interactive", result=result)
        self.assertEqual(control(row), dict(correct=True, ms=1000, commands=15, pairs=6,
                                            bytes=3361, received=2907))
        for key, value in (("pairs", 5), ("commands", 14), ("received", 3361), ("received", True),
                           ("bytes", -1), ("elapsed_ms", 0), ("exit_code", 0), ("stops", stops[:1])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                control(dict(row, result=dict(result, **{key: value})))

    def test_step_replay(self):
        row = logged()
        row["arm"] = "step"
        key = row["case"]
        base = initial(key, row["before"])
        plan = dict(line=5, watch="units,total")
        row["probe_input"] = digest(SOURCES[key] + encode(probe_args(**plan)))
        row["first"] = dict(line=5, values=dict(units="5"))
        view = dict(stops=[row["first"], dict(line=6, values=dict(units="5", total="53"))], exit_code=1)
        row["manual"] = dict(view, bytes=555, elapsed_ms=2, commands=10)
        row["debug_ms"] = 3
        row["probe"] = "observed"
        note = {"step": True}
        start = "First decision: " + encode(plan)
        contexts = ["", start + "\nNative stop: " + encode(row["first"]),
                    start + "\nNative debug: " + encode(view) + "\nReview: " + encode(note)]
        row["answer"]["observation"] = "total=53"
        for i, response in enumerate([plan, note, row["answer"]]):
            prompt, _ = messages(base, "step", i, contexts[i])
            row["turns"][i].update(prompt=digest(prompt), raw=encode(response), sent=size(prompt))
        self.assertTrue(score(row)["verified"])
        self.assertFalse(score(row)["false_value"])
        for elapsed in (True, 0, 30001):
            with self.subTest(elapsed=elapsed), self.assertRaises(ValueError):
                score(dict(row, debug_ms=elapsed))
        with self.assertRaises(ValueError):
            score({k: v for k, v in row.items() if k != "debug_ms"})
        # The sensitivity experiment constrains the raw reply, before normalization.
        spaced = copy.deepcopy(row)
        spaced["turns"][0]["raw"] = encode(dict(plan, watch="units, total"))
        self.assertTrue(score(spaced)["verified"])
        with self.assertRaises(ValueError):
            score(spaced, identifiers=True)
        bad = copy.deepcopy(row)
        bad["manual"]["stops"][1]["values"]["total"] = "48"
        with self.assertRaises(ValueError):
            score(bad)
        with self.assertRaises(ValueError):
            score(dict(row, probe_input=digest("other")))

        # A later unavailable session does not undo what the model already saw.
        del row["manual"]
        row["probe"] = "unavailable"
        row["answer"]["observation"] = "units=5"
        context = start + "\nNo verified native execution.\nReview: " + encode(note)
        prompt, _ = messages(base, "step", 2, context)
        row["turns"][2].update(prompt=digest(prompt), raw=encode(row["answer"]), sent=size(prompt))
        partial = score(row)
        self.assertTrue(partial["reached"] and partial["readable"])
        self.assertFalse(partial["stopped"] or partial["false_value"] or partial["native_exit_known"])

    def test_replay_refuses_partial_blocks(self):
        from measure import protocol, replay, schedule
        from trial import BUDGET
        self.assertEqual(len(set(schedule("blind"))), 30)
        self.assertEqual(len(set(schedule("tools"))), 16)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.jsonl"
            header = dict(format=2, protocol=protocol(), kind="blind", budget=BUDGET)
            for rows in ([], [logged()], [logged(), logged()]):
                path.write_text("".join(encode(r) + "\n" for r in [header, *rows]))
                with self.assertRaises(ValueError):
                    replay(path)


if __name__ == "__main__":
    unittest.main()
