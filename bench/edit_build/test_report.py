"""Statistics checks using paired rows, independent of the native toolchains."""
import unittest

if __package__:
    from .report import render
else:
    from report import render


def fixture(case, op, n):
    tools = {t: dict(version=t + "-v1", archive_bytes=42, installed_bytes=90)
             for t in ("previous", "candidate")}
    rows = [dict(case="prepare")]
    for pair in range(n):
        for tool in tools:
            rows.append(dict(app="hello", case=case, op=op, tool=tool, pair=pair,
                             wall_ns=50_000_000, first_ns=(pair + 1) * 1_000_000,
                             peak_bytes=2 << 20, cc=[]))
    return dict(target="macos-arm64", rounds=n, tools=tools, rows=rows)


class ReportTest(unittest.TestCase):
    def test_first_percentile_and_paired_delta(self):
        data = fixture("leaf", "run", 20)
        # Same distribution shifted cyclically. Median difference is zero,
        # but 19 of 20 pairs differ by +1 ms.
        for row in data["rows"][2::2]:
            row["first_ns"] = (1 + (row["pair"] + 1) % 20) * 1_000_000
        text = render(data)
        self.assertIn("| hello | run | first | 20 | 10.500 | 19.000 | 2.00 | 10.500 | 19.000 | 2.00 | 1.000 |", text)
        self.assertNotIn("Smoke", text)
        self.assertNotIn("prepare", text)
        data["rows"].reverse()
        self.assertEqual(render(data), text)

    def test_error_and_repair(self):
        data = fixture("error", "run", 1)
        for row in data["rows"]:
            row["first_ns"] = None
        data["rows"].extend(fixture("repair", "start-O2", 1)["rows"])
        text = render(data)
        self.assertIn("Smoke run only", text)
        self.assertIn("### error", text)
        self.assertIn("| run | wall | 1 | 50.000 |", text)
        self.assertIn("### repair", text)
        self.assertIn("| start-O2 | first | 1 | 1.000 |", text)

    def test_hot_stages(self):
        data = fixture("leaf", "build-O0", 3)
        for row, ms, probe in zip(data["rows"][2::2], (70, 80, 90), (8, 30, 20)):
            row["wall_ns"] = ms * 1_000_000
            row["cc"] = [dict(phase=p, ns=t * 1_000_000, code=0)
                         for p, t in (("probe", 1), ("probe", probe - 1), ("compile_link", 10))]
        data["rows"].extend(fixture("dependency", "build-O2", 3)["rows"])
        text = render(data).split("## Candidate hot builds")[1]
        self.assertIn("| leaf | build-O0 | 3 | 80.000 | 20.000 | 0.000 | 0.000 | 10.000 | 30.000 | 52.000 | 33.3% |", text)
        self.assertLess(text.index("leaf"), text.index("dependency"))

    def test_cold_sizes(self):
        data = fixture("cold", "build-O2", 1)
        for row in data["rows"][1:]:
            row.update(cache_bytes=77, artifact=dict(bytes=100, dependencies={"a": 30, "b": 7}))
        text = render(data)
        self.assertIn("| previous | previous-v1 | 42 | 90 |", text)
        self.assertIn("| hello | build-O2 | candidate | 1 | 100 | 37 | 137 | 77 |", text)

    def test_reject_unpaired(self):
        data = fixture("leaf", "check", 20)
        data["rows"][-1]["pair"] = 22
        with self.assertRaisesRegex(ValueError, "incomplete pair"):
            render(data)
        data["rows"][-1]["pair"] = 1
        with self.assertRaisesRegex(ValueError, "duplicate"):
            render(data)


if __name__ == "__main__":
    unittest.main()
