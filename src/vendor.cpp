// sunbit-vendor-v1. Walk the locked object graph, never the checkout's
// working files. The disk-only walk starts at the same trusted commit IDs.
#include "includes.h"
#include "utils.h"
#include "process.h"
#include "vendor.h"
#include "vendor_hash.h"
#if defined(__linux__)
#include <fcntl.h>
#include <unistd.h>
#include <sys/syscall.h>
#endif

namespace goose {

string ContentDigest(string_view bytes) {
    VendorHash sha(false);
    sha.Update(bytes);
    return sha.Finish();
}

namespace {
namespace fs = filesystem;
#include "vendor_names.inc"

string NameKey(const string &name) {
    // NFD(casefold(name)) compares equal exactly when NFC(casefold(name))
    // does. Preserve original bytes for both Git hashing and filesystem I/O.
    auto lookup = [](unsigned cp) -> const Fold * {
        auto it = lower_bound(begin(folds), end(folds), cp, [](const Fold &f, unsigned c) { return f.code < c; });
        return it != end(folds) && it->code == cp ? it : nullptr;
    };
    string key;
    vector<pair<unsigned, unsigned>> marks;
    auto flush = [&] {
        stable_sort(marks.begin(), marks.end(), [](auto a, auto b) { return a.first < b.first; });
        for (auto [order, cp] : marks) key.append((const char *)&cp, sizeof cp);
        marks.clear();
    };
    auto append = [&](unsigned cp) {
        auto row = lookup(cp);
        if (row && row->order) marks.emplace_back(row->order, cp);
        else {
            if (!marks.empty()) flush();
            key.append((const char *)&cp, sizeof cp);
        }
    };
    for (auto p = name.data(), last = p + name.size(); p < last;) {
        auto seq = Utf8CharAt(p, last);
        if (seq.empty()) throw CompileError { "non-UTF-8 name in Git tree" };
        unsigned cp = (unsigned char)*p++;
        if (seq.size() > 1) {
            cp &= 0x7f >> seq.size();
            for (size_t i = 1; i < seq.size(); ++i) cp = cp * 64 + (*p++ & 63);
        }
        if (auto row = lookup(cp)) {
            for (auto part : row->parts) if (part) append(part);
        } else append(cp);
    }
    flush();
    return key;
}

void CheckName(const string &name, set<string> &seen) {
    string lower = name;
    for (auto &c : lower) if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
    auto base = lower.substr(0, lower.find('.'));
    while (!base.empty() && base.back() == ' ') base.pop_back();
    if (name.empty() || lower == ".git" || lower == ".gitattributes" || name.back() == '.' ||
        name.back() == ' ' || name.find_first_of("<>:\"/\\|?*") != string::npos ||
        any_of(name.begin(), name.end(), [](unsigned char c) { return c < 32; }) ||
        WindowsDeviceStem(base))
        throw CompileError { cat("nonportable name in Git tree: ", name) };
    if (lower.ends_with(".build"))
        throw CompileError { cat("native package ", name, " requires a Git checkout. ",
                                 "Run bit fetch --locked, then bit build --locked --offline without --vendored. ",
                                 "Supply the required native libraries on the target system.") };
    if (!seen.insert(NameKey(name)).second)
        throw CompileError { cat("duplicate or case-colliding name: ", name) };
}

fs::file_status Status(const fs::path &path) {
#ifdef _WIN32
    auto attrs = GetFileAttributesW(path.c_str());
    if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT))
        throw CompileError { cat("unsupported reparse point: ", path.string()) };
#endif
    return fs::symlink_status(path);
}

void Directory(const fs::path &path, bool create) {
    if (create ? !fs::create_directory(path) : !fs::is_directory(Status(path)))
        throw CompileError { cat("expected directory ", path.string()) };
}

void Entries(const fs::path &dir, const set<string> &expected) {
    size_t count = 0;
    for (auto &entry : fs::directory_iterator(dir)) {
        if (!expected.contains(entry.path().filename().string()))
            throw CompileError { cat("unexpected vendor entry ", entry.path().string()) };
        ++count;
    }
    if (count != expected.size()) throw CompileError { cat("missing entries under ", dir.string()) };
}

using File = unique_ptr<FILE, decltype(&fclose)>;
File Open(const fs::path &path, bool write, optional<bool> executable = {}) {
    if (!write) {
        auto status = Status(path);
        if (!fs::is_regular_file(status)) throw CompileError { cat("expected regular file ", path.string()) };
#ifndef _WIN32
        if (executable && ((unsigned)status.permissions() & 0111) != (*executable ? 0111u : 0u))
            throw CompileError { cat("execute bits differ: ", path.string()) };
#else
        (void)executable; // Tree rejects 100755 on Windows, including on export.
#endif
    }
#ifdef _WIN32
    auto f = _wfopen(path.c_str(), write ? L"wbx" : L"rb");
#else
    auto f = fopen(path.c_str(), write ? "wbx" : "rb");
#endif
    if (!f) throw CompileError { cat("cannot open ", path.string(), ": ", strerror(errno)) };
    return File(f, fclose);
}

