"""Shared local smart-HTTPS registry with an author, a signed index and two read-only replicas."""
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test"), str(ROOT / "scripts")]
from public_registry import install_receiver
from setup_sqlite_projects import LIB_FILES


def size(path):
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


class Registry:
    def __init__(self, bit, root, server, padding=0):
        self.root, self.server, self.bit = root, server, bit
        self.run = server.run
        self.index = root / "index.git"
        self.url = server.base + self.index.name
        self.copies = [root / "gitee.git", root / "gitcode.git"]
        self.key = root / "publisher"
        operator = root / "operator"
        for key in (self.key, operator):
            self.run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        for repo in [self.index, *self.copies]:
            self.init(repo, bare=True)
        for repo in self.copies:
            hook = repo / "hooks/pre-receive"
            hook.parent.mkdir(exist_ok=True)
            hook.write_bytes(b"#!/bin/sh\necho read-only >&2\nexit 1\n")
            hook.chmod(0o755)
        admin = root / "admin"
        self.init(admin)
        (admin / "registry.json").write_text('{"format":1}\n')
        (admin / "publishers").mkdir()
        for name in ("_registry", "sqlite", "packindex"):
            key = operator if name == "_registry" else self.key
            (admin / f"publishers/{name}.allowed").write_text(
                'publisher namespaces="git" ' + key.with_suffix(".pub").read_text())
        # Scale only the metadata. No source repositories for the synthetic rows.
        for number in range(padding):
            name = f"pkg{number:05}"
            dest = admin / "packages" / name / "1.0.0.json"
            dest.parent.mkdir(parents=True)
            dest.write_text(json.dumps(dict(name=name, version="1.0.0", url=server.base + name + ".git",
                                            objectFormat="sha1", commit=f"{number + 1:040x}")))
        self.anchor = self.commit(admin, "Bootstrap")
        self.git(admin, "push", "-q", self.index, "main")
        install_receiver(self.index, ROOT / "scripts")
        self.git(self.index, "config", "http.receivepack", "true")

    def git(self, repo, *args):
        return self.run("git", *args, cwd=repo, scope=dict(self.server.env, GIT_ALLOW_PROTOCOL="file"))

    def init(self, path, bare=False):
        self.git(self.root, "init", "-q", "--template=", "-b", "main", "--object-format=sha1",
                 *(["--bare"] if bare else []), path)
        if not bare:
            for name, value in (("name", "Test"), ("email", "test@example.invalid")):
                self.git(path, "config", "user." + name, value)

    def commit(self, repo, message):
        self.git(repo, "add", ".")
        # Keep the same package object across independent benchmark sizes.
        stamp = "2026-12-02T01:53:07Z"
        scope = dict(self.server.env, GIT_ALLOW_PROTOCOL="file", GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        self.run("git", "commit", "-qm", message, cwd=repo, scope=scope)
        return self.git(repo, "rev-parse", "HEAD")

    def author(self, name, version, broken=False):
        path = self.root / (name + ".git")
        if not path.exists():
            self.init(path)
            self.git(path, "config", "user.signingKey", self.key)
        entry = path / (name + ".goose")
        if name == "packindex":
            body = (ROOT / "examples/packidx/packindex/packindex.goose").read_bytes()
            if broken:
                body = body.replace(b"width != 20 && width != 32", b"width != 20")
            entry.write_bytes(body + f"\n// Release {version}\n".encode())
        else:
            assert name == "sqlite"
            for rel in LIB_FILES:
                dest = path / rel
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / "examples/blobput/sqlite" / rel, dest)
        oid = self.commit(path, version)
        self.git(path, "tag", version)
        return oid

    def prepare(self, name, version, oid=None):
        path = self.root / (name + ".git")
        out = self.root / f"{name}-{version}-{'publish' if oid else 'yank'}"
        args = [self.bit, "publish" if oid else "yank", name, "--index", self.url, "--version", version]
        if oid:
            args += ["--source", self.server.base + path.name, "--rev", oid]
        dry = json.loads(self.run(*args, "--dry-run", cwd=path))
        signed = json.loads(self.run(*args, "--prepare", out, cwd=path))
        assert dry["record"] == signed["record"] and dry["base"] == signed["base"]
        assert dry["proposal"] is None and signed["proposal"]
        if name == "sqlite" and oid:
            assert signed["requirements"]["sidecars"] == ["sqlite.build"]
        return signed, out / "proposal.bundle"

    def writer(self, proposal, apply=False):
        signed, bundle = proposal
        return [sys.executable, "-I", ROOT / "scripts/accept_registry.py", "--index", self.url,
                "--base", signed["base"], "--bundle", bundle,
                *(["--apply", signed["proposal"]] if apply else [])]

    def submit(self, name, version, oid=None):
        proposal = self.prepare(name, version, oid)
        reviewed = json.loads(self.run(*self.writer(proposal)))
        applied = json.loads(self.run(*self.writer(proposal, apply=True)))
        assert reviewed["status"] == "reviewed" and applied["status"] == "applied"
        assert reviewed["proposal"] == applied["main"] == proposal[0]["proposal"]
        return applied["main"]

    def sync(self, head, backup=None):
        args = [sys.executable, "-I", ROOT / "scripts/registry_replicas.py", "--index", self.index,
                "--origin", self.url, "--root", self.anchor, "--head", head, "--sync",
                "--confirmed-at", str(int(time.time())), "--max-age", "3600"]
        for repo in self.copies:
            args += ["--replica", self.server.base + repo.name, repo]
        if backup:
            args += ["--backup", backup]
        self.server.visits.clear()
        report = json.loads(self.run(*args))
        assert not self.server.visits and report["sources"] == "not-checked"
        assert all(r["head"] == head and r["state"] == "current" for r in report["replicas"])
        return report

    def client(self, name, replica=0):
        env = dict(self.server.env, SUNBIT_HOME=str(self.root / (name + "-home")),
                   SUNBIT_CACHE_DIR=str(self.root / (name + "-cache")))
        self.run(self.bit, "registry", "mirror", "set", "--kind", "index", "--from", self.url,
                 "--to", self.server.base + self.copies[replica].name, "--allow-origin", scope=env)
        return env

    def check_inventory(self, *sources):
        expected = set(self.git(self.index, "rev-list", "--objects", "--no-object-names", "main").splitlines())
        for source in sources:
            assert source not in expected
            for name in ("packindex", "sqlite"):
                path = self.root / (name + ".git")
                if path.exists() and source in self.git(path, "rev-list", "--all").splitlines():
                    assert self.git(path, "rev-parse", source + ":" + name + ".goose") not in expected
        for repo in (self.index, *self.copies):
            objects = self.git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
            assert set(objects.splitlines()) == expected
