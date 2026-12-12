// SUNB-45. Only linked into the opt-in experimental compiler. The independent
// producer in snapshot.py derives its expected digest from Git objects.
#include "../src/includes.h"
#include "../src/utils.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#elif defined(__APPLE__)
#include <CommonCrypto/CommonDigest.h>
#else
#include <openssl/sha.h>
#endif

namespace goose {
namespace {
namespace fs = std::filesystem;

string Sha256(const string &bytes) {
    unsigned char sum[32];
    if (bytes.size() > UINT32_MAX) throw CompileError { "input too large for snapshot experiment" };
#ifdef _WIN32
    if (BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, (PUCHAR)bytes.data(),
                   (ULONG)bytes.size(), sum, sizeof sum) < 0)
#elif defined(__APPLE__)
    if (!CC_SHA256(bytes.data(), (CC_LONG)bytes.size(), sum))
#else
    if (!SHA256((const unsigned char *)bytes.data(), bytes.size(), sum))
#endif
        throw CompileError { "SHA-256 failed" };
    constexpr char hex[] = "0123456789abcdef";
    string result;
    for (auto c : sum) {
        result += hex[c >> 4];
        result += hex[c & 15];
    }
    return result;
}

fs::file_status EntryStatus(const fs::path &path) {
#ifdef _WIN32
    auto flags = GetFileAttributesW(path.c_str());
    if (flags != INVALID_FILE_ATTRIBUTES && (flags & FILE_ATTRIBUTE_REPARSE_POINT))
        throw CompileError { "unsupported Windows reparse point" };
#endif
    return fs::symlink_status(path);
}

string TreeDigest(const fs::path &slot, const string &url, const string &commit) {
    auto root = slot / "src";
    auto links = slot / "gitlinks";
    string bytes;
    if (!fs::is_directory(EntryStatus(slot)) || !fs::is_directory(EntryStatus(root)) ||
        !fs::is_regular_file(EntryStatus(links)) || !LoadFile(links.generic_string(), bytes))
        throw CompileError { "missing source or gitlinks" };
    for (auto &entry : fs::directory_iterator(slot))
        if (entry.path() != root && entry.path() != links) throw CompileError { "unexpected snapshot entry" };

    // Netstring lengths are byte counts. Names may contain tabs or newlines.
    string manifest = cat("sunbit-snapshot-v1\n", url.size(), ":", url, commit, "\n", Sha256(bytes));
    map<string, string> records;
    for (auto &entry : fs::recursive_directory_iterator(root)) {
        auto &path = entry.path();
        auto name = path.lexically_relative(root).generic_string();
        auto status = EntryStatus(path);
        string value;
        if (fs::is_directory(status)) value = "d";
        else if (fs::is_symlink(status)) value = "l" + Sha256(fs::read_symlink(path).string());
        else if (fs::is_regular_file(status)) {
            if (!LoadFile(path.generic_string(), bytes)) throw CompileError { cat("cannot read ", name) };
            unsigned mode = 0;
#ifndef _WIN32
            mode = (unsigned)status.permissions() & 0111;
#endif
            value = cat("f", mode, ":", Sha256(bytes));
        } else throw CompileError { cat("unsupported file type for ", name) };
        if (!records.emplace(name, value).second) throw CompileError { cat("duplicate path ", name) };
    }
    for (auto &[name, value] : records) Append(manifest, name.size(), ":", name, value);
    return Sha256(manifest);
}
}  // namespace

string VerifiedSnapshot(const string &cache, const string &name, const string &url,
                        const string &commit, const string &digest, string &cachekey) {
    auto key = "snap-v1/" + digest;
    auto base = cat(cache, "/pkg/", key);
    auto slot = base;
    auto failure = [&](const string &reason) {
        return CompileError { cat("snapshot for ", name, " at ", commit, " in ", slot, ": ", reason,
                                  ". Re-export the locked revision with bench/snapshot.py") };
    };
    try {
        // As in LockedGitRoot, an old reader keeps its original directory.
        unsigned generation = 0;
        while (fs::exists(fs::symlink_status(cat(base, ".repair", generation + 1)))) ++generation;
        auto suffix = generation ? cat(".repair", generation) : string();
        slot += suffix;
        if (TreeDigest(slot, url, commit) != digest) throw CompileError { "source digest mismatch" };
        cachekey = key + suffix;
        return slot + "/src";
    } catch (const fs::filesystem_error &e) {
        throw failure(e.what());
    } catch (const CompileError &e) {
        throw failure(e.msg);
    }
}
}  // namespace goose