void Finish(File &file, const fs::path &path) {
    if (fclose(file.release())) throw CompileError { cat("cannot finish ", path.string(), ": ", strerror(errno)) };
}

// Request one object at a time. This bounds memory for large blobs and
// avoids starting a Git process per file. No text conversions or filters.
struct Batch {
    FILE *request, *reply;
    void Copy(const string &kind, const string &oid, const fs::path &path) {
        char header[128];
        auto prefix = cat(oid, " ", kind, " ");
        if (fprintf(request, "%s\n", oid.c_str()) < 0 || fflush(request) ||
            !fgets(header, sizeof header, reply) || !string_view(header).starts_with(prefix))
            throw CompileError { cat("cannot read locked ", kind, " ", oid, " from Git") };
        uint64_t left;
        auto end = header + strlen(header);
        auto result = from_chars(header + prefix.size(), end, left);
        if (result.ec != errc() || result.ptr == end || *result.ptr != '\n')
            throw CompileError { cat("invalid Git size for ", oid) };
        auto output = Open(path, true);
        char buf[65536];
        while (left) {
            auto n = (size_t)min<uint64_t>(left, sizeof buf);
            if (fread(buf, 1, n, reply) != n) throw CompileError { cat("short Git object ", oid) };
            if (fwrite(buf, 1, n, output.get()) != n)
                throw CompileError { cat("cannot write ", path.string(), ": ", strerror(errno)) };
            left -= n;
        }
        if (fgetc(reply) != '\n') throw CompileError { cat("invalid Git object boundary for ", oid) };
        Finish(output, path);
    }
};

string ReadObject(const fs::path &path, const string &kind, const string &oid,
                  bool keep_blob = false, optional<bool> executable = {}) {
    auto input = Open(path, false, executable);
    auto left = fs::file_size(path);
    VendorHash digest(oid.size() == 40);
    digest.Update(cat(kind, " ", left, '\0'));
    string body;
    char buf[65536];
    while (left) {
        auto n = (size_t)min<uintmax_t>(left, sizeof buf);
        if (fread(buf, 1, n, input.get()) != n) throw CompileError { cat("short read at ", path.string()) };
        digest.Update({ buf, n });
        // A commit can have a very large message. Hash every byte but
        // keep only the leading "tree <oid>\n" for the graph walk.
        if (kind == "tree" || keep_blob) body.append(buf, n);
        else if (kind == "commit" && body.empty()) body.append(buf, min(n, oid.size() + 6));
        left -= n;
    }
    if (fgetc(input.get()) != EOF || ferror(input.get()) || digest.Finish() != oid)
        throw CompileError { cat(kind, " does not match ", oid, " at ", path.string()) };
    return body;
}

struct VendorTree {
    fs::path dir;
    bool writing;
    string git;
    VendorSources *reader = nullptr;
    set<string> objects;
    struct Module { fs::path source, target; string oid; };
    vector<Module> pending;

    string Metadata(Batch *batch, const string &kind, const string &oid) {
        auto path = dir / "objects" / oid;
        if (objects.insert(oid).second && batch) batch->Copy(kind, oid, path);
        return ReadObject(path, kind, oid);
    }

    void Tree(Batch *batch, const Module &mod, size_t depth) {
        if (depth > 256) throw CompileError { "vendor tree too deep" };
        auto raw = Metadata(batch, "tree", mod.oid);
        Directory(mod.target, writing);
        set<string> names, folded;
        for (size_t i = 0; i < raw.size();) {
            auto space = raw.find(' ', i), zero = raw.find('\0', i);
            auto width = mod.oid.size() / 2;
            if (space >= zero || zero == string::npos || raw.size() - zero <= width)
                throw CompileError { cat("malformed Git tree ", mod.oid) };
            auto mode = raw.substr(i, space - i), name = raw.substr(space + 1, zero - space - 1);
            auto child = VendorHash::Hex(string_view(raw).substr(zero + 1, width));
            i = zero + 1 + width;
            CheckName(name, folded);
            names.insert(name);
            auto path = mod.target / name;
            if (mode == "40000") Tree(batch, { mod.source / name, path, child }, depth + 1);
            else if (mode == "160000") pending.push_back({ mod.source / name, path, child });
            else {
                bool executable = mode == "100755";
                if (!executable && mode != "100644")
                    throw CompileError { cat("unsupported Git mode ", mode, " for ", path.string()) };
#ifdef _WIN32
                if (executable) throw CompileError { cat("cannot preserve execute bits for ", name) };
#endif
                if (batch) {
                    batch->Copy("blob", child, path);
#ifndef _WIN32
                    // fopen already applied the user's umask. Restore only
                    // the executable bits that Git actually records.
                    if (executable) fs::permissions(path, fs::perms(0111), fs::perm_options::add);
#endif
                } else {
                    ReadObject(path, "blob", child, false, executable);
                    if (reader && name.ends_with(".goose")) reader->ids.emplace(path.generic_string(), child);
                }
            }
        }
        if (!writing) Entries(mod.target, names);
    }

