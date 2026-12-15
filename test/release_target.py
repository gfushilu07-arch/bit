"""Check release executable formats and target architectures."""
import os
import subprocess
import sys

RELEASE_TARGETS = ("linux-x64", "windows-x64", "macos-x64", "macos-arm64")


def standalone_environment():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_", "DYLD_"))}
    env.pop("LD_LIBRARY_PATH", None)
    env["PATH"] = ""
    return env


def check_executable(stream, target, name):
    """Check a single-target executable header, including in a foreign archive."""
    header = stream.read(64)
    if target == "linux-x64":
        # ELF identification: 64-bit, little endian, current version.
        # Accept both a fixed-address executable and a PIE.
        if (len(header) == 64 and header.startswith(b"\x7fELF\x02\x01\x01")
                and int.from_bytes(header[16:18], "little") in (2, 3)
                and int.from_bytes(header[18:20], "little") == 62):  # EM_X86_64
            return
    elif target == "windows-x64" and len(header) == 64 and header.startswith(b"MZ"):
        # e_lfanew locates the PE signature, COFF header and optional header.
        stream.seek(int.from_bytes(header[60:64], "little"))
        pe = stream.read(26)
        characteristics = int.from_bytes(pe[22:24], "little")
        if (len(pe) == 26 and pe.startswith(b"PE\0\0")
                and int.from_bytes(pe[4:6], "little") == 0x8664  # IMAGE_FILE_MACHINE_AMD64
                and characteristics & 0x0002 and not characteristics & 0x2000  # executable, not DLL
                and int.from_bytes(pe[20:22], "little") >= 2  # optional header contains its magic
                and int.from_bytes(pe[24:26], "little") == 0x20b):  # PE32+
            return
    elif target in ("macos-x64", "macos-arm64"):
        # Little-endian mach_header_64, CPU_TYPE_X86_64 or ARM64, MH_EXECUTE.
        cpu = 0x01000007 if target == "macos-x64" else 0x0100000C
        if (len(header) >= 32 and header.startswith(b"\xcf\xfa\xed\xfe")
                and int.from_bytes(header[4:8], "little") == cpu
                and int.from_bytes(header[12:16], "little") == 2):
            return
    raise ValueError(f"{name}: expected a {target} executable")


def check_release_target(binary, target):
    with binary.open("rb") as stream:
        try:
            check_executable(stream, target, binary)
        except ValueError as error:
            raise SystemExit(str(error)) from None
    if sys.platform == "darwin" and target.startswith("macos-"):
        arch = "x86_64" if target == "macos-x64" else "arm64"
        actual = subprocess.check_output(["/usr/bin/lipo", "-archs", binary], text=True).split()
        if actual != [arch]:
            raise SystemExit(f"{binary}: expected {arch}, found {' '.join(actual)}")
