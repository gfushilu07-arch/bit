"""Exercise Git's real smart HTTPS transport against an isolated loopback service."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import groupby
import json
import os
from pathlib import Path
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

if not __debug__:
    raise RuntimeError("HTTPS mirror checks require Python assertions")


@contextmanager
def fixture(work):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GIT_", "GOOSE_", "SUNBIT_")) and not k.upper().endswith("_PROXY")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", SUNBIT_HOME=str(work / "home"), LC_ALL="C", NO_PROXY="*")

    def run(*args, error=None, cwd=work, scope=env):
        r = subprocess.run(args, cwd=cwd, env=scope, capture_output=True, timeout=40)
        assert r.returncode == (1 if error else 0), (args, r)
        assert not error or error in r.stderr, r
        return r.stdout.decode().strip()

    def repo(name, value, fmt="sha1"):
        path = work / name
        path.mkdir()

        def git(*args):
            return run("git", "-c", "user.name=Sunbit", "-c", "user.email=test@example.invalid",
                       *args, cwd=path)

        git("init", "-q", "--template=", "--object-format=" + fmt)
        (path / "dep.goose").write_text(f"namespace dep;\nfn answer() -> i32 {{ return {value}; }}\n")
        git("add", ".")
        git("commit", "-qm", "release")
        git("tag", "1.4.0")
        return git("rev-parse", "HEAD")

    oid = repo("copy.git", 42)
    assert repo("missing.git", 11) != oid
    host = "mirror.example.invalid"
    cert = work / "cert.pem"
    key = work / "key.pem"
    conf = work / "openssl.cnf"
    conf.write_text(f"[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN={host}\n"
                    f"[ext]\nsubjectAltName=DNS:{host}\nbasicConstraints=critical,CA:TRUE\n")
    run("openssl", "req", "-newkey", "rsa:2048", "-x509", "-nodes", "-days", "1",
        "-config", conf, "-keyout", key, "-out", cert)
    visits, offline, transfers = [], set(), []
    paused, resume = Event(), Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            name = target.path.split("/")[1]
            visits.append(name)
            if name in offline:
                self.send_error(503)
                return
            if name == "slow.git" and not paused.is_set():
                paused.set()
                resume.wait(30)
                return
            if name == "redirect.git":
                self.send_response(302)
                self.send_header("Location", self.path.replace(name, "copy.git"))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if name == "denied.git":
                self.send_error(403)
                return
            path = target.path.replace("/origin.git/", "/copy.git/").replace("/slow.git/", "/copy.git/")
            protocol = "" if name == "legacy.git" else self.headers.get("Git-Protocol", "")
            scope = dict(env, GIT_PROJECT_ROOT=str(work), GIT_HTTP_EXPORT_ALL="1",
                         PATH_INFO=path.replace("/legacy.git/", "/missing.git/"), GIT_PROTOCOL=protocol,
                         REQUEST_METHOD=self.command, QUERY_STRING=target.query,
                         CONTENT_TYPE=self.headers.get("Content-Type", ""),
                         CONTENT_LENGTH=self.headers.get("Content-Length", "0"))
            result = subprocess.run(["git", "http-backend"], input=self.rfile.read(int(scope["CONTENT_LENGTH"])),
                                    capture_output=True, env=scope, cwd=work, timeout=20)
            # An absent object can return a valid ERR packet.
            service = target.query or target.path.rsplit("/", 1)[-1]
            kind = b"receive" if "receive-pack" in service else b"upload"
            assert b"Content-Type: application/x-git-" + kind + b"-pack-" in result.stdout, result
            # Give GnuTLS an explicit message boundary even when this
            # single-request connection closes immediately after the body.
            headers, payload = result.stdout.split(b"\r\n\r\n", 1)
            transfers.append((name, service, len(payload)))
            self.send_response_only(200)
            self.send_header("Content-Length", str(len(payload)))
            self.flush_headers()
            self.wfile.write(headers + b"\r\n\r\n" + payload)

        do_POST = do_GET

    # Older Git releases do not support http.curloptResolve. Terminate
    # CONNECT here, without forwarding a request or resolving any names.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)

    class Loopback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_CONNECT(self):
            if self.path != host + ":443":
                self.send_error(403)
                return
            self.send_response_only(200, "Connection established")
            self.end_headers()
            with ctx.wrap_socket(self.connection, server_side=True) as tls:
                Handler(tls, self.client_address, self.server)

    with HTTPServer(("127.0.0.1", 0), Loopback) as server:
        base = f"https://{host}/"
        origin = base + "origin.git"
        env.update(GIT_SSL_CAINFO=str(cert), GIT_CONFIG_COUNT="3", NO_PROXY="",
                   GIT_CONFIG_KEY_0="http.proxy", GIT_CONFIG_VALUE_0=f"http://127.0.0.1:{server.server_port}",
                   GIT_CONFIG_KEY_1="http.followRedirects", GIT_CONFIG_VALUE_1="true",
                   GIT_CONFIG_KEY_2=f"http.{base}redirect.git.followRedirects", GIT_CONFIG_VALUE_2="true")
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield SimpleNamespace(env=env, run=run, repo=repo, base=base, origin=origin, oid=oid, transfers=transfers,
                                  visits=visits, offline=offline, paused=paused, resume=resume)
        finally:
            resume.set()
            server.shutdown()
            worker.join()


def check(bit, work):
    with fixture(work) as server:
        run, env, base = server.run, server.env, server.base
        origin, oid, visits = server.origin, server.oid, server.visits
        (work / "main.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
        (work / "bit.project").write_text('format = 1; name = "app"; entry = "main.goose";\n'
                                           f'git = [["dep", "{origin}", "{oid}"]];\n')
        run(bit, "lock")
        lock = work / "bit.lock"
        saved = lock.read_bytes()
        assert visits and set(visits) == {"origin.git"}
        assert json.loads(saved)["packages"][0]["url"] == origin

        def fetch(case, targets, expected, *, fallback=False, error=None):
            args = [arg for target in targets for arg in ("--to", base + target + ".git")]
            visits.clear()
            run(bit, "registry", "mirror", "set", "--kind", "source", "--from", origin,
                *args, *(["--allow-origin"] if fallback else []))
            assert not visits
            cache = work / case
            scope = dict(env, SUNBIT_CACHE_DIR=str(cache))
            run(bit, "fetch", "--locked", error=error, scope=scope)
            actual = [endpoint for endpoint, _ in groupby(visits)]
            assert actual == [t + ".git" for t in expected], (case, visits)
            assert lock.read_bytes() == saved
            if error:
                assert not list(cache.rglob("dep.goose"))
            else:
                path, = cache.rglob("dep.goose")
                assert run("git", "config", "--local", "--get", "remote.origin.url", cwd=path.parent) == origin
                visits.clear()
                run(bit, "fetch", "--locked", scope=scope)
                run(bit, "check", "--locked", "--offline", scope=dict(scope, GIT_ALLOW_PROTOCOL=""))
                assert not visits and lock.read_bytes() == saved

        fetch("cold", ["copy"], ["copy"])
        # The legacy server refuses unadvertised objects without telling
        # us if they exist. This is not a confirmed missing commit.
        for failure in ("redirect", "denied", "legacy"):
            fetch(failure, [failure, "copy"], [failure], fallback=True, error=b"No retry")
        fetch("only", ["missing"], ["missing"], error=b"unavailable")
        fetch("next", ["missing", "copy"], ["missing", "copy"])
        fetch("last", ["missing"], ["missing", "origin"], fallback=True)
        # A parent rule does not authorize secondary network requests.
        copy = work / "copy.git"
        manifest = work / "bit.project"
        original = manifest.read_text()

        def git(*args):
            return run("git", "-c", "user.name=Sunbit", "-c", "user.email=test@example.invalid",
                       *args, cwd=copy)

        run(bit, "registry", "mirror", "set", "--kind", "source", "--from", origin,
            "--to", base + "copy.git", "--allow-origin")
        for feature in ("submodule", "lfs"):
            git("reset", "-q", "--hard", oid)
            if feature == "submodule":
                (copy / ".gitmodules").write_text('[submodule "sub"]\npath = sub\nurl = ' + base + 'sub.git\n')
                git("update-index", "--add", "--cacheinfo", f"160000,{oid},sub")
            else:
                (copy / ".gitattributes").write_text("asset filter=lfs\n")
                (copy / "asset").write_text("version https://git-lfs.github.com/spec/v1\n"
                                           + "oid sha256:" + "0" * 64 + "\nsize 1\n")
            git("add", ".gitmodules" if feature == "submodule" else ".gitattributes")
            if feature == "lfs":
                git("add", "asset")
            git("commit", "-qm", feature)
            manifest.write_text(original.replace(oid, git("rev-parse", "HEAD")))
            visits.clear()
            run(bit, "lock", error=b"submodule" if feature == "submodule" else b"filter")
            assert lock.read_bytes() == saved and set(visits) == {"copy.git"}, visits
        # A failed package entry check must not publish the checkout.
        git("reset", "-q", "--hard", oid)
        git("mv", "dep.goose", "other.goose")
        for case in ("missing", "directory"):
            if case == "directory":
                (copy / "dep.goose").mkdir()
                (copy / "dep.goose/extra").write_bytes(b"no entry here")
                git("add", "dep.goose")
            git("commit", "-qm", case)
            missing = git("rev-parse", "HEAD")
            manifest.write_text(original.replace(oid, missing))
            run(bit, "lock", error=b"missing package entry")
            assert lock.read_bytes() == saved
            assert not any(p.is_dir() for p in (work / "home/pkg/locked").glob(f"*/*/sha1/{missing}*"))

        # The last submodule can be deleted while the metadata file remains.
        git("reset", "-q", "--hard", oid)
        (copy / ".gitmodules").write_text("# no active gitlinks\n")
        git("add", ".gitmodules")
        git("commit", "-qm", "no gitlinks")
        manifest.write_text(original.replace(oid, git("rev-parse", "HEAD")))
        run(bit, "lock")
        run(bit, "check", "--locked", "--offline")
        print("Cache: invalid entries refused before publication, metadata without gitlinks accepted")
        print("HTTPS: verified copy, redirects and 403 stopped, missing commit retried in order, warm cache offline")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit git https ") as tmp:
        check(args.exe.resolve(strict=True), Path(tmp).resolve())