    void Commit(Batch *batch, const Module &mod) {
        auto data = Metadata(batch, "commit", mod.oid);
        if (!data.starts_with("tree ") || data.find('\n') != mod.oid.size() + 5)
            throw CompileError { cat("bad tree header for ", mod.oid) };
        auto tree = data.substr(5, mod.oid.size());
        if (tree.find_first_not_of("0123456789abcdef") != string::npos)
            throw CompileError { cat("bad tree header for ", mod.oid) };
        Tree(batch, { mod.source, mod.target, tree }, 0);
    }

    void Walk(const string &marker, const vector<VendorRoot> &roots) {
        if (!writing) Directory(dir, false);
        auto header = dir / "FORMAT";
        if (writing) {
            auto out = Open(header, true);
            if (fwrite(marker.data(), 1, marker.size(), out.get()) != marker.size())
                throw CompileError { cat("cannot write ", header.string()) };
            Finish(out, header);
        } else {
            Entries(dir, { "FORMAT", "objects", "src" });
            if (!fs::is_regular_file(Status(header)) || fs::file_size(header) != marker.size() ||
                ReadFileSnapshot(header.string()) != marker)
                throw CompileError { cat("unsupported format or bit.lock mismatch at ", header.string()) };
        }
        Directory(dir / "src", writing);
        Directory(dir / "objects", writing);
        // Mirrors may contain identical commits. Package roots still
        // distinguish repository URLs as LockedGitRoot does. Sort by URL
        // so the application and test traversal orders cannot affect paths.
        map<string, map<string, string>> locations;
        for (auto &root : roots) locations[root.commit].try_emplace(root.url);
        for (auto &[commit, urls] : locations) {
            size_t index = 0;
            for (auto &[url, slot] : urls)
                slot = ++index == 1 ? commit : cat(commit, "-", index);
        }
        set<string> slots;
        for (auto &root : roots) {
            auto &slot = locations.at(root.commit).at(root.url);
            if (reader) reader->slots.emplace(root.name, slot);
            if (!slots.insert(slot).second) continue;
            pending.push_back({ root.checkout, dir / "src" / slot, root.commit });
            try {
                while (!pending.empty()) {
                    auto mod = std::move(pending.back());
                    pending.pop_back();
                    if (writing) {
                        RunProcessSession({ git, "--no-replace-objects", "-c", "core.longpaths=true",
                                            "-C", mod.source.string(), "cat-file", "--batch" },
                                          [&](FILE *in, FILE *out) {
                            Batch batch { in, out };
                            Commit(&batch, mod);
                        });
                    } else Commit(nullptr, mod);
                }
            } catch (const fs::filesystem_error &e) {
                throw CompileError { cat(root.name, " at ", root.commit, ": ", e.what()) };
            } catch (const CompileError &e) {
                throw CompileError { cat(root.name, " at ", root.commit, ": ", e.msg) };
            }
        }
        if (!writing) {
            Entries(dir / "src", slots);
            Entries(dir / "objects", objects);
        }
    }
};

string VendorMarker(const string &lock) {
    return cat("sunbit-vendor-v1\nlock-sha256 ", ContentDigest(lock), "\n");
}

struct Stage {
    fs::path path;
    explicit Stage(const fs::path &target) {
        fs::create_directories(target.parent_path());
        auto prefix = cat(".bit-vendor-", chrono::steady_clock::now().time_since_epoch().count(), "-");
        for (int i = 0; i < 100; ++i) {
            path = target.parent_path() / cat(prefix, i);
            if (path != target && fs::create_directory(path)) return;
        }
        throw CompileError { cat("cannot reserve staging directory for ", target.string()) };
    }
    ~Stage() {
        error_code ec;
        if (!path.empty()) fs::remove_all(path, ec);
    }
    void Publish(const fs::path &dest) {
        // Even an empty directory created by a different writer must survive.
#ifdef _WIN32
        if (!MoveFileExW(path.c_str(), dest.c_str(), MOVEFILE_WRITE_THROUGH))
            throw CompileError { cat("cannot publish ", dest.string(), " (Windows error ", GetLastError(), ")") };
#elif defined(__APPLE__)
        if (renamex_np(path.c_str(), dest.c_str(), RENAME_EXCL))
            throw CompileError { cat("cannot publish ", dest.string(), ": ", strerror(errno)) };
#elif defined(__linux__)
        if (syscall(SYS_renameat2, AT_FDCWD, path.c_str(), AT_FDCWD, dest.c_str(), RENAME_NOREPLACE))
            throw CompileError { cat("cannot publish ", dest.string(), ": ", strerror(errno)) };
#else
        throw CompileError { "exclusive directory publication unavailable on this platform" };
#endif
        path.clear();
    }
};
}  // namespace

