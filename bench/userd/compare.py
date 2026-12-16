"""Run three locked userd builds in rotating order, checking shared on-disk data."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile

from requests import measure

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test"))
from user_service import service
from user_contract import cases, replay
from release_target import standalone_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("programs", nargs=3, type=Path, metavar="SERVER")
    args = parser.parse_args()
    paths = [p.resolve(strict=True) for p in args.programs]
    if len(set(paths)) != 3:
        parser.error("supply three different builds")
    with tempfile.TemporaryDirectory(prefix="cross version ") as tmp:
        db = Path(tmp) / "shared.db"
        sequence = list(cases())
        for exe, part in zip([*paths, paths[0]], [sequence[:7], sequence[7:9], sequence[9:12], sequence[12:]]):
            with service([exe], db, standalone_environment(), len(part)) as (_, port):
                replay(port, db, part)
        with closing(sqlite3.connect(db)) as con:
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert con.execute("SELECT count(*) FROM users").fetchone() == (0,)
    results = {p: [] for p in paths}
    for i in range(3):
        for exe in paths[i:] + paths[:i]:
            with tempfile.TemporaryDirectory(prefix="rotating bench ") as tmp:
                results[exe].append(measure(exe, Path(tmp), 2, 25, 300))
    for exe, runs in results.items():
        p = {k: statistics.median(r["latency_ms"][k] for r in runs) for k in ("p50", "p95", "p99")}
        print(exe.name, json.dumps(dict(qps=statistics.median(r["qps"] for r in runs),
                                         latency_ms=p, rss=statistics.median(r["rss_bytes"] for r in runs),
                                         runs=runs)))


if __name__ == "__main__":
    main()
