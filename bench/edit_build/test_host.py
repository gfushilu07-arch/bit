"""Check the host trace independently of bit, on both supported hosts."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .host import collect, dependencies, prepare
else:
    from host import collect, dependencies, prepare


class HostTest(unittest.TestCase):
    def test_cc(self):
        with tempfile.TemporaryDirectory(prefix="host test ") as tmp:
            work = Path(tmp)
            env, info = prepare(work, os.environ)
            self.assertEqual(collect(env), [])
            self.assertEqual(env["CCACHE_DISABLE"], "1")

            def cc(*args):
                return subprocess.run([env["GOOSE_CC"], *args], env=env, cwd=work,
                                      capture_output=True, text=True, timeout=30)

            self.assertEqual(cc("--version").stdout.splitlines()[0], info["version"])
            (work / "hello.c").write_text('int main(void) { return 0; }\n')
            cc("-O2", "-c", "hello.c", "-o", "hello.o").check_returncode()
            cc("hello.o", "-o", "app").check_returncode()
            cc("-O0", "hello.c", "-o", "app2").check_returncode()
            calls = collect(env)
            self.assertEqual([c["phase"] for c in calls], ["probe", "compile", "link", "compile_link"])
            self.assertEqual([c.get("opt") for c in calls], [None, "-O2", None, "-O0"])
            self.assertTrue(all(c["ns"] > 0 and c["code"] == 0 for c in calls))
            self.assertEqual(collect(env), [])
            self.assertEqual(dependencies(work / "app"), {})
            failed = cc("-c", "missing.c")
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("missing.c", failed.stderr)
            event, = collect(env)
            self.assertEqual((event["phase"], event["code"]), ("compile", failed.returncode))

            trace = Path(env["EDIT_BUILD_TRACE"])
            for row in ("compile 45 0", "link 0 0\n", "bogus 1 0\n", "probe 1 500\n"):
                trace.write_text(row)
                with self.assertRaises(ValueError):
                    collect(env)

    def test_dependencies(self):
        with tempfile.TemporaryDirectory(prefix="local lib ") as tmp:
            lib = Path(tmp).resolve() / "custom.so"
            lib.write_bytes(b"123")
            exe = lib.parent / "app"
            mac = f"{exe}:\n\t@executable_path/{lib.name} (compatibility version 1.0.0)\n"
            linux = f"linux-vdso.so.1 (0x0)\ncustom.so => {lib} (0x1)\n/usr/lib/ld.so (0x2)\n"
            for platform, output in (("linux", linux), ("darwin", mac)):
                with patch.object(sys, "platform", platform), patch.object(subprocess, "check_output",
                                                                         return_value=output):
                    self.assertEqual(dependencies(exe), {str(lib): 3})
            with patch.object(sys, "platform", "linux"), patch.object(subprocess, "check_output",
                                                                     return_value="lib.so => not found\n"):
                with self.assertRaisesRegex(ValueError, "unresolved dependency"):
                    dependencies(exe)


if __name__ == "__main__":
    unittest.main()
