// Goose compiler — `goose build` (docs/design/packages.md §6): the C the
// compiler wrote, the runtime object and the native modules' response files,
// compiled and linked into an executable by the toolchain of toolchain.h.
// Intermediates live under GOOSE_HOME; the executable lands beside the root
// source unless -o says otherwise.
#pragma once

namespace goose {

#ifdef SUNBIT_BUNDLE_RUNTIME
string_view BundledRuntime(const vector<string> &command, const string &source, FILE *verbose);
#endif

enum class BuildProfile { Default, DevFast, Small };

struct BuildOptions {
    bool debug = false;       // --debug: GS_DEBUG=1, debug information, no C optimization
    bool verbose = false;     // -v: print every command and what it prints
    bool dryrun = false;      // --dry-run: print the commands and run nothing
    bool standalone = false;  // --standalone: no runtime object
    bool shared = false;      // --shared: build a self-contained shared library
    string exe;               // -o: the executable/library; "" puts it beside the root source
    BuildProfile profile = BuildProfile::Default;
};

inline string AbsolutePath(const string &path) {
    std::error_code ec;
    auto abs = filesystem::absolute(filesystem::path(path), ec);
    return ec ? path : abs.lexically_normal().string();
}

// A preview has a unique source path. Keep its per-program and local
// package outputs with the copy, so deleting it reclaims those outputs.
inline string LocalBuildRoot(const string &rootfile) {
    if (sunbit_driver) {
        auto path = filesystem::path(rootfile).lexically_relative(filesystem::path(CacheDir()) / "upgrade");
        auto it = path.begin();
        if (it != path.end()) {
            auto id = (it++)->string();
            if (!id.empty() && id.find_first_not_of("0123456789") == string::npos &&
                it != path.end() && *it == "tree")
                return cat(CacheDir(), "/upgrade/", id, "/build");
        }
    }
    return cat(CacheDir(), "/build");
}

// GOOSE_HOME/build/prog/<stem>-<hash of the root's absolute path>/: where a
// program's C, objects and logs go.
inline string ProgramBuildDir(const string &rootfile) {
    auto abs = AbsolutePath(rootfile);
    #ifdef _WIN32
        for (auto &c : abs) c = (char)tolower((unsigned char)c);   // One directory per file, however spelled.
    #endif
    return cat(LocalBuildRoot(rootfile), "/prog/", PathStem(rootfile), "-", Hex8(abs));
}

// Runs the toolchain's commands, printing them as -v and --dry-run ask, and
// a failed one with what it printed.
struct Builder {
    const Toolchain &tc;
    const BuildOptions &opts;
    FILE *msgs;

    // A native package can be shared with the JIT. Never let an executable
    // profile change its object files or a user-supplied C sidecar.
    enum class Input { Object, Runtime, Program };
    bool SmallObjects() const {
        #ifdef __APPLE__
            // ld already sees the individual functions in Mach-O objects.
            if (tc.style != "msvc") return false;
        #endif
        return opts.profile == BuildProfile::Small;
    }

    vector<string> CFlags(Input input) const {
        bool fast = input == Input::Program && opts.profile == BuildProfile::DevFast;
        bool small = input != Input::Object && SmallObjects();
        vector<string> f;
        if (tc.style == "msvc") {
            f = { "/nologo" };
            if (opts.debug) f.push_back("/Od"), f.push_back("/Zi");
            else if (small) f.insert(f.end(), { "/O1", "/Gy", "/Gw" });
            else f.push_back(fast ? "/Od" : "/O2");
        } else if (opts.debug) {
            f = { "-O0", "-g" };
        } else if (small) {
            f = { "-Os", "-ffunction-sections", "-fdata-sections" };
        } else {
            f = { fast ? "-O0" : "-O2" };
        }
        for (auto &c : tc.cflags) f.push_back(c);
        return f;
    }

    // The system libraries a program links beyond the C library, in the cc
    // style: none on Windows, where they live in the C runtime.
    vector<string> SystemLibs() const {
        #ifdef _WIN32
            return {};
        #else
            if (tc.style == "msvc") return {};
            vector<string> libs = { "-lm", "-pthread" };
            #ifdef __linux__
                // dlopen, for the runtime's dynamic externs: in libdl before
                // glibc 2.34, and in libc since, where the archive left
                // behind is empty.
                libs.push_back("-ldl");
            #endif
            return libs;
        #endif
    }

