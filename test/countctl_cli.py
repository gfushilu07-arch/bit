"""Exercise the Sunbit file client with countd and an independent wire-protocol peer."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

from countd_service import server
from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def result(code, out, err, expected_code, stdout=b"", error=None):
    # Native console text may use CRLF on Windows.
    if (code, out.replace(b"\r\n", b"\n")) != (expected_code, stdout):
        raise AssertionError((code, out, err))
    if (error is None and err) or (error is not None and error not in err):
        raise AssertionError((code, out, err))


@contextmanager
def listener(address="127.0.0.1"):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.bind((address, 0))
        sock.listen()
        sock.settimeout(15)
        yield sock, str(sock.getsockname()[1])


def wire_case(cmd, env, work, source, data, reply, error=None, *, hold_open=False, address=None, hostname=None):
    options = ["--address", address] if address else []
    if hostname is not None:
        options = ["--host", hostname]
    with listener(address or "127.0.0.1") as (sock, port):
        started = time.monotonic()
        p = subprocess.Popen([*cmd, *options, port, source], cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            try:
                peer, _ = sock.accept()
            except TimeoutError as exc:
                if p.poll() is None:
                    raise
                out, err = p.communicate()
                raise AssertionError((sock.getsockname(), p.returncode, out, err)) from exc
            with peer:
                peer.settimeout(10)
                body = bytearray()
                while chunk := peer.recv(2048):
                    body.extend(chunk)
                    if len(body) > len(data):
                        raise AssertionError("client sent more than the input file")
                if body != data:
                    raise AssertionError("wire payload differs from the input file")
                for i, part in enumerate(reply):
                    if i:
                        time.sleep(.03)
                    peer.sendall(part)
                # Byte five must fail without waiting for EOF. With unread
                # bytes the client can reset TCP before we could shut down.
                if not hold_open and sum(map(len, reply)) <= 4:
                    peer.shutdown(socket.SHUT_WR)
                # The network deadline starts between process launch and accept.
                # Include JIT startup only in the conservative lower bound.
                out, err = p.communicate(timeout=7 if hold_open else 12)
                if hold_open and time.monotonic() - started < 4.75:
                    raise AssertionError("client expired before its five-second network deadline")
            result(p.returncode, out, err, int(error is not None), b"" if error else f"{len(data)}\n".encode(), error)
        finally:
            if p.poll() is None:
                p.kill()
            p.communicate()


def suite(cmd, env, work, service):
    source = work / "输入 file.bin"

    def invoke(args, code=0, out=b"", error=None):
        p = subprocess.run([*cmd, *args], cwd=work, env=env, capture_output=True, timeout=20)
        result(p.returncode, p.stdout, p.stderr, code, out, error)

    usage = b"usage: countctl [--address IP | --host NAME] PORT FILE\n"
    invoke(["--help"], out=usage)
    for port in ["0", "65536", "-1", "abc"]:
        invoke([port, source], 2, error=usage.rstrip())
    for host in ("", "a" * 255):
        invoke(["--host", host, "80", source], 2, error=b"invalid hostname length")
    for address in ("localhost", "127.0.0.256", "[::1]", "::1%nope"):
        invoke(["--address", address, "80", source], 2, error=b"invalid numeric IP address")
    with listener() as (sock, port):
        invoke([port, source.with_suffix(".missing")], 1, error=b"cannot open")
        source.write_bytes(bytes(65537))
        invoke([port, source], 1, error=b"file exceeds")
        sock.setblocking(False)
        try:
            unexpected, _ = sock.accept()
        except BlockingIOError:
            pass
        else:
            unexpected.close()
            raise AssertionError("client connected before validating its input")

    with server([service, "3"], work, standalone_environment()) as (proc, addr):
        for data in (b"", b"\x00\r\n\xff\x1a", bytes(range(256)) * 256):
            source.write_bytes(data)
            invoke([str(addr[1]), source], out=f"{len(data)}\n".encode())
        out, err = proc.communicate(timeout=15)
        result(proc.returncode, out, err, 0, b"STOP 3 0\n")

    # Use a fresh port that has never listened. WSL can temporarily forward
    # connections to a recently closed listener, then reset them after connect.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as unused:
        unused.bind(("127.0.0.1", 0))
        port = str(unused.getsockname()[1])
    invoke([port, source], 1, error=b"cannot connect")

    data = bytes(range(256)) * 19 + b"\xff"
    source.write_bytes(data)
    expected = len(data).to_bytes(4, "big")
    for address in ("127.0.0.1", "::1"):
        wire_case(cmd, env, work, source, data, [expected], address=address)
    wire_case(cmd, env, work, source, data, [expected], hostname="localhost")
    for reply, error in [
        ([expected[:1], expected[1:3], expected[3:]], None),
        ([bytes([byte]) for byte in expected], None),
        ([], b"incomplete reply"),
        ([expected[:3]], b"incomplete reply"),
        ([expected + b"x"], b"extra bytes"),
        ([expected + expected], b"extra bytes"),
        ([expected, b"x"], b"extra bytes"),
        ([b"\xff" * 4], b"server rejected"),
        ([bytes(4)], b"different byte count"),
    ]:
        wire_case(cmd, env, work, source, data, reply, error)
    wire_case(cmd, env, work, source, data, [expected[:2]], b"request timed out", hold_open=True)
    for hostname in (None, "localhost"):
        wire_case(cmd, env, work, source, data, [expected], b"request timed out",
                  hold_open=True, hostname=hostname)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=EXAMPLES)
    parser.add_argument("--target", choices=RELEASE_TARGETS)
    args = parser.parse_args()
    bit = args.exe.resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit countctl ") as tmp:
        w = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
        if os.environ.get("GOOSE_CC"):
            env["GOOSE_CC"] = os.environ["GOOSE_CC"]
        env.update(SUNBIT_HOME=str(w / "cache"), GOOSE_HOME=str(w / "cache"), GIT_ALLOW_PROTOCOL="")
        locks = {}
        for name in ("countctl", "countd"):
            source = w / name
            shutil.copytree(args.examples / name, source, ignore=shutil.ignore_patterns(".bit.lock.guard"))
            lock = source / "bit.lock"
            locks[lock] = lock.read_bytes()

        def flags(name):
            return ["--project", w / name / "bit.project", "--locked", "--offline"]

        def build(name, opt):
            app = w / (name + opt + bit.suffix)
            subprocess.run([bit, "build", opt, *flags(name), "-o", app], cwd=w, env=env, check=True, timeout=120)
            if args.target:
                check_release_target(app, args.target)
            return app

        subprocess.run([bit, "check", *flags("countctl")], cwd=w, env=env, check=True, timeout=60)
        service = build("countd", "-O2")
        for opt in ("-O0", "-O2"):
            suite([build("countctl", opt)], standalone_environment(), w, service)
            suite([bit, "run", opt, *flags("countctl"), "--"], env, w, service)
            print(f"{opt} native and JIT: IPv4/IPv6 round trips, reply framing, errors and deadline passed", flush=True)
        if any(lock.read_bytes() != original for lock, original in locks.items()):
            raise AssertionError("offline client or server build changed its lock")


if __name__ == "__main__":
    main()
