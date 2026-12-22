"""Create local Git repositories with two independent, version-locked bit lang consumers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
VERSION = "1.0.0"
SOURCE_SHA256 = "3c5185d5f6640982123f30277f10c8f0c7d4e270895e7dddbe810c932caf6e17"


def setup(bit, out, *, registry=False):
    source = (EXAMPLES / "packidx/packindex/packindex.goose").read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("packindex source differs from release 1.0.0")
    # No global Git hooks, identity, signing settings or URL rewrites participate.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("SUNBIT_CACHE_DIR", None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               GIT_AUTHOR_NAME="Sunbit Examples", GIT_COMMITTER_NAME="Sunbit Examples",
               GIT_AUTHOR_EMAIL="examples@sunbit.invalid", GIT_COMMITTER_EMAIL="examples@sunbit.invalid")
    def git(cwd, *args, extra=None):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", f"core.excludesFile={os.devnull}", *args],
                                       cwd=cwd, env={**env, **(extra or {})}, text=True).strip()

    def init(name):
        directory = out / name
        directory.mkdir()
        git(directory, "init", "--template=", "--initial-branch=main", "--object-format=sha1", "-q")
        return directory

    out.mkdir(parents=True, exist_ok=False)
    try:
        library = init("packindex")
        (library / "packindex.goose").write_bytes(source)
        git(library, "add", "packindex.goose")
        date = "2026-12-02T01:53:07Z"
        git(library, "commit", "-qm", "Release packindex 1.0.0",
            extra=dict(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date))
        git(library, "tag", VERSION)
        oid = git(library, "rev-parse", "HEAD")
        if registry:
            index = init("index")
            (index / "registry.json").write_text('{"format":1}\n', encoding="utf-8")
            records = index / "packages/packindex"
            records.mkdir(parents=True)
            release = dict(name="packindex", version=VERSION, url=library.as_uri(), objectFormat="sha1", commit=oid)
            (records / f"{VERSION}.json").write_text(json.dumps(release) + "\n", encoding="utf-8")
            scripts = Path(__file__).resolve().parent
            (index / "tools").mkdir()
            (index / ".github/workflows").mkdir(parents=True)
            shutil.copyfile(scripts / "check_registry.py", index / "tools/check_registry.py")
            shutil.copyfile(scripts / "registry-review.yml", index / ".github/workflows/registry.yml")
            git(index, "add", "registry.json", "packages", "tools", ".github")
            git(index, "commit", "-qm", f"Index packindex {VERSION}")
        for name in ("packstat", "packwhere"):
            project = init(name)
            shutil.copyfile(EXAMPLES / name / "main.goose", project / "main.goose")
            dependency = (f'registries = [["team", "{index.as_uri()}"]];\n'
                          f'releases = [["packindex", "team", "{VERSION}"]];' if registry else
                          f'git = [["packindex", "{library.as_uri()}", "{VERSION}"]];')
            (project / "bit.project").write_text(
                f'format = {2 if registry else 1};\nname = "{name}";\nentry = "main.goose";\n{dependency}\n',
                encoding="utf-8", newline="\n")
            (project / ".gitignore").write_text(".bit.lock.guard\nbit.lock.*.tmp\n", encoding="utf-8")
            (project / "README.md").write_text(
                f"# {name}\n\n本工程依赖 packindex {VERSION}。在本目录运行以下命令可使用已预取的独立缓存。\n\n"
                f'```sh\nexport SUNBIT_HOME="$(cd ../caches/{name} && pwd)"\n'
                f"bit build --locked --offline -o {name}\n./{name} --help\n```\n\n"
                f"在 PowerShell 中使用 `$env:SUNBIT_HOME = (Resolve-Path ../caches/{name}).Path`，"
                f"并将输出文件命名为 `{name}.exe`。\n", encoding="utf-8")
            subprocess.run([bit, "lock"], cwd=project,
                           env={**env, "SUNBIT_HOME": str(out / "caches" / name)}, check=True)
            git(project, "add", ".gitignore", "README.md", "bit.project", "bit.lock", "main.goose")
            git(project, "commit", "-qm", f"Build {name} with packindex {VERSION}")
        return oid
    except BaseException:
        # Git uses read-only object files on Windows.
        def remove_readonly(function, path, error):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            function(path)
        shutil.rmtree(out, onerror=remove_readonly)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True, help="path to bit")
    parser.add_argument("--out", type=Path, required=True, help="new directory for the repositories and both caches")
    parser.add_argument("--registry", action="store_true", help="resolve releases through a separate private Git index")
    args = parser.parse_args()
    out = args.out.resolve()
    oid = setup(args.exe.resolve(strict=True), out, registry=args.registry)
    print(f"packstat and packwhere use packindex {VERSION} at {oid}\n{out}")