    // Runs `argv`, `what` being what it does ("compiling the runtime"), with
    // its output kept in `logfile`. False when it failed, after saying so.
    bool Run(const vector<string> &argv, const string &what, const string &logfile) const {
        if (opts.dryrun || opts.verbose) fprintf(msgs, "%s\n", CommandLineText(argv).c_str());
        if (opts.dryrun) return true;
        fflush(msgs);
        ProcessResult r;
        {
            ProgressStep step(what);
            r = RunProcess(argv, "", opts.verbose);
        }
        if (!logfile.empty()) WriteFileMakingDirs(logfile, r.output);
        if (r.started && r.code == 0) return true;
        auto msg = cat(what, " failed", r.started ? cat(" (exit ", r.code, ")") : string(), ":\n    ",
                       CommandLineText(argv), "\n");
        if (!opts.verbose) msg += r.output;
        if (!logfile.empty())
            Append(msg, msg.back() == '\n' ? "" : "\n", "(the output is in ", logfile, ")");
        ProgressPrint(msg);
        return false;
    }

    // A system library by name, as the style's linker takes it.
    string LibFlag(const string &lib) const {
        return tc.style == "msvc" ? cat(lib, ".lib") : cat("-l", lib);
    }

    // Compiles the C file `src` to the object `obj`, with `extra` flags
    // (a package's includes and defines) after the usual ones.
    bool CompileObject(const string &src, const string &obj, const string &what,
                       const string &logfile, const vector<string> &extra = {}, Input input = Input::Object) const {
        auto argv = tc.CompilerCommand();
        for (auto &f : CFlags(input)) argv.push_back(f);
        for (auto &f : extra) argv.push_back(f);
        if (tc.style == "msvc") {
            argv.push_back("/c");
            argv.push_back(src);
            argv.push_back(cat("/Fo:", obj));
            if (opts.debug) argv.push_back(cat("/Fd:", obj, ".pdb"));
        } else {
            argv.push_back("-c");
            argv.push_back(src);
            argv.push_back("-o");
            argv.push_back(obj);
        }
        return Run(argv, what, logfile);
    }

    // Links `objects` and the system libraries `libs` (LibFlag spellings)
    // into the shared library `out`, with `builddir` taking the
    // intermediates: a package's JIT library.
    bool LinkShared(const vector<string> &objects, const vector<string> &libs, const string &out,
                    const string &builddir, const string &logfile, const string &what) const {
        auto argv = tc.CompilerCommand();
        if (tc.style == "msvc") {
            argv.push_back("/nologo");
            argv.push_back("/LD");
            argv.push_back(cat("/Fe:", out));
            argv.push_back(cat("/Fo:", builddir, "/"));
            for (auto &o : objects) argv.push_back(o);
            for (auto &l : libs) argv.push_back(l);
        } else {
            argv.push_back("-shared");
            for (auto &o : objects) argv.push_back(o);
            argv.push_back("-o");
            argv.push_back(out);
            for (auto &l : libs) argv.push_back(l);
            for (auto &l : SystemLibs()) argv.push_back(l);
        }
        return Run(argv, what, logfile);
    }

