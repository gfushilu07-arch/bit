"""Inspect locally built benchmark executables, never arbitrary downloads.

symbols counts entries in the regular symbol table (LC_SYMTAB, .symtab or
COFF), not just exports. debug includes embedded DWARF and object/PDB
references, not separate files. imports lists direct system dependencies.
"""
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "test"))
sys.path.append(str(ROOT / "bench/edit_build"))
from release_target import check_executable
from host import dependencies


def tool(name, *args):
    return subprocess.check_output(["/usr/bin/" + name, *args], text=True,
                                   env=dict(os.environ, LC_ALL="C"), timeout=30)


def macho(path):
    info = tool("otool", "-l", path)
    entry, = re.findall(r"^\s*entryoff (\d+)$", info, re.M)
    symbols, = re.findall(r"^\s*nsyms (\d+)$", info, re.M)
    imports = [Path(line.strip().rsplit(" (", 1)[0]).name
               for line in tool("otool", "-L", path).splitlines()[1:]]
    exports = re.findall(r"^\s+0x[0-9a-fA-F]+\s+\S+", tool("dyld_info", "-exports", path), re.M)
    debug = "segname __DWARF" in info or bool(re.search(r" - \w+ \w+ +OSO ", tool("nm", "-ap", path)))
    return dict(format="Mach-O", entry=int(entry), imports=imports, exports=len(exports),
                symbols=int(symbols), debug=debug)


def elf(path):
    info = tool("readelf", "-WhSd", path)
    entry, = re.findall(r"Entry point address:\s+(0x[0-9a-fA-F]+)", info)
    imports = [Path(name).name for name in re.findall(r"\(NEEDED\).*?\[(.*?)\]", info)]
    tables = tool("readelf", "-Ws", path)
    counts = re.findall(r"Symbol table '\.symtab' contains (\d+) entries", tables)
    exports = tool("nm", "-D", "--defined-only", path).splitlines()
    return dict(format="ELF", entry=int(entry, 16), imports=imports, exports=len(exports),
                symbols=int(counts[0]) if counts else 0, debug=bool(re.search(r"\s\.(?:z?debug_\S+|gnu_debug(?:alt)?link)\s", info)))


def pe(path):
    # Read PE32+ directories directly, independent of dumpbin's UI language.
    data = path.read_bytes()

    def u32(offset):
        return struct.unpack_from("<I", data, offset)[0]

    coff = u32(60) + 4
    opt = coff + 20
    sections = struct.unpack_from("<H", data, coff + 2)[0]
    start = opt + struct.unpack_from("<H", data, coff + 16)[0]

    def offset(rva):
        for i in range(sections):
            base = start + 40 * i
            address, size, raw = struct.unpack_from("<III", data, base + 12)
            if address <= rva < address + size:
                return raw + rva - address
        raise ValueError("unmapped PE directory")

    def directory(index):
        return u32(opt + 112 + 8 * index) if index < u32(opt + 108) else 0

    imports, external = [], {}
    system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
    for index, stride, field in ((1, 20, 12), (13, 32, 4)):  # import and delay-load descriptors
        if not directory(index):
            continue
        cursor = offset(directory(index))
        while u32(cursor + field):
            pos = offset(u32(cursor + field))
            name = data[pos:data.index(b"\0", pos)].decode("ascii").lower()
            if not re.fullmatch(r"[a-z0-9_.+-]+\.dll", name):
                raise ValueError("unexpected PE dependency")
            local = path.parent / name
            if local.is_file():
                external[name] = local.stat().st_size
            elif (name.startswith(("api-ms-", "ext-ms-")) or
                  ((system / name).is_file() and not name.startswith(("vcruntime", "msvcp14")))):
                imports.append(name)
            else:
                raise ValueError(f"missing application DLL: {name}")
            cursor += stride
    # Count occupied export address slots, including ordinal-only exports.
    exports = 0
    if directory(0):
        table = offset(directory(0))
        addresses = offset(u32(table + 28))
        exports = sum(bool(u32(addresses + 4 * i)) for i in range(u32(table + 20)))
    debug = False
    if directory(6):
        table = offset(directory(6))
        debug = any(u32(table + i + 12) == 2 for i in range(0, u32(opt + 164), 28))
    return dict(format="PE", entry=u32(opt + 16), symbols=u32(coff + 12), exports=exports,
                imports=imports, external=external, debug=debug)


def inspect_file(path: Path, target: str) -> dict:
    path = path.resolve()
    with path.open("rb") as stream:
        check_executable(stream, target, "benchmark program")
    if target == "windows-x64":
        result = pe(path)
    else:
        result = elf(path) if target == "linux-x64" else macho(path)
        files = dependencies(path)
        result["external"] = {Path(name).name: size for name, size in files.items()}
        if len(result["external"]) != len(files):
            raise ValueError("conflicting dependency basenames")
    if not result["entry"]:
        raise ValueError("missing program entry point")
    result["imports"] = sorted(set(result["imports"]).difference(result["external"]))
    return result
