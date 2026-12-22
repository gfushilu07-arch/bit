"""Install and exercise one pair of verified archives outside the source tree."""
import argparse
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory

from package import ROOT, VERSION, check_minimal, digest, minimal_name, rollback_asset, unpack
from minimal_project import exercise


def files(directory):
    result = {}
    for path in directory.rglob("*"):
        if path.is_file():
            with path.open("rb") as src:
                result[path.relative_to(directory)] = digest(src)
    return result


def run(assets, packages, target, work):
    folder, name = rollback_asset(VERSION, target)
    full = assets / name
    minimal = packages / minimal_name(VERSION, target)
    count = check_minimal(minimal, full, VERSION, target)
    unpack(full, work)
    unpack(minimal, work)
    first = work / folder
    second = work / f"sunbit-minimal-{VERSION}-{target}"
    original = files(first), files(second)
    if len(original[1]) != count:
        raise ValueError("incomplete installation")
    results = []
    for i in range(2):
        test = work / f"trial {i}"
        test.mkdir()
        results.append(exercise(first, second, target, VERSION, test))
        if (files(first), files(second)) != original:
            raise ValueError("the test modified an installation")
    with minimal.open("rb") as src:
        return dict(target=target, version=VERSION, sha256=digest(src).hex(), files=count,
                    system=platform.platform(), trials=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os_name = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64"}[platform.machine().lower()]
    with TemporaryDirectory(prefix="minimal sdk ") as tmp:
        work = Path(tmp).resolve()
        if work.is_relative_to(ROOT):
            parser.error("select a temporary directory outside the checkout")
        data = run(args.assets, args.packages, f"{os_name}-{arch}", work)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, indent=2)
        out.write("\n")
    print(data["target"], data["files"], data["trials"])


if __name__ == "__main__":
    main()