    // Compiles `src` and links it with `objects` and the response files
    // `rsps` into `exe`, with `builddir` taking the intermediates: an
    // executable, or with --shared a shared library, whose C holds the
    // runtime (a shared build is standalone) and whose package objects are
    // position independent already (native.h).
    bool Link(const string &src, const vector<string> &objects, const vector<string> &rsps,
              const string &exe, const string &builddir, const string &logfile,
              const vector<string> &exports, vector<string> *linked_command = nullptr) const {
        auto argv = tc.CompilerCommand();
        for (auto &f : CFlags(Input::Program)) argv.push_back(f);
        if (tc.style == "msvc") {
            if (opts.shared) argv.push_back("/LD");
            else argv.push_back("/F67108864");
            argv.push_back(cat("/Fe:", exe));
            argv.push_back(cat("/Fo:", builddir, "/"));
            if (opts.debug) argv.push_back(cat("/Fd:", builddir, "/", PathStem(exe), ".pdb"));
            argv.push_back(src);
            for (auto &o : objects) argv.push_back(o);
            for (auto &r : rsps) argv.push_back(cat("@", r));
        } else {
            if (opts.shared) {
                // Not on Windows, where clang rejects the flag for its
                // target (the code is position independent regardless).
                #ifndef _WIN32
                    argv.push_back("-fPIC");
                #endif
                argv.push_back("-shared");
                // ld64 otherwise takes the library's install name from -o
                // as written, often a relative path, which a host linked
                // against it records and dyld then reads against the
                // current folder. @rpath lets the host say where to look.
                #ifdef __APPLE__
                    argv.push_back(cat("-Wl,-install_name,@rpath/", BaseName(exe)));
                #endif
            } else {
                #ifdef _WIN32
                    auto r = opts.dryrun ? ProcessResult {} : RunProcess({ tc.cc, "-dumpmachine" });
                    argv.push_back(r.output.find("msvc") != string::npos
                                       ? "-Wl,/STACK:67108864"
                                       : "-Wl,--stack,67108864");
                #elif defined(__APPLE__)
                    argv.push_back("-Wl,-stack_size,0x4000000");
                #endif
            }
            argv.push_back(src);
            for (auto &o : objects) argv.push_back(o);
            argv.push_back("-o");
            argv.push_back(exe);
            for (auto &r : rsps) argv.push_back(cat("@", r));
            for (auto &l : SystemLibs()) argv.push_back(l);
        }
        // An exported wrapper need not be called by the generated main.
        // Its checked C identifier is a link root even with section GC.
        if (opts.profile == BuildProfile::Small) {
            if (tc.style == "msvc") {
                argv.insert(argv.end(), { "/link", "/OPT:REF" });
                for (auto &symbol : exports) argv.push_back(cat("/INCLUDE:", symbol));
            } else {
                #ifdef __APPLE__
                    argv.push_back("-Wl,-dead_strip");
                    for (auto &symbol : exports) argv.push_back(cat("-Wl,-u,_", symbol));
                #else
                    argv.push_back("-Wl,--gc-sections");
                    for (auto &symbol : exports) argv.push_back(cat("-Wl,-u,", symbol));
                #endif
            }
        }
        if (!Run(argv, cat("building ", exe), logfile)) return false;
        if (linked_command && !opts.dryrun) *linked_command = std::move(argv);
        return true;
    }
};

// The runtime object for this toolchain and configuration, installed from
// a matching SDK or compiled on first use: GOOSE_HOME/build/runtime/<runtime
// hash>/<toolchain id>-<config>/goose_runtime.o. "" when it could not be
// built, after the builder said why.
inline string RuntimeObject(const Builder &b) {
    auto dir = cat(CacheDir(), "/build/runtime/", RuntimeVersion(), "/", b.tc.id, "-",
                   b.opts.debug ? "debug" : b.SmallObjects() ? "small" : "release");
    auto obj = cat(dir, "/goose_runtime.", b.tc.style == "msvc" ? "obj" : "o");
    if (PathExists(obj) && !b.opts.dryrun) return obj;
    auto src = cat(dir, "/goose_runtime.c");
    auto log = cat(dir, "/cc.log");
    if (b.opts.dryrun) {
        b.CompileObject(src, obj, "compiling the runtime", log, {}, Builder::Input::Runtime);
        return obj;
    }
    std::error_code ec;
    filesystem::create_directories(filesystem::path(dir), ec);
    if (ec) throw CompileError { cat("cannot create ", dir, ": ", ec.message()) };
    // Every first build shares these paths. Wait before writing the source
    // or invoking the compiler, then recheck what the previous builder left.
    FileLock lock(cat(dir, "/build.lock"), "waiting for another goose compiling the runtime");
    if (PathExists(obj)) return obj;
    if (!WriteFileMakingDirs(src, RuntimeObjectSource()))
        throw CompileError { cat("cannot write ", src, ": ", strerror(errno)) };
#ifdef SUNBIT_BUNDLE_RUNTIME
    // The normal cache and publication lock still own the result. Never
    // use this object for --debug, a different ABI or a size-optimized runtime.
    if (b.tc.style == "cc" && b.CFlags(Builder::Input::Runtime) == vector<string>{"-O2"}) {
        auto data = BundledRuntime(b.tc.CompilerCommand(), src, b.opts.verbose ? b.msgs : nullptr);
        if (!data.empty()) {
            ReplaceFileContents(obj, string(data));
            if (b.opts.verbose) fprintf(b.msgs, "using bundled runtime %s\n", obj.c_str());
            return obj;
        }
    }
#endif
    ProgressStep step(cat("compiling the runtime for ", b.tc.desc), true);
    // A failed or interrupted compiler may leave a partial object. Only a
    // successful compile publishes the name readers use, by atomic rename.
    auto tmp = cat(dir, "/goose_runtime.tmp.", b.tc.style == "msvc" ? "obj" : "o");
    filesystem::remove(filesystem::path(tmp), ec);
    if (ec) throw CompileError { cat("cannot remove ", tmp, ": ", ec.message()) };
    if (!b.CompileObject(src, tmp, "compiling the runtime", log, {}, Builder::Input::Runtime)) return "";
    ec = RenamePath(tmp, obj);
    if (ec) throw CompileError { cat("cannot publish ", obj, ": ", ec.message()) };
    return obj;
}

// What `goose build` does once the compiler has written the program's C to
// `cfile` in `builddir`: finds the runtime object for the toolchain `tc`,
// which built the native parts whose response files are `nativersps`
// (native.h and builtin.h, found by the caller) in link order, a package's
// before the packages it requires and the program's own C first of all, and
// links the executable, or with --shared the shared library (lib<stem>.so,
// lib<stem>.dylib or <stem>.dll), named by -o, the program's sidecar
// (`output`) or the root file. The exit code.
inline int BuildExecutable(const string &rootfile, const string &cfile, const string &builddir,
                           const Toolchain &tc, const BuildOptions &opts, FILE *msgs,
                           const vector<string> &nativersps, const string &output, const string &io_dir,
                           const vector<string> &exports,
                           vector<string> *linked_command = nullptr,
                           const function<void(const string &)> &record_input = {}) {
    Builder b { tc, opts, msgs };
    vector<string> objects;
    if (!opts.standalone) {
        auto obj = RuntimeObject(b);
        if (obj.empty()) return 1;
        objects.push_back(obj);
    }
    if (!io_dir.empty()) {
#ifdef _WIN32
        objects.push_back(cat(io_dir, "/sunbit-io.lib"));
#else
        objects.push_back(cat(io_dir, "/sunbit-io.a"));
#endif
    }
    auto exe = opts.exe;
    if (exe.empty()) {
        auto stem = output.empty() ? PathStem(rootfile) : output;
        if (opts.shared) {
            #ifdef _WIN32
                exe = cat(DirOf(rootfile), stem, ".dll");
            #elif defined(__APPLE__)
                exe = cat(DirOf(rootfile), "lib", stem, ".dylib");
            #else
                exe = cat(DirOf(rootfile), "lib", stem, ".so");
            #endif
        } else {
            exe = cat(DirOf(rootfile), stem);
            #ifdef _WIN32
                if (exe.size() < 4 || exe.compare(exe.size() - 4, 4, ".exe") != 0) exe += ".exe";
            #endif
        }
    }
    if (!opts.dryrun) {
        std::error_code ec;
        auto exedirpath = filesystem::path(exe).parent_path();
        if (!exedirpath.empty()) filesystem::create_directories(exedirpath, ec);
    }
    if (record_input) {
        for (auto &file : objects) record_input(file);
        for (auto &file : nativersps) record_input(file);
    }
    if (!b.Link(cfile, objects, nativersps, exe, builddir, cat(builddir, "/cc.log"), exports, linked_command)) return 1;
    if (!opts.dryrun) fprintf(msgs, "built %s\n", exe.c_str());
    return 0;
}

}  // namespace goose
