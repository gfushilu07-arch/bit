"""Exercise the real Pandoc filter, page generator and link checker together."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build


class LinkTests(unittest.TestCase):
    def test_repository_links(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "site"
            for name in ("goose.xml", "links.lua"):
                shutil.copyfile(Path(build.SITE) / name, root / name)
            (root / "template.html").write_text("$body$\n", encoding="utf-8")
            (root / "scripts").mkdir()
            (root / "scripts/task.py").write_text("print(1)\n", encoding="utf-8")
            (root / "scripts/README.md").write_text("# Two words\n", encoding="utf-8")
            (root / "docs").mkdir()
            source = root / "docs/index.md"
            source.write_text("""# Start
[site](index.md#start)
[dir](../scripts/)
[code](../scripts/task.py?plain=1#L1)
[notes](../scripts/README.md#two-words)
""", encoding="utf-8")

            with patch.object(build, "ROOT", tmp), patch.object(build, "SITE", tmp):
                def generate():
                    build.build_page("docs/index.md", "docs/index.html", out, "pandoc")
                    return (out / "docs/index.html").read_text(encoding="utf-8")

                page = generate()
                self.assertIn('href="index.html#start"', page)
                self.assertIn(build.GITHUB + "tree/main/scripts", page)
                self.assertIn(build.GITHUB + "blob/main/scripts/task.py?plain=1#L1", page)
                self.assertIn(build.GITHUB + "blob/main/scripts/README.md#two-words", page)
                self.assertTrue(build.check(out))
                with source.open("a", encoding="utf-8") as f:
                    f.write("""[missing](../scripts/missing.py)
[site](index.md#bad)
[code](../scripts/task.py#L2)
[notes](../scripts/README.md#bad)
""")
                generate()
                log = StringIO()
                with redirect_stdout(log):
                    self.assertFalse(build.check(out))
                self.assertIn("missing target ../scripts/missing.py", log.getvalue())
                self.assertEqual(log.getvalue().count("missing fragment"), 3)


if __name__ == "__main__":
    unittest.main()
