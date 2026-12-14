"""Exercise the verified TLS pilot against a separate Python TLS server on loopback."""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
import os
import queue
from pathlib import Path
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading

from release_target import standalone_environment

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/tlsecho"


def make_certificates(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(timezone.utc)
    def issue(label, subject, *, signer=None, expired=False):
        key = ec.generate_private_key(ec.SECP256R1())
        dn = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost" if label == "wrong" else subject)])
        authority, issuer = signer if signer else (key, dn)
        cert = (x509.CertificateBuilder().subject_name(dn).issuer_name(issuer)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=4))
                .not_valid_after(now + timedelta(days=-1 if expired else 4))
                .add_extension(x509.BasicConstraints(ca=signer is None, path_length=None), critical=True))
        if signer:
            cert = (cert.add_extension(x509.SubjectAlternativeName([x509.DNSName(subject)]), critical=False)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False))
            (root / (label + ".key")).write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        (root / (label + ".pem")).write_bytes(cert.sign(authority, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
        return key, dn
    ca = issue("ca", "Sunbit local TLS fixture")
    issue("other", "Unrelated test CA")
    issue("server", "localhost", signer=ca)
    issue("expired", "localhost", signer=ca, expired=True)
    issue("wrong", "other.test", signer=ca)


def read_exact(stream, n):
    out = bytearray()
    while len(out) < n:
        part = stream.recv(min(n-len(out), 16384))
        if not part:
            raise EOFError("short request")
        out.extend(part)
    return bytes(out)


@contextmanager
def peer(root, mode, payload, *, check_close=False):
    ready_to_close = threading.Event()
    errors = []
    names = []
    label = mode if mode in {"expired", "wrong"} else "server"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(root / (label + ".pem"), root / (label + ".key"))
    ctx.set_servername_callback(lambda sock, name, sslctx: names.append(name))
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(15)
        def wait_for_client(stream):
            if not ready_to_close.wait(15):
                raise TimeoutError("client did not return from its executor")
            if check_close:
                stream.settimeout(8)
                try:
                    while stream.recv(65536):
                        pass
                except (ConnectionResetError, ssl.SSLEOFError):
                    pass

        def serve():
            try:
                raw, _ = listener.accept()
                with raw:
                    raw.settimeout(15)
                    if mode == "handshake":
                        wait_for_client(raw)
                        return
                    try:
                        channel = ctx.wrap_socket(raw, server_side=True)
                    except (ssl.SSLError, ConnectionError):
                        if mode in {"unknown", "expired", "wrong"}:
                            return
                        raise
                    with channel:
                        if mode in {"unknown", "expired", "wrong"}:
                            # A TLS 1.3 server can finish locally before the client verifies it.
                            try:
                                if channel.recv(1):
                                    raise AssertionError("plaintext before certificate verification")
                            except (ssl.SSLError, ConnectionError):
                                pass
                            return
                        if mode == "write":
                            wait_for_client(channel)
                            return
                        size, = struct.unpack(">I", read_exact(channel, 4))
                        if size != len(payload) or read_exact(channel, size) != payload:
                            raise AssertionError("different request bytes")
                        if mode == "read":
                            wait_for_client(channel)
                            return
                        echoed = payload + (b"x" if mode == "extra" else b"")
                        if mode == "short":
                            echoed = payload[:-1]
                        if mode == "mismatch":
                            echoed = b"x" + payload[1:]
                        if echoed:
                            channel.sendall(echoed[:1])
                            channel.sendall(echoed[1:])
                        if mode != "truncate":
                            try:
                                channel.unwrap().close()
                            except (ssl.SSLError, ConnectionError):
                                if mode != "extra":
                                    raise
            except Exception as e:
                errors.append(e)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield listener.getsockname()[1]
        finally:
            ready_to_close.set()
            thread.join(18)
        if thread.is_alive() or errors or (mode != "handshake" and names != ["localhost"]):
            raise AssertionError((mode, thread.is_alive(), errors, names))


@contextmanager
def raw_peer(root, request, reply, *, signal_close=None, wait_close=None, over_limit=None):
    """Hold the second response until the other TCP connection has closed."""
    errors = []
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(root / "server.pem", root / "server.key")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(12)

        def serve():
            try:
                raw, _ = listener.accept()
                with raw:
                    raw.settimeout(12)
                    with ctx.wrap_socket(raw, server_side=True) as channel:
                        if read_exact(channel, len(request)) != request:
                            raise AssertionError("request contained framing or other session's bytes")
                        if over_limit is not None:
                            if over_limit:
                                channel.sendall(reply[:over_limit])
                            channel.sendall(reply[over_limit:])
                            try:
                                if channel.recv(1):
                                    raise AssertionError("extra request data after response limit")
                            except (ConnectionResetError, ssl.SSLEOFError):
                                pass
                            return
                        channel.sendall(reply[:1])
                        if signal_close is not None:
                            try:
                                if channel.recv(1):
                                    raise AssertionError("extra data before cancellation")
                            except (ConnectionResetError, ssl.SSLEOFError):
                                pass
                            signal_close.set()
                            return
                        if wait_close is not None and not wait_close.wait(10):
                            raise AssertionError("cancelled peer remained connected")
                        channel.sendall(reply[1:])
                        channel.unwrap().close()
            except Exception as e:
                errors.append(e)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield str(listener.getsockname()[1])
        finally:
            thread.join(14)
        if thread.is_alive() or errors:
            raise AssertionError((thread.is_alive(), errors))


def check_consumers(bit, probe, work, env, certs, backend):
    flags = ["--locked", "--offline", "--project", probe / "bit.project"]
    original = (probe / "bit.lock").read_bytes()
    subprocess.run([bit, "check", *flags], check=True, env=env, timeout=60)
    source = work / "raw.bin"
    request = bytes(range(256)) * 37
    source.write_bytes(request)
    binary = bytes(range(256)) * 273
    ca = certs / "ca.pem"
    app = probe / ("probe" + bit.suffix)
    for pair in (False, True):
        if pair:
            fixture = Path(__file__).parent / "runtime/fixtures/tls_sessions.goose"
            shutil.copyfile(fixture, probe / "main.goose")
        for opt in ("-O0", "-O2"):
            subprocess.run([bit, "build", opt, *flags, "-o", app], check=True, env=env, timeout=120)
            runs = (([app], standalone_environment()), ([bit, "run", opt, *flags, "--"], env))
            lib = probe / "lib"
            if not lib.exists():
                for cmd, runenv in runs:
                    r = subprocess.run([*cmd, "localhost", "1", ca, source], env=runenv,
                                       cwd=work, capture_output=True, timeout=15)
                    if not r.returncode or r.stdout or not all(s in r.stderr for s in
                            (b"cannot load tls (", backend.name.encode(), b"check the library location")):
                        raise AssertionError(("missing TLS backend", r))
                lib.mkdir()
                shutil.copy2(backend, lib)
            for cmd, runenv in runs:
                if pair:
                    closed = threading.Event()
                    with ExitStack() as peers:
                        first = peers.enter_context(raw_peer(certs, b"alpha", b"x", signal_close=closed))
                        second = peers.enter_context(raw_peer(certs, b"bravo!", b"second", wait_close=closed))
                        limits = [peers.enter_context(raw_peer(certs, b"limit", b"abcdef", over_limit=cut))
                                  for cut in (0, 1, 0)]
                        r = subprocess.run([*cmd, first, second, ca, *limits], env=runenv, cwd=work,
                                           capture_output=True, timeout=16)
                        if r.returncode or r.stderr or r.stdout.splitlines() != [b"isolated sessions closed"]:
                            raise AssertionError(("concurrent TLS", r))
                else:
                    for size in (4095, 4096, 4097, 4096 + 65536 + 1):
                        reply = binary[:size]
                        with raw_peer(certs, request, reply) as port:
                            r = subprocess.run([*cmd, "localhost", port, ca, source], env=runenv,
                                               cwd=work, capture_output=True, timeout=16)
                            if r.returncode or r.stderr or r.stdout != reply:
                                raise AssertionError(("raw request", size, r.returncode, r.stderr, len(r.stdout)))
            print(f"{opt} native and JIT: {'isolated cancellation' if pair else 'raw TLS'} passed", flush=True)
    if (probe / "bit.lock").read_bytes() != original:
        raise AssertionError("offline probe build changed the lock")


def check_live_cleanup(bit, project, flags, work, env, certs):
    # Hold a real process alive after the normal command has returned. The
    # server must observe the socket closing before we release the process.
    (project / "main.goose").write_text(
        'import tls_client; import os; import tls;\n'
        'fn main() { let rc = tls_client::command(); assert(tls::live_sessions() == 0); print("returned"); '
        'assert(flush_stdout_checked()); var line: u8[>..] = []; read_line(line); exit(rc); }\n',
        encoding="utf-8")
    app = project / ("cleanup" + bit.suffix)
    subprocess.run([bit, "build", "-O2", *flags, "-o", app], check=True, env=env, timeout=120)
    source = work / "cleanup.bin"
    for mode in ("handshake", "read", "write"):
        payload = bytes(16*1024*1024) if mode == "write" else b"a"
        source.write_bytes(payload)
        proc = None
        try:
            with peer(certs, mode, payload, check_close=True) as port:
                proc = subprocess.Popen([app, "localhost", str(port), certs / "ca.pem", source, "1000"],
                                        env=standalone_environment(), cwd=work, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                lines = queue.Queue()
                threading.Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True).start()
                if lines.get(timeout=15).strip() != b"returned":
                    raise AssertionError((mode, "command did not return"))
            if proc.poll() is not None:
                raise AssertionError("expected the client to remain alive until after socket release")
            out, err = proc.communicate(b"done\n", timeout=5)
            if proc.returncode != 1 or out or err.splitlines() != [f"tlsecho: {mode} timed out".encode()]:
                raise AssertionError((mode, proc.returncode, out, err))
        finally:
            if proc and proc.poll() is None:
                proc.kill()
                proc.communicate()
    print("handshake, read and write timeouts closed the connection before process exit", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--project", type=Path, default=EXAMPLE)
    ap.add_argument("--backend", type=Path, required=True, help="built sunbit_tls shared library")
    ap.add_argument("--certificates", type=Path, help="directory generated by make_certificates for offline test hosts")
    args = ap.parse_args()
    bit = args.exe.resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit tls ") as temp:
        work = Path(temp)
        project = work / "tlsecho"
        probe = work / "tlsprobe"
        ignore = shutil.ignore_patterns("lib", ".bit.lock.guard")
        shutil.copytree(args.project, project, ignore=ignore)
        shutil.copytree(args.project.resolve().parent / "tlsprobe", probe, ignore=ignore)
        lib = project / "lib"
        lib.mkdir()
        shutil.copy2(args.backend.resolve(), lib)
        certs = args.certificates.resolve() if args.certificates else work
        if not args.certificates:
            make_certificates(certs)
        env = dict(os.environ, SUNBIT_HOME=str(work / "cache"))
        check_consumers(bit, probe, work, env, certs, args.backend.resolve())
        flags = ["--locked", "--offline", "--project", project / "bit.project"]
        lock = project / "bit.lock"
        original = lock.read_bytes()
        subprocess.run([bit, "check", *flags], check=True, env=env, timeout=60)
        for opt in ("-O0", "-O2"):
            app = project / ("tlsecho" + bit.suffix)
            subprocess.run([bit, "build", opt, *flags, "-o", app], check=True, env=env, timeout=120)
            for command, runenv in (([app], standalone_environment()), ([bit, "run", opt, *flags, "--"], env)):
                bad = work / "broken-ca.pem"
                bad.write_bytes(b"invalid PEM\n")
                bad_result = subprocess.run([*command, "localhost", "1", bad, bad, "5000"], env=runenv,
                                            cwd=work, capture_output=True, timeout=15)
                if (bad_result.returncode, bad_result.stdout, bad_result.stderr.splitlines()) != (1, b"", [b"tlsecho: invalid CA file"]):
                    raise AssertionError(("malformed CA", bad_result))
                small = bytes(range(256)) * 57 + b"\x00\xff"
                for mode, expected in (("echo", None), ("empty", None), ("unknown", "untrusted certificate chain"),
                                       ("wrong", "certificate hostname mismatch"), ("expired", "certificate expired"),
                                       ("handshake", "handshake timed out"), ("read", "read timed out"),
                                       ("write", "write timed out"), ("truncate", "truncated TLS stream"),
                                       ("extra", "extra echo bytes"), ("short", "incomplete TLS echo"),
                                       ("mismatch", "echo mismatch")):
                    payload = b"" if mode == "empty" else (bytes(16*1024*1024) if mode == "write" else small)
                    source = work / "input.bin"
                    source.write_bytes(payload)
                    ca = certs / ("other.pem" if mode == "unknown" else "ca.pem")
                    timeout = "1000" if mode in {"handshake", "read", "write"} else "5000"
                    with peer(certs, mode, payload) as port:
                        r = subprocess.run([*command, "localhost", str(port), ca, source, timeout], env=runenv,
                                           cwd=work, capture_output=True, timeout=18)
                        want = (1, b"", f"tlsecho: {expected}\n".encode()) if expected else (0, f"{len(payload)}\n".encode(), b"")
                        if (r.returncode, r.stdout.replace(b"\r\n", b"\n"), r.stderr.replace(b"\r\n", b"\n")) != want:
                            raise AssertionError((mode, command, r.returncode, r.stdout, r.stderr, want))
                print(f"{opt} {command[0].name}: TLS echo, verification, truncation and three deadlines passed", flush=True)
        check_live_cleanup(bit, project, flags, work, env, certs)
        if lock.read_bytes() != original:
            raise AssertionError("offline build changed the lock")


if __name__ == "__main__":
    main()
