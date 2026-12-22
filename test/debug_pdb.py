"""Check the MSVC linker's final PDB for the debug_source fixture."""
from pathlib import Path
from struct import unpack_from


def _streams(data):
    # MSF 7 streams can split names across noncontiguous physical blocks.
    # See https://llvm.org/docs/PDB/MsfFile.html
    if not data.startswith(b"Microsoft C/C++ MSF 7.00"):
        raise AssertionError("expected an MSF 7 PDB")
    block, _, _, size, _, index = unpack_from("<6I", data, 32)

    def read(table, offset, length):
        count = (length + block - 1) // block
        pages = unpack_from(f"<{count}I", table, offset)
        return b"".join(data[i * block:(i + 1) * block] for i in pages)[:length]

    directory = read(data, index * block, size)
    count, = unpack_from("<I", directory)
    offset = 4 + 4 * count
    for length in unpack_from(f"<{count}I", directory, 4):
        if length == 0xffffffff:  # absent stream
            length = 0
        yield read(directory, offset, length)
        offset += 4 * ((length + block - 1) // block)


def _procedure_names(symbols):
    # CodeView lengths exclude the length field. S_PROCREF and S_LPROCREF
    # have a checksum, a symbol offset and a module index before the name.
    # See LLVM's CodeView/SymbolRecord.h (ProcRefSym).
    names = set()
    offset = 0
    while offset < len(symbols):
        if len(symbols) - offset < 4:
            raise ValueError("truncated CodeView header")
        length, kind = unpack_from("<HH", symbols, offset)
        end = offset + 2 + length
        if length < 2 or end > len(symbols):
            raise ValueError("invalid CodeView record length")
        if kind in (0x1125, 0x1127):
            start = offset + 14
            names.add(symbols[start:symbols.index(b"\0", start, end)])
        offset = end
    return names


def check_pdb(exe: Path, functions: dict) -> int:
    pdb = exe.resolve().with_suffix(".pdb")
    image = exe.read_bytes()
    data = pdb.read_bytes()
    streams = list(_streams(data))
    age, guid = unpack_from("<4s16s", streams[1], 8)
    record = b"RSDS" + guid + age + str(pdb).encode("utf-8") + b"\0"
    if record not in image:
        raise AssertionError(f"{exe} has no matching CodeView GUID, age and path for {pdb}")

    # The DBI stream records source filenames and identifies the symbol stream.
    dbi = streams[3]
    symbol_index, = unpack_from("<H", dbi, 20)
    procedures = _procedure_names(streams[symbol_index])
    for fn in functions.values():
        path = Path(fn["file"])
        if not path.is_absolute() or str(path).encode("utf-8") + b"\0" not in dbi:
            raise AssertionError(f"{pdb} missing source {path}")
        if fn["c"].encode("utf-8") not in procedures:
            raise AssertionError(f"{pdb} missing symbol {fn['c']}")
    return len(data)
