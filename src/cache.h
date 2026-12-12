// Sunbit user settings stay under SUNBIT_HOME. Only derived data follows
// the cache selection. No project file participates in this decision.
#pragma once

namespace goose {

inline string CacheSettingPath() { return cat(GooseHome(), "/cache-dir"); }

// Reserved home files must never be turned into directories by --set or
// an override, even before the first saved selection exists.
inline void CheckCacheDestination(const string &dir) {
    std::error_code ec;
    auto home = filesystem::absolute(GooseHome(), ec);
    if (ec) return;
    home = filesystem::weakly_canonical(home, ec);
    if (ec) return;  // An override also works without access to the old home.
    auto dest = filesystem::weakly_canonical(dir, ec);
    if (ec) return;
    auto rel = dest.lexically_relative(home);
    if (rel.empty()) return;
    auto first = rel.begin()->string();
    #if defined(_WIN32) || defined(__APPLE__)
        for (auto &c : first) c = (char)tolower((unsigned char)c);
    #endif
    if (first == "cache-dir" || first == "cache-dir.lock" || first == "config")
        throw CompileError { cat("cache directory ", dir, " conflicts with settings under ", home.generic_string()) };
}

inline string AbsoluteCacheDir(const string &value, const string &source) {
    if (value.find_first_of("\r\n") != string::npos)
        throw CompileError { cat(source, ": cache directory contains a line break") };
    for (auto p = value.data(), end = p + value.size(); p < end;) {
        auto seq = Utf8CharAt(p, end);
        if (seq.empty()) throw CompileError { cat(source, ": invalid UTF-8 cache directory") };
        p += seq.size();
    }
    auto path = filesystem::path(value);
    if (!path.is_absolute())
        throw CompileError { cat(source, ": cache directory must be an absolute path: ", value) };
    // Do not fold ".." across a symlink or resolve a removable mount.
    while (path.has_relative_path() && !path.has_filename()) path = path.parent_path();
    return path.generic_string();
}

// A dangling link is an existing selection or cache entry, not an invitation
// to fall back to the home drive or to initialize a new directory.
inline filesystem::file_status CacheEntry(const string &path) {
    std::error_code ec;
    auto entry = filesystem::symlink_status(filesystem::path(path), ec);
    if (ec && ec != errc::no_such_file_or_directory)
        throw CompileError { cat("cannot inspect ", path, ": ", ec.message()) };
    return entry;
}

inline bool ValidCacheMarker(string_view line) {
    constexpr string_view prefix = "sunbit-cache-v1 ";
    return line.starts_with(prefix) && line.size() > prefix.size() + 1 && line.back() == '\n' &&
           line.find_first_not_of("0123456789", prefix.size()) == line.size() - 1;
}

inline void CheckCacheDirectory(const string &dir, bool allow_new) {
    std::error_code ec;
    auto path = filesystem::path(dir);
    if (filesystem::is_directory(path, ec)) return;
    if (allow_new && ec == errc::no_such_file_or_directory && !filesystem::exists(CacheEntry(dir)) &&
        filesystem::is_directory(path.parent_path(), ec)) return;
    if (!ec) ec = make_error_code(errc::not_a_directory);
    throw CompileError { cat("cannot use cache directory ", dir, ": ", ec.message(), " (error ", ec.value(), ")") };
}

inline CacheLocation ResolveCache() {
    auto home = GooseHome();
    if (!sunbit_driver) return {home, "GOOSE_HOME"};
    if (auto env = getenv("SUNBIT_CACHE_DIR"); env && *env) {
        auto dir = AbsoluteCacheDir(env, "SUNBIT_CACHE_DIR");
        CheckCacheDestination(dir);
        CheckCacheDirectory(dir, true);
        return {dir, "SUNBIT_CACHE_DIR"};
    }
    auto path = CacheSettingPath();
    auto setting = ReadFileSnapshot(path);
    if (!setting) {
        if (filesystem::is_symlink(CacheEntry(path)))
            throw CompileError { cat("cannot read linked cache setting ", path, ": use bit cache dir --reset") };
        auto env = getenv("SUNBIT_HOME");
        std::error_code ec;
        auto dir = filesystem::absolute(home, ec);
        if (ec) throw CompileError { cat("cannot locate cache directory ", home, ": ", ec.message()) };
        return {dir.generic_string(), env && *env ? "SUNBIT_HOME" : "default"};
    }
    // A mount point can still be a directory after its volume disappears.
    // Match the saved identity before any code can recreate pkg/ or build/.
    auto split = setting->find('\n');
    if (split == string::npos || !ValidCacheMarker(string_view(*setting).substr(0, split + 1)) || setting->back() != '\n')
        throw CompileError { cat("invalid cache setting ", path, ": use bit cache dir --reset") };
    auto dir = AbsoluteCacheDir(setting->substr(split + 1, setting->size() - split - 2), path);
    CheckCacheDirectory(dir, false);
    auto marker = ReadFileSnapshot(cat(dir, "/.sunbit-cache-id"));
    if (!marker || *marker != setting->substr(0, split + 1))
        throw CompileError { cat("cannot use cache directory ", dir,
                                 ": disk marker missing or changed, reconnect the disk or use bit cache dir --reset") };
    return {dir, "setting"};
}

// Resolve once per command or LSP analysis. A concurrent --set cannot split
// a single resolution between two package trees.
inline optional<CacheLocation> selected_cache;
inline const CacheLocation &SelectedCache() {
    if (!selected_cache) selected_cache = ResolveCache();
    return *selected_cache;
}

inline void CreateCacheDirectory(const string &dir) {
    std::error_code ec;
    filesystem::create_directories(filesystem::path(dir), ec);
    if (ec) throw CompileError { cat("cannot create ", dir, ": ", ec.message(), " (error ", ec.value(), ")") };
}

// Writers hold the corresponding lock. Use an exclusive sibling so a failed
// write (including ENOSPC on close) cannot damage the previous selection.
inline void WriteCacheRecord(const string &path, const string &text, bool probe = false) {
    auto tmp = cat(path, ".", (long long)chrono::steady_clock::now().time_since_epoch().count(), ".tmp");
    auto file = fopen(tmp.c_str(), "wbx");
    if (!file) throw CompileError { cat("cannot create temporary file for ", path, ": ", strerror(errno)) };
    int error = 0;
    if (fwrite(text.data(), 1, text.size(), file) != text.size()) error = errno ? errno : EIO;
    if (fclose(file) && !error) error = errno ? errno : EIO;
    std::error_code ec;
    if (error) ec = error_code(error, generic_category());
    else if (probe) filesystem::remove(filesystem::path(tmp), ec);
    else ec = RenamePath(tmp, path);
    if (ec) {
        std::error_code ignored;
        filesystem::remove(filesystem::path(tmp), ignored);
        throw CompileError { cat("cannot save ", path, ": ", ec.message(), " (error ", ec.value(), ")") };
    }
}

inline void SaveCacheDir(const string &dir) {
    CheckCacheDestination(dir);
    CreateCacheDirectory(dir);
    auto marker = cat(dir, "/.sunbit-cache-id");
    string identity;
    {
        FileLock lock(marker + ".lock", "waiting for the cache directory");
        for (const auto name : {"pkg", "build", "toolchain"}) {
            auto path = cat(dir, "/", name);
            if (!filesystem::exists(CacheEntry(path))) continue;
            CheckCacheDirectory(path, false);
            WriteCacheRecord(cat(path, "/.sunbit-probe"), "test\n", true);
        }
        auto old = ReadFileSnapshot(marker);
        if (old ? !ValidCacheMarker(*old) : filesystem::exists(CacheEntry(marker)))
            throw CompileError { cat("invalid cache marker ", marker) };
        identity = old ? *old : cat("sunbit-cache-v1 ", (long long)chrono::system_clock::now().time_since_epoch().count(), "\n");
        // Probe an initialized directory without replacing its shared marker.
        WriteCacheRecord(marker, identity, old.has_value());
    }
    CreateCacheDirectory(GooseHome());
    auto path = CacheSettingPath();
    FileLock lock(path + ".lock", "waiting for cache settings");
    WriteCacheRecord(path, cat(identity, dir, "\n"));
}

inline void ResetCacheDir() {
    auto path = CacheSettingPath();
    auto entry = CacheEntry(path);
    if (!filesystem::exists(entry)) return;
    if (!filesystem::is_regular_file(entry) && !filesystem::is_symlink(entry))
        throw CompileError { cat("cannot reset ", path, ": expected a file or link") };
    FileLock lock(path + ".lock", "waiting for cache settings");
    std::error_code ec;
    filesystem::remove(filesystem::path(path), ec);
    if (ec) throw CompileError { cat("cannot reset ", path, ": ", ec.message()) };
}

inline int RunCache(const vector<string> &args) {
    try {
        if (args.empty() || args[0] != "dir" ||
            !(args.size() == 1 || (args.size() == 2 && args[1] == "--reset") ||
              (args.size() == 3 && args[1] == "--set")))
            throw CompileError { "usage: bit cache dir [--set PATH | --reset]" };
        // Do not mutate a setting and only then fail on a bad override.
        if (auto env = getenv("SUNBIT_CACHE_DIR"); env && *env && args.size() > 1) ResolveCache();
        if (args.size() == 3) {
            auto dir = AbsoluteCacheDir(args[2], "--set");
            SaveCacheDir(dir);
            printf("saved: %s\n", dir.c_str());
        } else if (args.size() == 2) {
            ResetCacheDir();
            puts("cleared saved cache directory");
        }
        auto location = ResolveCache();
        printf("cache_dir: %s\nsource: %s\n", location.dir.c_str(), location.source.c_str());
        if (location.source == "SUNBIT_CACHE_DIR")
            puts("SUNBIT_CACHE_DIR overrides saved settings for this process");
        return 0;
    } catch (const CompileError &e) {
        fprintf(stderr, "bit cache: %s\n", e.msg.c_str());
        return 1;
    }
}

}  // namespace goose
