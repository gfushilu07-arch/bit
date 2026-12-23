"""Build only the private test's TLS client backend, without debug source paths."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--archive", type=Path, help="local official Mbed TLS 4.1.2 tar.bz2")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="tls-", dir=ROOT) as tmp:
        build = Path(tmp)
        # Mbed TLS debug traces include absolute __FILE__ strings even in Release.
        config = build / "release.h"
        config.write_text("#undef MBEDTLS_DEBUG_C\n", encoding="ascii")
        options = ["-DCMAKE_BUILD_TYPE=Release", "-DMBEDTLS_USER_CONFIG_FILE=" + config.as_posix()]
        if args.archive:
            options.append("-DSUNBIT_MBEDTLS_ARCHIVE=" + args.archive.resolve(strict=True).as_posix())
        if sys.platform == "win32":
            options.extend(["-A", "x64", "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded"])
        source = ROOT / "examples/tlsecho/tls/backend"
        subprocess.run(["cmake", "-S", source, "-B", build, *options], check=True)
        subprocess.run(["cmake", "--build", build, "--config", "Release", "--target", "sunbit_tls",
                        "--parallel", "4"], check=True)
        subprocess.run(["cmake", "--install", build, "--config", "Release", "--component", "client",
                        "--prefix", args.out.resolve()], check=True)


if __name__ == "__main__":
    main()
