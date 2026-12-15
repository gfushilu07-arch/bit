"""Compare Sunbit log timestamps with Python calendar arithmetic under two host time zones."""
import argparse
import calendar
from datetime import datetime, timedelta
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from stdlib_contract import environment, stage


def dates():
    # All month ends in one Gregorian cycle, then a sample in every year
    # representable in the independent reference (which has no year 0000).
    for year in range(1800, 2200):
        for month in range(1, 13):
            yield datetime(year, month, calendar.monthrange(year, month)[1], 23, 59, 59)
    for year in range(1, 10000):
        yield datetime(year, 6, 1)


def logs():
    lines, expected = [], []
    epoch = datetime(1970, 1, 1)
    for i, local in enumerate(dates()):
        minutes = (i * 137) % 2879 - 1439
        utc = local - timedelta(minutes=minutes)
        delta = utc - epoch
        seconds = delta.days * 86400 + delta.seconds
        sign = "-" if minutes < 0 else "+"
        hours, mins = divmod(abs(minutes), 60)
        digits = i % 10
        ns = (i * 982451653 % (10 ** digits)) * 10 ** (9 - digits)
        fraction = ("." + f"{ns:09d}"[:digits]) if digits else ""
        minimal = ("." + f"{ns:09d}".rstrip("0")) if ns else ""
        lines.append(f"{local.isoformat()}{fraction}{sign}{hours:02d}:{mins:02d} request {i}")
        expected.append(f"{utc.isoformat()}{minimal}Z {seconds} {ns} request {i}".encode())
    return "\r\n".join(lines).encode(), expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--stdlib", type=Path, help="library directory for a development build")
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    payload, expected = logs()
    with TemporaryDirectory(prefix="sunbit calendar ") as tmp:
        root = Path(tmp).resolve()
        bit = stage(exe, args.stdlib or exe.parent / "stdlib", root / "toolchain")
        if not (bit.parent / "stdlib/datetime.goose").is_file():
            raise RuntimeError("missing datetime.goose in the supplied standard library")
        env = environment(bit, root / "home")
        fixtures = Path(__file__).parent / "datetime/fixtures"
        days = root / "all_dates.goose"
        shutil.copyfile(fixtures / days.name, days)
        sweep = root / ("dates" + bit.suffix)
        subprocess.run([bit, "build", "--offline", "-O2", "-o", sweep, days],
                       cwd=root, env=env, check=True, timeout=120)
        result = subprocess.run([sweep], cwd=root, env=env, capture_output=True, timeout=90, check=True)
        if result.stdout.splitlines() != [b"3652425"] or result.stderr:
            raise ValueError(("Gregorian date sweep", result.stdout[:200], result.stderr[:200]))
        src = root / "logstamp.goose"
        shutil.copyfile(fixtures / src.name, src)
        binary = root / ("logstamp" + bit.suffix)
        for opt in ("-O0", "-O2"):
            subprocess.run([bit, "build", "--offline", opt, "-o", binary, src],
                           cwd=root, env=env, check=True, timeout=120)
            for command in ([bit, "run", "--offline", opt, src], [binary]):
                for zone in ("UTC0", "EST5"):
                    scope = dict(env, TZ=zone, PATH="", GOOSE_CC=str(root / "no-compiler"))
                    p = subprocess.run(command, input=payload, cwd=root, env=scope, capture_output=True, timeout=90)
                    if p.returncode or p.stderr:
                        raise RuntimeError((command, zone, p.returncode, p.stderr[:600]))
                    actual = p.stdout.splitlines()
                    if actual != expected:
                        row = next((n for n, pair in enumerate(zip(actual, expected)) if pair[0] != pair[1]),
                                   min(len(actual), len(expected)))
                        raise ValueError((command, zone, row, actual[row:row + 1], expected[row:row + 1]))
    print(f"3652425 dates passed natively at -O2, {len(expected)} log timestamps passed in UTC0 and EST5 with JIT and native at -O0/-O2")


if __name__ == "__main__":
    main()