string VendorDirectory(const string &manifest, const string &option) try {
    if (option.empty()) return {};
    if (option.find('\0') != string::npos || option.find_first_of("\r\n") != string::npos)
        throw CompileError { "invalid vendor directory" };
    auto dir = (fs::path(manifest).parent_path() / option).lexically_normal();
    if (!dir.has_filename() && dir != dir.root_path()) dir = dir.parent_path();
    if (!dir.is_absolute() || dir == dir.root_path())
        throw CompileError { cat("invalid vendor directory ", dir.string()) };
    return dir.generic_string();
} catch (const fs::filesystem_error &e) {
    throw CompileError { cat("invalid vendor directory: ", e.what()) };
}

void VendorSources::Verify(const string &lock, const vector<VendorRoot> &roots) {
    slots.clear();
    ids.clear();
    auto fail = [&](const string &message) {
        string packages;
        for (auto &root : roots) {
            if (!packages.empty()) packages += ", ";
            packages += root.name;
        }
        throw CompileError { cat("cannot use vendored sources at ", directory,
            packages.empty() ? "" : cat(" (", packages, ")"), ": ", message,
            ". Re-export from the original project with bit vendor --locked --output DIR") };
    };
    try {
        VendorTree { directory, false, {}, this }.Walk(VendorMarker(lock), roots);
    } catch (const CompileError &e) { fail(e.msg); }
      catch (const fs::filesystem_error &e) { fail(e.what()); }
}

string VendorSources::Load(const string &path) const try {
    auto it = ids.find(path);
    if (it == ids.end()) throw CompileError { cat("source not in verified export: ", path) };
    auto text = ReadObject(path, "blob", it->second, true);
    StripBom(text);
    return text;
} catch (const fs::filesystem_error &e) {
    throw CompileError { cat("cannot read vendored source ", path, ": ", e.what()) };
}

void ExportVendor(const string &destination, const string &lock, const vector<VendorRoot> &roots,
                  const string &git, const function<void()> &recheck) {
    fs::path dest(destination);
    auto marker = VendorMarker(lock);
    // A case alias of the edit journal would make a project appear to
    // have an unfinished edit after an otherwise successful export.
    auto reserved = [](const fs::path &part) {
        auto name = part.string();
#ifdef _WIN32
        while (!name.empty() && (name.back() == '.' || name.back() == ' ')) name.pop_back();
#endif
        auto key = NameKey(name);
        return key == NameKey(".bit.lock.guard") || key == NameKey(".bit.edit.pending");
    };
    if (reserved(dest.filename()))
        throw CompileError { cat("cannot export inside ", destination, ": choose another --output DIR") };
    // Never create files inside a previous export, even via a parent alias.
    auto parent = fs::weakly_canonical(dest.parent_path());
    for (auto p = parent; p != p.root_path(); p = p.parent_path()) {
        if (reserved(p.filename()) ||
            (fs::is_regular_file(p / "FORMAT") && fs::is_directory(p / "objects") && fs::is_directory(p / "src")))
            throw CompileError { cat("cannot export inside ", p.string(), ": choose another --output DIR") };
    }
    optional<Stage> stage;
    if (!fs::exists(Status(dest))) {
        stage.emplace(dest);
        VendorTree { stage->path, true, git }.Walk(marker, roots);
    }
    // Waiting for a writer can take arbitrarily long. Do the complete disk
    // walk after acquiring the guard, then recheck inputs right before rename.
    recheck();
    if (!stage || fs::exists(Status(dest))) {
        try {
            VendorTree { dest, false }.Walk(marker, roots);
        } catch (const CompileError &e) {
            throw CompileError { cat("will not overwrite ", destination, ": ", e.msg,
                                      ". Choose a new directory with --output DIR") };
        }
        recheck();
        return;
    }
    VendorTree { stage->path, false }.Walk(marker, roots);
    recheck();
    stage->Publish(dest);
}

}  // namespace goose
