// Goose compiler — the tools a build calls (docs/design/packages.md §6.1): a
// C compiler with its C++ driver, cmake and git, found on this machine. A
// toolchain has a style, msvc or cc, which decides how flags and response
// files are spelled, and an id, which names what is built with it in the
// cache. User settings stay in the driver home independently of the cache.
#pragma once

#include <filesystem>
#include <thread>

namespace goose {

// Set once from the invocation name before processing any command.
inline bool sunbit_driver = false;
inline const char *DriverName() { return sunbit_driver ? "bit" : "goose"; }
inline const char *HomeVariable() { return sunbit_driver ? "SUNBIT_HOME" : "GOOSE_HOME"; }
inline const char *HomeDirectoryName() { return sunbit_driver ? ".sunbit" : ".goose"; }

// The environment variable, else the product directory in the user's home. With forward slashes throughout,
// which every tool on Windows takes, so that paths made from it are all of
// one kind.
inline string GooseHome() {
    string home;
    if (auto env = getenv(HomeVariable()); env && *env) home = env;
    else {
        #ifdef _WIN32
            auto profile = getenv("USERPROFILE");
        #else
            auto profile = getenv("HOME");
        #endif
        home = cat(profile && *profile ? profile : ".", "/", HomeDirectoryName());
    }
    for (auto &c : home) if (c == '\\') c = '/';
    while (home.size() > 1 && home.back() == '/') home.pop_back();
    return home;
}

// Workers run in the project directory. Keep ".." after symlinks intact,
// just as ResolveCache does when reading settings in the calling directory.
inline void PinDriverHome() {
    SetEnvVar(HomeVariable(), filesystem::absolute(GooseHome()).generic_string());
}

struct CacheLocation {
    string dir, source;
};

inline const CacheLocation &SelectedCache();  // cache.h
inline const string &CacheDir() { return SelectedCache().dir; }

struct Toolchain {
    string name;      // msvc, clang-cl, clang, gcc or cc.
    string style;     // msvc or cc: how flags and response files are spelled.
    string cc;        // The C driver's path.
    string cxx;       // The C++ driver's path, "" where there is none.
    string version;
    string desc;      // For people: "MSVC 19.44.35207 (toolset 14.44.35207)".
    vector<string> cflags;  // What every compile adds, to avoid a known miscompile of this version.
    string id;        // For the cache: driver version, path, style, flags and target environment.
    string how;       // Where it was found: on PATH, in Visual Studio, --cc, ...
    string macos_arch; // Target for a Darwin Clang driver, including one named cc or gcc.

