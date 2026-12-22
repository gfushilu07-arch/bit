"""Run protocol replay on every platform and exercise Apple LLDB when installed."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from debug_dap_live import check_live, check_unavailable
from debug_dap_replay import check_replay

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))
import toolchain as tc


def compile_probe(work):
    cc = tc.test_cc("native")
    probe = work / ("dap" + tc.EXE_SUFFIX)
    sources = [HERE / "debug_dap_probe.cpp", ROOT / "src/process.cpp", ROOT / "src/progress.cpp",
               ROOT / "src/debug_dap.cpp"]
    flags = [("/I" if cc.style == "msvc" else "-I") + str(ROOT / "third_party/subprocess")]
    if cc.style == "msvc":
        flags.append("/utf-8")
    ok, log = cc.compile(sources, probe, cpp=True, extra=flags)
    if not ok:
        raise AssertionError(log)
    return probe


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--require-debugger", action="store_true")
    mode.add_argument("--replay-only", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        replay = work / "replay"
        replay.mkdir()
        check_unavailable(args.exe.resolve(), work)
        check_replay(compile_probe(work), replay)
        if not args.replay_only:
            live = work / "live"
            live.mkdir()
            check_live(args.exe.resolve(), live, args.require_debugger)
