// Validate the host linker output before publishing a private native test.
// Only the 64-bit little-endian formats used by our desktop builds.
#pragma once

namespace goose {
namespace debug_symbols {

// Fields can be unaligned. Check bounds before slicing or copying any bytes.
struct Invalid {};
struct Bytes {
    string_view data;
    string_view slice(uint64_t offset, uint64_t size) const {
        if (offset > data.size() || size > data.size() - offset) throw Invalid {};
        return data.substr(offset, size);
    }
    template<class T = uint32_t> T read(uint64_t offset) const {
        static_assert(std::endian::native == std::endian::little);
        T result;
        memcpy(&result, slice(offset, sizeof result).data(), sizeof result);
        return result;
    }
};

#ifdef _WIN32
// PE32+ debug data directory, IMAGE_DEBUG_TYPE_CODEVIEW. Follow the section
// mapping rather than searching arbitrary program data for an RSDS string.
inline string_view CodeView(Bytes image, string_view path) {
    if (image.slice(0, 2) != "MZ") throw Invalid {};
    uint64_t pe = image.read(60);
    if (image.slice(pe, 4) != string_view("PE\0\0", 4)) throw Invalid {};
    auto count = image.read<uint16_t>(pe + 6);
    Bytes opt { image.slice(pe + 24, image.read<uint16_t>(pe + 20)) };
    if (opt.read<uint16_t>(0) != 0x20b || opt.read(108) < 7) throw Invalid {};
    auto rva = opt.read(112 + 6 * 8), length = opt.read(116 + 6 * 8);
    if (!length || length % 28) throw Invalid {};
    auto sections = pe + 24 + opt.data.size();
    string_view id;
    for (unsigned i = 0; i < count; ++i) {
        Bytes section { image.slice(sections + 40 * i, 40) };
        auto base = section.read(12), size = section.read(16);
        Bytes raw { image.slice(section.read(20), size) };
        if (rva < base || rva - base >= size) continue;
        Bytes entries { raw.slice(rva - base, length) };
        for (size_t j = 0; j < length; j += 28) {
            if (entries.read(j + 12) != 2) continue;
            Bytes cv { image.slice(entries.read(j + 24), entries.read(j + 16)) };
            if (!id.empty() || cv.slice(0, 4) != "RSDS") throw Invalid {};
            auto name = cv.data.substr(0, cv.data.find('\0', 24));
            if (name.size() == cv.data.size() || name.size() != path.size() + 24) throw Invalid {};
            for (size_t n = 0; n < path.size(); ++n) {
                auto c = name[n + 24];
                if ((c == '\\' ? '/' : c) != path[n]) throw Invalid {};
            }
            id = cv.slice(4, 20);  // GUID followed by age
        }
    }
    if (id.empty()) throw Invalid {};
    return id;
}

// LLVM PDB/MsfFile, PdbStream and DbiStream. Both the stream directory
// and each stream it describes can span non-contiguous blocks.
inline bool Match(Bytes image, Bytes pdb, string_view marker, string_view path) {
    constexpr char magic[] = "Microsoft C/C++ MSF 7.00\r\n\x1a" "DS\0\0";
    if (pdb.slice(0, 32) != string_view(magic, 32)) return false;
    uint64_t block = pdb.read(32), size = pdb.read(44);
    if (block < 512 || block > 65536 || (block & (block - 1)) ||
        block * pdb.read(40) != pdb.data.size() || size > pdb.data.size()) return false;
    Bytes map { pdb.slice(block * pdb.read(52), block) };
    auto word = [&](uint64_t offset) {
        if (offset + 4 > size) throw Invalid {};
        return pdb.read(block * map.read(4 * (offset / block)) + offset % block);
    };
    auto id = CodeView(image, path);
    uint64_t count = word(0), offset = 4 * (1 + count);
    if (count < 4 || offset > size) return false;
    unsigned symbols = 0xffff;
    for (uint64_t i = 0; i < count; ++i) {
        uint64_t length = word(4 * (1 + i));
        if (length == UINT32_MAX) length = 0;
        auto pages = (length + block - 1) / block;
        if (offset + 4 * pages > size) return false;
        auto page = [&](uint64_t n) {
            return pdb.slice(block * word(offset + 4 * n), block);
        };
        if (i == 1) {
            if (length < 28 || id.substr(0, 16) != page(0).substr(12, 16) ||
                id.substr(16) != page(0).substr(8, 4)) return false;
        } else if (i == 3) {
            if (length < 64) return false;
            Bytes dbi { page(0) };
            if (dbi.read(0) != UINT32_MAX || dbi.read(4) != 19990903 ||
                id.substr(16) != dbi.slice(8, 4)) return false;
            symbols = dbi.read<uint16_t>(20);
            if (symbols <= 3 || symbols == 0xffff || symbols >= count) return false;
        } else if (i == symbols) {
            // S_GDATA32 carries type, offset and segment before the name.
            // A public-only PDB lacks this record. Read across page breaks.
            for (uint64_t pos = 0; pos + 4 <= length;) {
                Bytes header { page(pos / block) };
                auto end = pos + 2 + header.read<uint16_t>(pos % block);
                if (end < pos + 4 || end > length || end % 4) return false;
                if (header.read<uint16_t>(pos % block + 2) == 0x110d &&
                    end >= pos + 15 + marker.size()) {
                    auto byte = [&](uint64_t at) { return page(at / block)[at % block]; };
                    size_t j = 0;
                    while (j < marker.size() && byte(pos + 14 + j) == marker[j]) ++j;
                    if (j == marker.size() && !byte(pos + 14 + j)) return true;
                }
                pos = end;
            }
            return false;
        }
        offset += 4 * pages;
    }
    return false;
}
#elif defined(__APPLE__)
// mach-o/loader.h: LC_UUID ties the executable to its thin dSYM.
// A truncated dSYM can retain the UUID while losing its DWARF payload.
inline string_view MachUUID(Bytes file, uint32_t type, string_view marker) {
    if (file.read(0) != 0xfeedfacf || file.read(12) != type) throw Invalid {};
    Bytes commands { file.slice(32, file.read(20)) };
    string_view uuid;
    bool info = false, line = false, marked = false;
    for (auto count = file.read(16); count; --count) {
        auto size = commands.read(4);
        if (size < 8 || size % 8) throw Invalid {};
        Bytes cmd { commands.slice(0, size) };
        commands.data.remove_prefix(size);
        if (cmd.read(0) == 0x1b) {
            if (!uuid.empty() || size != 24) throw Invalid {};
            uuid = cmd.slice(8, 16);
        } else if (cmd.read(0) == 0x19) {  // LC_SEGMENT_64
            file.slice(cmd.read<uint64_t>(40), cmd.read<uint64_t>(48));
            if (type != 10) continue;  // MH_DSYM
            for (uint64_t i = 0; i < cmd.read(64); ++i) {
                Bytes section { cmd.slice(72 + 80 * i, 80) };
                if (section.slice(16, 8) != string_view("__DWARF\0", 8)) continue;
                auto data = file.slice(section.read(48), section.read<uint64_t>(40));
                if (data.empty()) continue;
                auto name = section.slice(0, 13);
                if (name.starts_with(string_view("__debug_str\0", 12)))
                    marked = data.find(marker) != string_view::npos;
                info |= name == string_view("__debug_info\0", 13);
                line |= name == string_view("__debug_line\0", 13);
            }
        }
    }
    if (uuid.empty() || !commands.data.empty() || (type == 10 && !(info && line && marked))) throw Invalid {};
    return uuid;
}

inline bool Match(Bytes image, Bytes symbols, string_view marker, string_view) {
    return MachUUID(image, 2, {}) == MachUUID(symbols, 10, marker);
}
#else
// ELF64 section table. Require file-backed DWARF even when the stripped
// program still contains a regular symbol table or debug section names.
inline bool Match(Bytes image, Bytes symbols, string_view marker, string_view) {
    if (!symbols.data.empty() || image.slice(0, 6) != "\x7f" "ELF\x02\x01" ||
        image.read<uint16_t>(58) != 64) return false;
    auto type = image.read<uint16_t>(16);
    if (type != 2 && type != 3) return false;  // ET_EXEC or PIE
    auto count = image.read<uint16_t>(60), index = image.read<uint16_t>(62);
    if (!index || index >= count) return false;
    Bytes table { image.slice(image.read<uint64_t>(40), 64 * count) };
    auto payload = [&](size_t pos) {
        return image.slice(table.read<uint64_t>(pos + 24), table.read<uint64_t>(pos + 32));
    };
    if (table.read(64 * index + 4) != 3) return false;  // SHT_STRTAB
    Bytes names { payload(64 * index) };
    bool info = false, line = false, marked = false;
    for (size_t i = 64; i < table.data.size(); i += 64) {
        if (table.read(i + 4) != 1) continue;  // SHT_PROGBITS
        auto offset = table.read(i);
        if (offset >= names.data.size()) return false;
        auto name = names.data.substr(offset);
        if (name.starts_with(string_view(".debug_str\0", 11)))
            marked = payload(i).find(marker) != string_view::npos;
        if (name.starts_with(string_view(".debug_info\0", 12))) info = !payload(i).empty();
        if (name.starts_with(string_view(".debug_line\0", 12))) line = !payload(i).empty();
    }
    return info && line && marked;
}
#endif

}  // namespace debug_symbols

inline bool DebugSymbolsMatch(string_view program, string_view symbols, string_view marker, string_view path) {
    try {
        return !marker.empty() && debug_symbols::Match({ program }, { symbols }, marker, path);
    } catch (debug_symbols::Invalid &) {
        return false;
    }
}

}  // namespace goose