    vector<string> CompilerCommand() const {
        if (!macos_arch.empty()) return { cc, "-arch", macos_arch };
        return { cc };
    }
};

struct ToolInfo {
    string path;      // "" when not found.
    string version;
};

struct Tools {
    bool havecc = false;
    Toolchain cc;
    string ccwhy;     // Without a C compiler: what was looked for and what to do.
    ToolInfo cmake, git;
    string home;
    CacheLocation cache;
};

// --- helpers -----------------------------------------------------------------

inline string FirstLine(const string &text) {
    size_t i = 0;
    while (i < text.size()) {
        auto end = text.find('\n', i);
        if (end == string::npos) end = text.size();
        auto line = text.substr(i, end - i);
        while (!line.empty() && (line.back() == '\r' || line.back() == ' ')) line.pop_back();
        if (!line.empty()) return line;
        i = end + 1;
    }
    return "";
}

// The version a tool's banner names: what follows "version " (in any case),
// else the line's last word.
inline string VersionIn(const string &line) {
    string lower = line;
    for (auto &c : lower) c = (char)tolower((unsigned char)c);
    auto at = lower.find("version ");
    if (at != string::npos) {
        auto start = at + 8;
        auto end = line.find_first_of(" \t,", start);
        return line.substr(start, end == string::npos ? string::npos : end - start);
    }
    auto sp = line.find_last_of(' ');
    return sp == string::npos ? line : line.substr(sp + 1);
}

inline string Hex8(const string &s) {
    uint64_t h = 14695981039346656037ull;
    for (auto c : s) h = (h ^ (uint8_t)c) * 1099511628211ull;
    char buf[9];
    snprintf(buf, sizeof buf, "%08x", (unsigned)(h >> 32));
    return buf;
}

inline string LowerNoExe(string name) {
    for (auto &c : name) c = (char)tolower((unsigned char)c);
    if (name.size() > 4 && name.compare(name.size() - 4, 4, ".exe") == 0)
        name.resize(name.size() - 4);
    return name;
}

inline bool PathExists(const string &path) {
    std::error_code ec;
    return filesystem::exists(filesystem::path(path), ec);
}

// Renames `from` to `to`. On Windows a scanner (Defender, the indexer) may
// briefly hold a file just written, and while it does, renaming that file or
// a directory holding it is denied: those errors are retried, with doubling
// waits of about two seconds in all.
inline std::error_code RenamePath(const string &from, const string &to) {
    std::error_code ec;
    for ([[maybe_unused]] int wait = 1;; wait *= 2) {
        filesystem::rename(filesystem::path(from), filesystem::path(to), ec);
        #ifdef _WIN32
            // ERROR_ACCESS_DENIED and ERROR_SHARING_VIOLATION.
            auto held = ec.category() == std::system_category() &&
                        (ec.value() == 5 || ec.value() == 32);
            if (held && wait <= 1024) {
                std::this_thread::sleep_for(std::chrono::milliseconds(wait));
                continue;
            }
        #endif
        return ec;
    }
}

// Use an exclusive sibling so a failed write (including ENOSPC on close)
// leaves the previous file intact. A probe only tests the write and removes
// its own temporary file. Serialize read-modify-write operations separately.
inline void ReplaceFileContents(const string &path, const string &text, bool probe = false) {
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

// A file whose directory may not exist yet. False when it cannot be written.
inline bool WriteFileMakingDirs(const string &path, const string &text) {
    std::error_code ec;
    filesystem::create_directories(filesystem::path(path).parent_path(), ec);
    auto f = fopen(path.c_str(), "wb");
    if (!f) return false;
    auto written = fwrite(text.data(), 1, text.size(), f);
    auto failure = written == text.size() ? 0 : (errno ? errno : EIO);
    if (fclose(f) && !failure) failure = errno ? errno : EIO;
    if (failure) errno = failure;
    return !failure;
}

// Writes `text` to `path` unless the file holds it already, so that its
// modification time, which a build tool goes by, moves only with its
// contents; and then whole, through `path`.tmp renamed over it, so that a
// reader in another process finds the old text or the new one, never a
// part. The caller keeps other writers of `path` out (a FileLock). False
// when it cannot be written.
inline bool WriteFileIfChanged(const string &path, const string &text) {
    string old;
    if (LoadFile(path, old) && old == text) return true;
    auto tmp = cat(path, ".tmp");
    return WriteFileMakingDirs(tmp, text) && !RenamePath(tmp, path);
}

// cl reads an unmarked response file using the system code page. Leave
// ASCII and gcc-style files alone, including on a non-Windows build host.
inline void MarkResponseEncoding(string &text, const string &style) {
    if (style == "msvc" && any_of(text.begin(), text.end(), [](unsigned char c) { return c >= 128; }))
        text.insert(0, "\xEF\xBB\xBF");
}

// cl's localized banner includes its major.minor.build number in ASCII.
// Other words may be in the Windows code page and cannot be cache path
// components or bytes in the driver's UTF-8 JSON.
inline string MsvcVersion(const string &banner) {
    auto digit = [](char c) { return c >= '0' && c <= '9'; };
    for (size_t i = 0; i < banner.size();) {
        if (!digit(banner[i])) { ++i; continue; }
        auto start = i;
        int parts = 0;
        do {
            ++parts;
            while (i < banner.size() && digit(banner[i])) ++i;
            if (i + 1 >= banner.size() || banner[i] != '.' || !digit(banner[i + 1])) break;
            ++i;
        } while (true);
        if (parts >= 3) return banner.substr(start, i - start);
    }
    return "unknown";
}

// The program `name`'s version line, from the arguments that make it print
// one (`--version` for the gcc-style drivers and cmake and git; cl prints
// its banner when given nothing).
inline string ToolVersion(const string &path, const vector<string> &args) {
    vector<string> argv = { path };
    for (auto &a : args) argv.push_back(a);
    auto r = RunProcess(argv);
    return r.started ? VersionIn(FirstLine(r.output)) : "";
}

inline ToolInfo FindTool(const string &name, const vector<string> &extradirs = {}) {
    ToolInfo t;
    t.path = FindOnPath(name);
    for (auto &dir : extradirs) {
        if (!t.path.empty()) break;
        auto cand = cat(dir, "/", name);
        #ifdef _WIN32
            cand += ".exe";
        #endif
        if (PathExists(cand)) t.path = cand;
    }
    if (!t.path.empty()) t.version = ToolVersion(t.path, { "--version" });
    return t;
}

// PATH as this process was started with it, before ImportVcvars put Visual
// Studio's directories in front: where FindToolchain looks for a compiler
// "on PATH", so that it finds the same one whether or not something in this
// process imported vcvars first (building a CMake package does).
inline const char *InheritedPath() {
    static const string path = [] {
        auto p = getenv("PATH");
        return string(p ? p : "");
    }();
    return path.c_str();
}

// --- Visual Studio -------------------------------------------------------------

#ifdef _WIN32

// The newest Visual Studio's installation directory, by vswhere; "" for none.
inline string VsInstallDir() {
    static string found;
    static bool probed = false;
    if (probed) return found;
    probed = true;
    auto pf = getenv("ProgramFiles(x86)");
    auto vswhere = cat(pf ? pf : "C:\\Program Files (x86)",
                       "\\Microsoft Visual Studio\\Installer\\vswhere.exe");
    if (!PathExists(vswhere)) return found;
    auto r = RunProcess({ vswhere, "-latest", "-prerelease", "-products", "*",
                          "-utf8", "-property", "installationPath" });
    if (r.started && r.code == 0) found = FirstLine(r.output);
    return found;
}

// Only import the compiler and SDK settings. A full "set" snapshot would
// replay the first caller's home directories, options and other unrelated data.
inline const char *const VcvarsKeys[] = {
    "INCLUDE", "LIB", "LIBPATH", "VCINSTALLDIR", "VCToolsInstallDir", "VCToolsVersion",
    "VSINSTALLDIR", "VisualStudioVersion", "WindowsSdkDir", "WindowsSDKVersion",
    "WindowsSdkBinPath", "UniversalCRTSdkDir", "UCRTVersion", "PATH"
};

inline map<string, string> VcvarsSettings(const string &text) {
    map<string, string> vars;
    istringstream lines(text);
    string line;
    while (getline(lines, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        auto eq = line.find('=');
        if (eq == string::npos || eq + 1 == line.size()) continue;
        auto name = line.substr(0, eq);
        for (auto key : VcvarsKeys) {
            if (_stricmp(name.c_str(), key) == 0) {
                vars[key] = line.substr(eq + 1);
                break;
            }
        }
    }
    if (!vars.count("PATH") || !vars.count("INCLUDE") || !vars.count("LIB")) return {};
    return vars;
}

inline map<string, string> ProbeVcvars(const string &dir) {
    // The working directory is passed separately, so cmd never parses a
    // user path. Only its built-in set writes to the UTF-16LE output pipe.
    vector<string> args = { "cmd.exe", "/d", "/u", "/c", "vcvars64.bat", ">nul", "2>&1", "&&", "(" };
    for (auto key : VcvarsKeys) {
        if (args.back() != "(") args.push_back("&");
        args.insert(args.end(), { "set", key });
    }
    args.insert(args.end(), { ")", "2>nul" });
    return VcvarsSettings(RunCmdProbe(args, dir));
}

inline map<string, string> CachedVcvars(const string &path, const string &header) {
    auto saved = ReadFileSnapshot(path);
    if (!saved || !saved->starts_with(header) || saved->back() != '\n') return {};
    // Never pass malformed UTF-8 or embedded NULs to the Windows CRT.
    for (auto p = saved->data(), end = p + saved->size(); p < end;) {
        auto seq = Utf8CharAt(p, end);
        if (seq.empty()) return {};
        p += seq.size();
    }
    return VcvarsSettings(saved->substr(header.size()));
}

// A second import (e.g. building a CMake package) must not prepend the
// toolset to PATH again. Between processes, invalidate the snapshot if the
// caller's search paths that vcvars extends have changed.
inline bool ImportVcvars(bool refresh) {
    static bool imported = false;
    if (imported && !refresh) return true;
    auto vs = VsInstallDir();
    if (vs.empty()) return false;
    auto dir = cat(vs, "\\VC\\Auxiliary\\Build");
    auto vcvars = cat(dir, "\\vcvars64.bat");
    if (!PathExists(vcvars)) return false;
    std::error_code ec;
    auto mtime = filesystem::last_write_time(filesystem::path(vcvars), ec).time_since_epoch().count();
    if (ec) throw CompileError { cat("cannot inspect ", vcvars, ": ", ec.message()) };
    string paths = InheritedPath();
    for (auto key : { "INCLUDE", "LIB", "LIBPATH" }) {
        paths += '\0';
        if (auto value = getenv(key)) paths += value;
    }
    auto header = cat("# vcvars-v2 ", vcvars, " ", (long long)mtime, " ", Hex8(paths), "\n");
    auto cachedir = cat(CacheDir(), "/toolchain");
    auto cachefile = cat(cachedir, "/vcvars64-", Hex8(vcvars), ".env");
    map<string, string> vars;
    if (!refresh) vars = CachedVcvars(cachefile, header);
    if (vars.empty()) {
        filesystem::create_directories(filesystem::path(cachedir), ec);
        if (ec) throw CompileError { cat("cannot create ", cachedir, ": ", ec.message(), " (error ", ec.value(), ")") };
        FileLock lock(cachefile + ".lock", "waiting for Visual Studio detection");
        if (!refresh) vars = CachedVcvars(cachefile, header);
        if (vars.empty()) {
            vars = ProbeVcvars(dir);
            if (vars.empty()) return false;
            string text = header;
            for (auto &[key, value] : vars) Append(text, key, "=", value, "\n");
            auto tmp = cachefile + ".tmp";
            if (!WriteFileMakingDirs(tmp, text))
                throw CompileError { cat("cannot write ", tmp, ": ", strerror(errno)) };
            if (auto error = RenamePath(tmp, cachefile)) {
                filesystem::remove(filesystem::path(tmp), ec);
                throw CompileError { cat("cannot publish ", cachefile, ": ", error.message(),
                                         " (error ", error.value(), ")") };
            }
        }
    }
    for (auto &[key, value] : vars) SetEnvVar(key, value);
    imported = true;
    return true;
}

inline string VsLlvmTool(const string &name) {
    auto vs = VsInstallDir();
    if (vs.empty()) return "";
    auto path = cat(vs, "\\VC\\Tools\\Llvm\\x64\\bin\\", name, ".exe");
    return PathExists(path) ? path : "";
}

inline vector<string> VsCmakeDirs() {
    auto vs = VsInstallDir();
    if (vs.empty()) return {};
    return { cat(vs, "\\Common7\\IDE\\CommonExtensions\\Microsoft\\CMake\\CMake\\bin") };
}

#endif

// cmake and ninja, on PATH or where Visual Studio installs its own.
inline string CMakePath() {
    #ifdef _WIN32
        return FindTool("cmake", VsCmakeDirs()).path;
    #else
        return FindOnPath("cmake");
    #endif
}

inline string NinjaPath() {
    auto p = FindOnPath("ninja");
    #ifdef _WIN32
        if (p.empty()) {
            auto vs = VsInstallDir();
            if (!vs.empty()) {
                auto cand = cat(vs, "\\Common7\\IDE\\CommonExtensions\\Microsoft\\CMake\\Ninja\\ninja.exe");
                if (PathExists(cand)) p = cand;
            }
        }
    #endif
    return p;
}

// --- the C toolchain -----------------------------------------------------------

// Fills in what the driver at `cc` says about itself: its version, the
// description, the id.
inline Toolchain DescribeToolchain(const string &name, const string &style, const string &cc,
                                   const string &cxx, const string &how) {
    Toolchain t;
    t.name = name;
    t.style = style;
    t.cc = cc;
    t.cxx = cxx;
    t.how = how;
    if (name == "msvc") {
        auto banner = RunProcess({ cc });
        t.version = banner.started ? MsvcVersion(banner.output) : "unknown";
        auto toolset = getenv("VCToolsVersion");
        t.desc = cat("MSVC ", t.version, toolset ? cat(" (toolset ", toolset, ")") : string());
        // 19.51 (toolset 14.51) compiles a copy out of memory that a loop just
        // filled with one value, 4 KB or more of it, as a memset of that
        // value's low byte, at /O1 as at /O2: an i64 fill of 1 copies as
        // 0x0101010101010101. This internal switch turns off the SSA
        // intrinsic rewrites, new in 19.51, that do it; 19.44 and 19.52 copy
        // correctly. scripts/toolchain.py passes the same to the suite's cl.
        if (t.version.rfind("19.51.", 0) == 0) t.cflags.push_back("/d2ssa-patterns-intrinsic-");
    } else {
        t.version = ToolVersion(cc, { "--version" });
        t.desc = cat(name, " ", t.version);
    }
    auto key = cat(cc, "|", style);
    for (auto &f : t.cflags) Append(key, "|", f);
#ifndef _WIN32
    // A warm object skips the SDK compatibility probe. Separate builds
    // with different implicit header paths, deployment targets or drivers
    // before that lookup, for both the runtime and native dependencies.
    for (auto var : { "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH",
                      "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "DEVELOPER_DIR",
                      "CCC_OVERRIDE_OPTIONS", "COMPILER_PATH", "GCC_EXEC_PREFIX",
                      "GCC_COMPARE_DEBUG", "GCC_COMPARE_DEBUG_SECOND", "GCC_SPECS" }) {
        if (auto value = getenv(var); value && *value) {
            string_view paths(value);
            Append(key, "|", var, "=", paths.size(), ":", paths);
            // Relative and empty search-list entries resolve against the
            // working directory. Absolute entries can share across projects.
            while (paths.starts_with('/')) {
                auto next = paths.find(':');
                if (next == string_view::npos) break;
                paths.remove_prefix(next + 1);
            }
            if (!paths.starts_with('/')) Append(key, "|cwd=", filesystem::current_path().generic_string());
        }
    }
#endif
    t.id = cat(name, "-", t.version, "-", Hex8(key));
    return t;
}

// What the gcc-style driver at `path` is, by its banner: clang, gcc, or
// just cc.
inline string DriverKind(const string &path) {
    auto r = RunProcess({ path, "--version" });
    if (!r.started) return "cc";
    string lower = r.output;
    for (auto &c : lower) c = (char)tolower((unsigned char)c);
    if (lower.find("clang") != string::npos) return "clang";
    if (lower.find("gcc") != string::npos || lower.find("free software foundation") != string::npos)
        return "gcc";
    return "cc";
}

// The C++ driver beside a gcc-style C driver: the same name with ++ (clang++,
// g++), next to it or on PATH; c++ on PATH for a plain cc.
inline string CxxBeside(const string &kind, const string &cc) {
    auto plus = kind == "clang" ? "clang++" : kind == "gcc" ? "g++" : "c++";
    auto dir = cc.substr(0, cc.find_last_of("/\\") + 1);
    for (auto ext : { "", ".exe" }) {
        auto cand = cat(dir, plus, ext);
        if (!dir.empty() && PathExists(cand)) return cand;
    }
    return FindOnPath(plus, InheritedPath());
}

inline Toolchain GccStyle(const string &cc, const string &how, const string &kind = "") {
    auto k = kind.empty() ? DriverKind(cc) : kind;
    auto t = DescribeToolchain(k, "cc", cc, CxxBeside(k, cc), how);
    #ifdef __APPLE__
        // An x86_64 compiler running under Rosetta can launch an arm64 Clang.
        // Its programs, runtime objects and JIT packages need the compiler's ABI.
        if (k == "clang" || (kind == "gcc" && DriverKind(cc) == "clang")) {
            #if defined(__x86_64__)
                t.macos_arch = "x86_64";
            #elif defined(__aarch64__)
                t.macos_arch = "arm64";
            #endif
            t.id += "-" + t.macos_arch;
        }
    #endif
    return t;
}

inline Toolchain MsvcStyle(const string &name, const string &cc, const string &how) {
    return DescribeToolchain(name, "msvc", cc, cc, how);
}

// The C toolchain to build with: the one `request` asks for (a name: msvc,
// clang-cl, clang, gcc, cc; or a path), else GOOSE_CC, else `cc` in
// GOOSE_HOME/config, else the first found on this machine (the order in
// docs/design/packages.md §6.1). False, with `why` saying what was looked
// for, when there is none.
inline bool FindToolchain(string request, Toolchain &out, string &why,
                          [[maybe_unused]] bool refresh = false) {
    // Visual Studio's environment takes a second or two to set up the first time.
    ProgressStep step("finding the C compiler");
    string how = "--cc";
    if (request.empty()) {
        if (auto env = getenv("GOOSE_CC"); env && *env) {
            request = env;
            how = "GOOSE_CC";
        }
    }
    if (request.empty()) {
        bool found;
        auto cfg = LoadBuildFile(cat(GooseHome(), "/config"), found);
        if (found) {
            cfg.CheckKeys({ "cc" });
            request = cfg.Str("cc");
            how = cat(HomeVariable(), "/config");
        }
    }
    auto lowered = request;
    for (auto &c : lowered) c = (char)tolower((unsigned char)c);
    auto bypath = request.find_first_of("/\\") != string::npos ||
                  (lowered.size() > 4 && lowered.compare(lowered.size() - 4, 4, ".exe") == 0);
    if (!request.empty() && bypath) {
        if (!PathExists(request)) {
            why = cat("the C compiler ", request, " (", how, ") is not there");
            return false;
        }
        auto base = LowerNoExe(BaseName(request));
        if (base == "cl" || base == "clang-cl") {
            #ifdef _WIN32
                if (base == "cl" && FindOnPath("cl").empty()) ImportVcvars(refresh);
            #endif
            out = MsvcStyle(base == "cl" ? "msvc" : base, request, how);
        } else {
            out = GccStyle(request, how);
        }
        return true;
    }
    auto name = request;
    if (name == "cl") name = "msvc";
    auto wanted = [&](const char *n) { return name.empty() || name == n; };
    #ifdef _WIN32
        if (wanted("msvc")) {
            if (auto cl = FindOnPath("cl", InheritedPath()); !cl.empty()) {
                out = MsvcStyle("msvc", cl, "on PATH");
                return true;
            }
        }
        if (wanted("clang-cl")) {
            if (auto p = VsLlvmTool("clang-cl"); !p.empty()) {
                out = MsvcStyle("clang-cl", p, "in Visual Studio");
                return true;
            }
            if (auto p = FindOnPath("clang-cl", InheritedPath()); !p.empty()) {
                out = MsvcStyle("clang-cl", p, "on PATH");
                return true;
            }
        }
        if (wanted("clang")) {
            if (auto p = FindOnPath("clang", InheritedPath()); !p.empty()) {
                out = GccStyle(p, "on PATH", "clang");
                return true;
            }
            if (auto p = VsLlvmTool("clang"); !p.empty()) {
                out = GccStyle(p, "in Visual Studio", "clang");
                return true;
            }
            // Where the LLVM installer puts it, which it leaves off PATH unless asked to.
            if (auto pf = getenv("ProgramFiles")) {
                auto p = cat(pf, "\\LLVM\\bin\\clang.exe");
                if (PathExists(p)) {
                    out = GccStyle(p, "in Program Files\\LLVM", "clang");
                    return true;
                }
            }
        }
        if (wanted("msvc")) {
            // cl through vcvars64.bat, which also brings link, the headers
            // and the libraries: the one path that takes a second to find.
            if (ImportVcvars(refresh)) {
                if (auto cl = FindOnPath("cl"); !cl.empty()) {
                    out = MsvcStyle("msvc", cl, "in Visual Studio (vcvars64)");
                    return true;
                }
            }
        }
        if (wanted("gcc")) {
            if (auto p = FindOnPath("gcc", InheritedPath()); !p.empty()) {
                out = GccStyle(p, "on PATH", "gcc");
                return true;
            }
        }
        if (wanted("cc")) {
            if (auto p = FindOnPath("cc", InheritedPath()); !p.empty()) {
                out = GccStyle(p, "on PATH");
                return true;
            }
        }
        if (!name.empty() && name != "msvc" && name != "clang-cl" && name != "clang" &&
            name != "gcc" && name != "cc") {
            why = cat("unknown C compiler name ", request, " (", how,
                      "): the names are msvc, clang-cl, clang, gcc and cc, or give a path");
            return false;
        }
        why = name.empty()
            ? "cannot find a C compiler (looked for cl, clang-cl and clang on PATH and in "
              "Visual Studio, for clang in Program Files\\LLVM, and for gcc and cc on PATH); "
              "install Visual Studio with C++ or LLVM, or set GOOSE_CC"
            : cat("cannot find the C compiler ", request, " (", how, ") on PATH or in Visual Studio");
        return false;
    #else
        for (auto n : { "cc", "gcc", "clang" }) {
            if (!wanted(n)) continue;
            if (auto p = FindOnPath(n); !p.empty()) {
                // A `cc` is whatever it turns out to be; gcc and clang by
                // name are what they say.
                out = GccStyle(p, "on PATH", string(n) == "cc" ? "" : n);
                return true;
            }
        }
        if (!name.empty() && name != "clang" && name != "gcc" && name != "cc") {
            why = cat("unknown C compiler name ", request, " (", how,
                      "): the names are clang, gcc and cc, or give a path");
            return false;
        }
        why = name.empty()
            ? "cannot find a C compiler (looked for cc, gcc and clang on PATH); install one, "
              "or set GOOSE_CC"
            : cat("cannot find the C compiler ", request, " (", how, ") on PATH");
        return false;
    #endif
}

// Everything `goose toolchain` reports: the C toolchain, cmake and git.
inline Tools FindTools(const string &ccrequest, bool refresh = false) {
    Tools t;
    t.home = GooseHome();
    t.cache = SelectedCache();
    t.havecc = FindToolchain(ccrequest, t.cc, t.ccwhy, refresh);
    #ifdef _WIN32
        t.cmake = FindTool("cmake", VsCmakeDirs());
    #else
        t.cmake = FindTool("cmake");
    #endif
    t.git = FindTool("git");
    return t;
}

// What `goose toolchain` prints: for people, or as JSON for scripts.
// `builtin` names the modules whose packages are compiled into this
// compiler (builtin.h), for the runners to know what runs without a build.
inline string ToolsReport(const Tools &t, bool json, const vector<string> &builtin) {
    string s;
    if (json) {
        auto q = [](const string &v) {
            string out;
            JsonQuote(out, v);
            return out;
        };
        auto tool = [&](const ToolInfo &ti) {
            return ti.path.empty() ? string("null")
                 : cat("{\"path\": ", q(ti.path), ", \"version\": ", q(ti.version), "}");
        };
        s += "{\n";
        if (t.havecc) {
            auto &c = t.cc;
            Append(s, "  \"cc\": {\"name\": ", q(c.name), ", \"style\": ", q(c.style),
                   ", \"path\": ", q(c.cc), ", \"cxx\": ", q(c.cxx),
                   ", \"version\": ", q(c.version), ", \"desc\": ", q(c.desc),
                   ", \"id\": ", q(c.id), ", \"how\": ", q(c.how), "},\n");
        } else {
            Append(s, "  \"cc\": null,\n  \"cc_error\": ", q(t.ccwhy), ",\n");
        }
        Append(s, "  \"cmake\": ", tool(t.cmake), ",\n  \"git\": ", tool(t.git), ",\n");
        s += "  \"builtin\": [";
        for (size_t i = 0; i < builtin.size(); i++) Append(s, i ? ", " : "", q(builtin[i]));
        Append(s, "],\n  \"home\": ", q(t.home));
        if (sunbit_driver)
            Append(s, ",\n  \"cache_dir\": ", q(t.cache.dir), ",\n  \"cache_source\": ", q(t.cache.source));
        s += "\n}\n";
        return s;
    }
    if (t.havecc) {
        Append(s, "C compiler:   ", t.cc.desc, ", found ", t.cc.how, "\n              ", t.cc.cc, "\n");
        Append(s, "C++ compiler: ", t.cc.cxx.empty() ? "none" : t.cc.cxx, "\n");
        Append(s, "style:        ", t.cc.style, "\nid:           ", t.cc.id, "\n");
    } else {
        Append(s, "C compiler:   ", t.ccwhy, "\n");
    }
    auto tool = [&](const char *name, const ToolInfo &ti) {
        Append(s, name, ti.path.empty() ? string("not found on PATH")
                                              : cat(ti.path, " (", ti.version, ")"), "\n");
    };
    tool("cmake:       ", t.cmake);
    tool("git:         ", t.git);
    string mods;
    for (auto &m : builtin) Append(mods, mods.empty() ? "" : ", ", m);
    Append(s, "built in:     ", mods.empty() ? "no packages" : mods, "\n");
    Append(s, HomeVariable(), ":   ", t.home, "\n");
    if (sunbit_driver) Append(s, "cache_dir:    ", t.cache.dir, " (", t.cache.source, ")\n");
    return s;
}

}  // namespace goose
