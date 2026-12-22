// Goose compiler — driver. Includes establish the project-wide header order.

#include "includes.h"
#include "build_paths.h"   // GOOSE_STDLIB_PATH
#include "utils.h"
#include "small_vector.h"
#include "flat_map.h"
#include "lexer.h"
#include "ast.h"
#include "dump.h"
#include "clone.h"
#include "parser.h"
#include "resolve.h"
#include "builtins.h"
#include "gfx.h"
#include "typecheck.h"
#include "typecheck_types.h"
#include "typecheck_exprs.h"
#include "typecheck_expansion.h"
#include "typecheck_flow.h"
#include "typecheck_linear.h"
#include "typecheck_calls.h"
#include "typecheck_builtins.h"
#include "typecheck_nodes.h"
#include "coroutine.h"
#include "ownership.h"
#include "optimize.h"
#include "optimize_basecase.h"
#include "optimize_tre.h"
#include "optimize_loops.h"
#include "optimize_reassoc.h"
#include "bce.h"
#include "codegen.h"
#include "codegen_types.h"
#include "codegen_frames.h"
#include "codegen_values.h"
#include "codegen_construct.h"
#include "codegen_stmts.h"
#include "codegen_calls.h"
#include "codegen_builtins.h"
#include "codegen_render.h"
#include "codegen_emit.h"
#include "codegen_stacks.h"
#include "codegen_merge.h"
#include "codegen_nodes.h"
#include "runtime_inline.h"
#include "process.h"
#include "jit.h"
#include "progress.h"
#include "buildfile.h"
#include "json.h"
#include "codegen_debugmap.h"
#include "toolchain.h"
#include "cache.h"
#include "registry_mirrors.h"
#include "builtin.h"
#include "build.h"
#include "packages.h"
#include "project.h"
#include "project_mirror.h"
#include "project_git.h"
#include "project_registry.h"
#include "project_discovery.h"
#include "project_proposal.h"
#include "project_lock.h"
#include "project_deps.h"
#include "project_test.h"
#include "project_upgrade.h"
#include "native.h"
#include "format.h"
#include "lsp_rpc.h"
#include "lsp_analysis.h"
#include "lsp_workspace.h"
#include "lsp_features.h"
#include "lsp.h"
#include "project_edit.h"
#include "project_vendor.h"
#include "project_doc.h"
#include "project_watch.h"
#include "project_debug.h"
#include "debug_artifact_probe.h"

extern "C" char **gs_cli_args(int *argc, char **argv);

namespace goose {

// In version.cpp: the compiler's version, as the build found it.
const char *CompilerVersion();
const char *SunbitVersion();
const char *GooseBaseline();

// Display name only. Keep project formats, cache paths and environment names stable.
static constexpr char BitLanguage[] = "bit lang";

string ExePath(const char *argv0);

static bool FileExists(const string &path) {
    auto f = fopen(path.c_str(), "rb");
    if (f) fclose(f);
    return f != nullptr;
}

// A path split on native separators, with "." and cancelled "x/.." dropped. A
// path with a leading separator keeps a leading empty component ("/a" ->
// {"", "a"}), so two rooted paths share it and a rooted and a relative one
// never do; "" and "./" are the relative {}.
static vector<string> PathParts(const string &path) {
    vector<string> parts;
    string cur;
    for (size_t i = 0; i <= path.size(); i++) {
        auto c = i < path.size() ? path[i] : '/';
        if (HostSeparators.find(c) == string_view::npos) { cur += c; continue; }
        if (i == 0 && i < path.size()) parts.push_back(cur);
        else if (cur == "." || cur.empty()) {}
        else if (cur == ".." && !parts.empty() && parts.back() != "..") parts.pop_back();
        else parts.push_back(cur);
        cur.clear();
    }
    return parts;
}

// `path` as reached from `dir`. Returns it unchanged where no relative path
// exists or one cannot be computed by name alone: an absolute path against a
// relative directory or the other way round, two absolute paths under
// different Windows drives, or a leftover ".." that only the filesystem could
// resolve.
string RelativeTo(const string &path, const string &dir) {
    auto p = PathParts(path), d = PathParts(dir);
    if (p.empty()) return path;
    auto updir = [](const vector<string> &parts) {
        for (auto &part : parts) if (part == "..") return true;
        return false;
    };
    if (updir(p) || updir(d)) return path;
    // A leading "" (rooted) or "C:" (drive) both sit in the first component.
    auto rooted = [](const vector<string> &parts) {
        return !parts.empty() && (parts[0].empty() || parts[0].back() == ':');
    };
    if (rooted(p) != rooted(d)) return path;
    if (rooted(p) && p[0] != d[0]) return path;
    // The last component of `path` is the file itself, never a shared directory.
    size_t i = 0;
    while (i + 1 < p.size() && i < d.size() && p[i] == d[i]) i++;
    string rel;
    for (size_t up = i; up < d.size(); up++) rel += "../";
    for (; i < p.size(); i++) {
        rel += p[i];
        if (i + 1 < p.size()) rel += '/';
    }
    return rel;
}

// Project headers supplied on the command line resolve from the working
// directory. Keep the header's final component (it may be a symlink whose
// own includes resolve beside it) while making its directory relative to
// the generated file. An in-memory translation has no such directory.
static string IncludePath(const string &name, const string &outfile, bool embedded) {
    if (!FileExists(name)) return name;
    // Preserve an explicitly rooted spelling for -o file.c in the working directory.
    if (!embedded && IsAbsoluteSource(name) && !filesystem::path(outfile).lexically_normal().has_parent_path())
        return name;
    std::error_code ec;
    auto header = filesystem::absolute(filesystem::path(name), ec);
    if (ec) return name;
    if (embedded) return header.string();
    auto output = filesystem::absolute(filesystem::path(outfile), ec);
    if (!ec) {
        auto dir = filesystem::relative(header.parent_path(), output.parent_path(), ec);
        if (!ec && !dir.empty()) return dir == "." ? header.filename().string()
                                                  : (dir / header.filename()).string();
    }
    return header.string();
}

static vector<string> StdlibCandidates(const string &exedir) {
    vector<string> cands;
    cands.push_back(cat(exedir, "stdlib/"));
    cands.push_back(cat(exedir, "../stdlib/"));
    cands.push_back(cat(exedir, "../../stdlib/"));
    cands.push_back(cat(exedir, "../../../stdlib/"));
    #ifdef GOOSE_STDLIB_PATH
        if (*GOOSE_STDLIB_PATH) cands.push_back(cat(GOOSE_STDLIB_PATH, "/"));
    #endif
    cands.push_back("stdlib/");
    return cands;
}

// fopen can succeed on a directory on POSIX. Probe the type without
// opening a directory or waiting on a non-file such as a named pipe.
static bool HasStdlib(const string &dir) {
    std::error_code ec;
    return filesystem::is_regular_file(cat(dir, "std.goose"), ec);
}

// Choose a single library (§11.1). A missing module in an older release
// must not be silently supplied by the compiler's build tree or cwd.
vector<string> StdlibDirs(const string &stdlibdir, const string &exe) {
    auto normalized = [](const string &dir) {
        return filesystem::path(dir).lexically_normal().generic_string();
    };
    if (!stdlibdir.empty()) return {normalized(cat(stdlibdir, "/"))};
    if (auto env = getenv("GOOSE_STDLIB"); env && *env) return {normalized(cat(env, "/"))};
    for (auto &dir : StdlibCandidates(DirOf(exe))) {
        auto path = normalized(dir);
        if (HasStdlib(path)) return {path};
    }
    return {};
}

// A package the root file declared with `import name from "source";`
// (docs/design/packages.md §4.3).
struct DeclaredPackage {
    PackageSource source;
    int pkg = 0;             // Its index in Ast::packages.
    int line = 0;            // Where the root declared it.
    string declaration_file; // An external declaration, before the root declares the source itself.

    string Location(const string &rootpath) const {
        return cat(declaration_file.empty() ? rootpath : declaration_file, line ? cat(":", line) : "");
    }
};

// An error at an import in the file named `file`: over the whole `import ...;`.
static Diagnostic ImportDiagnostic(const string &file, const Import &imp, const string &msg) {
    Diagnostic d;
    d.where = LocOf(imp.line);
    if (imp.end.line > 0) {
        d.where.endline = imp.end.line;
        d.where.endcol = imp.end.col;
    }
    d.message = msg;
    d.text = RenderDiagnostic(d, file, {});
    return d;
}

[[noreturn]] static void ImportError(const string &file, const Import &imp, const string &msg) {
    auto d = ImportDiagnostic(file, imp, msg);
    throw CompileError { d.text, { d } };
}

// Parses a root file and, transitively, everything it imports (each file once).
// `import a.b;` resolves relative to the importing file's package root (§11.1):
// the root file's directory for the program's own files, a library's
// directory for its modules; then as a module of a package the root
// declared; then in the standard library. `import .a.b;` resolves relative to
// the importing file's directory. `import name from "source";` declares a
// package in the root file and is a requirement anywhere else, which the
// root's declaration must satisfy (docs/design/packages.md §4.3). A file's
// text comes from `sources` where that has it (SourceProvider, utils.h),
// else from disk. `exedir` is the compiler's directory, where a release
// keeps the packages compiled into it. An import that fails is reported
// at the import (Ast::Report), and the program goes on without what it
// would have loaded: the names it would have declared are unknown where
// they are used.
void ParseProgram(Ast &ast, const string &rootpath, const vector<string> &stdlibdirs,
                  const string &exedir, const SourceProvider &sources, const ProjectManifest *project,
                  ProjectResolution *resolution, ProjectInputs *inputs) {
    const bool exact = inputs && inputs->exact;
    auto track = [&](int index, const string &path) {
        if (!inputs) return;
        const auto &pkg = ast.packages[index];
        if (!pkg.stdlib && pkg.cachekey.empty() && pkg.builtin < 0) inputs->Track(path);
    };
    const auto vendor = resolution && !resolution->vendor.directory.empty() ? &resolution->vendor : nullptr;
    const auto vendor_prefix = vendor ? vendor->directory + "/src/" : string();
    auto available = [&](const string &path) {
        if (vendor && path.starts_with(vendor_prefix)) return vendor->ids.contains(path);
        if (exact) return inputs->Track(path) != nullptr;
        return (sources && sources(path)) || FileExists(path);
    };
    // The program is package 0; a standard library directory becomes a
    // package the first time a module in it is reached.
    const auto &entry = project ? project->entry : rootpath;
    auto rootdir = DirOf(entry);
    ast.packages.push_back(Package { PathStem(entry), rootdir, false });
    auto sidecar = [&](Package &pkg, bool isprogram, bool local) {
        if (exact) local = true;
        auto data = inputs && local ? &inputs->Capture(cat(pkg.root, pkg.name, ".build")) : nullptr;
        LoadSidecar(pkg, isprogram, data);
        if (inputs && local && inputs->native) {
            for (const auto &path : pkg.csources) inputs->Track(path);
            for (const auto &path : pkg.cheaders) inputs->Track(path);
        }
    };
    sidecar(ast.packages[0], true, true);
    auto stdlibpkg = [&](const string &dir) {
        for (size_t i = 0; i < ast.packages.size(); i++)
            if (ast.packages[i].stdlib && ast.packages[i].root == dir) return (int)i;
        ast.packages.push_back(Package { "stdlib", dir, true });
        return (int)ast.packages.size() - 1;
    };
    map<string, DeclaredPackage> declared;
    if (project)
        for (auto &[name, p] : project->packages)
            declared.emplace(name, DeclaredPackage { p.source, -1, p.line, project->path });
    // Tests replace the application entry. Restore its source-only direct imports
    // from the checked lock, resolving path selections relative to the manifest.
    if (resolution && resolution->IncludesTestPackages()) {
        auto &application = resolution->application_inputs ? *resolution->application_inputs : resolution->previous;
        for (const auto &edge : application.roots) {
            if (declared.contains(edge.name)) continue;
            const auto &node = application.packages.at(edge.name);
            PackageSource source;
            if (!node.path.empty()) {
                source.ispath = true;
                source.text = node.path;
                source.dir = PackageDir(cat(DirOf(project->path), node.path));
            } else source = GitPackageSource(node.url, node.ref);
            declared.emplace(edge.name, DeclaredPackage { std::move(source), -1, 0, resolution->lockfile });
        }
    }
    // A package is its directory: every .goose file under its root is its
    // own, and its native part is built in a directory named by that root.
    // Two packages cannot share one; the program can share its root with one.
    auto checkroot = [&](const string &name, const string &root) {
        for (size_t i = 1; i < ast.packages.size(); i++)
            if (!ast.packages[i].stdlib && ast.packages[i].root == root)
                throw CompileError { cat("the packages ", ast.packages[i].name, " and ", name,
                                         " have the same root, ", root,
                                         ": each package needs a directory of its own") };
    };
    // An unused manifest declaration never touches its source or native sidecar.
    auto select_release = [&](const string &name, DeclaredPackage &p) {
        if (resolution && !resolution->IncludesTestPackages() && project->test_packages.contains(name))
            throw CompileError { cat("test-only package ", name, " cannot be imported by the application") };
        if (!p.declaration_file.empty() && !p.source.ispath && p.source.url.empty())
            p.source = resolution->SelectRelease(name, project->packages.at(name));
    };
    auto materialize = [&](const string &name, DeclaredPackage &p) {
        if (p.pkg >= 0) return p.pkg;
        select_release(name, p);
        if (inputs && p.source.ispath) inputs->Track(cat(p.source.dir, name, ".goose"));
        string cachekey;
        auto root = resolution ? resolution->Load(p.source, name, cachekey) : PackageRoot(p.source, name);
        checkroot(name, root);
        Package package { name, root, false };
        if (!p.source.ispath) package.cachekey = resolution ? cachekey : GitCacheKey(p.source);
        sidecar(package, false, p.source.ispath);
        ast.packages.push_back(std::move(package));
        return p.pkg = (int)ast.packages.size() - 1;
    };
    // Loads a blessed package (§4.5) once, under its package name among the
    // declared ones: from where the compiler's build put it, or a release
    // beside the compiler, when it is compiled in, else from its source as a
    // declared package would be (a path in the table is relative to the
    // source tree the standard library is found in).
    auto loadblessed = [&](const BlessedEntry &be) -> int {
        auto it = declared.find(be.package);
        if (it != declared.end()) return materialize(it->first, it->second);
        auto builtin = BuiltinLookup(be.package);
        auto builtindir = builtin ? BuiltinSrcDir(*builtin, exedir) : string();
        PackageSource src;
        src.text = be.source;
        string root, cachekey;
        if (builtin && PathExists(cat(builtindir, be.package, ".goose"))) {
            src.ispath = true;
            src.dir = root = builtindir;
        } else if (IsPathSource(be.source)) {
            auto rel = be.source.rfind("./", 0) == 0 ? be.source.substr(2) : be.source;
            for (auto &dir : stdlibdirs) {
                auto cand = cat(dir, "../", rel);
                if (PathExists(cat(cand, "/", be.package, ".goose"))) {
                    src.ispath = true;
                    src.dir = PackageDir(cand);
                    break;
                }
            }
            if (src.dir.empty())
                throw CompileError { cat("cannot find the blessed package ", be.package,
                                         " at ", be.source, " of the source tree") };
            root = PackageRoot(src, be.package);
        } else {
            src = ParsePackageSource(cat(be.source, "@", be.ref), "");
            root = resolution ? resolution->Load(src, be.package, cachekey) : PackageRoot(src, be.package);
        }
        checkroot(be.package, root);
        ast.packages.push_back(Package { be.package, root, false });
        auto &p = ast.packages.back();
        if (!src.ispath) p.cachekey = resolution ? cachekey : GitCacheKey(src);
        if (builtin && root == builtindir) p.builtin = BuiltinIndex(builtin);
        sidecar(p, false, false);
        declared.emplace(be.package, DeclaredPackage { src, (int)ast.packages.size() - 1, 0 });
        return (int)ast.packages.size() - 1;
    };
    vector<pair<string, int>> queue = { { rootpath, 0 } };   // (path, its package).
    set<string> loaded = { rootpath };
    map<string, int> fileof;                 // Resolved path -> index in ast.sources.
    vector<vector<string>> importsof;        // Per source, the paths it imports.
    // An imported file's first import, where an error opening it is.
    map<string, pair<string, Import>> importedat;
    // The packages whose declaration, or blessed load, failed: what imports
    // them again was reported at that import.
    set<string> failedpkgs;
    while (!queue.empty()) {
        auto [path, pkg] = queue.back();
        queue.pop_back();
        auto contents = make_unique<string>();
        if (vendor && path.starts_with(vendor_prefix)) {
            *contents = vendor->Load(path);
        } else if (auto text = sources ? sources(path) : nullptr) {
            *contents = *text;
            StripBom(*contents);
        } else if (exact || !LoadSource(path, *contents)) {
            auto it = importedat.find(path);
            if (it == importedat.end()) throw CompileError { cat("cannot open file: ", path) };
            ast.Report(ImportDiagnostic(it->second.first, it->second.second,
                                        cat("cannot open file: ", path)));
            continue;
        }
        auto fileidx = (int)ast.sources.size();
        ast.sources.emplace_back(path, std::move(contents));
        ast.filepkg.push_back(pkg);
        auto stem = PathStem(path);
        if (stem == "net" || stem == "io" || stem == "file" || stem == "task" || stem == "stream" || stem == "time" || stem == "channel") {
            for (auto &dir : stdlibdirs) {
                auto candidate = cat(dir, stem, ".goose");
                if (!available(candidate)) continue;
                std::error_code ec;
                if (candidate == path || filesystem::equivalent(path, candidate, ec)) {
                    if (stem == "file") ast.filemodule = fileidx;
                    else if (stem == "net") ast.netmodule = fileidx;
                    else if (stem == "io") ast.iomodule = fileidx;
                    else if (stem == "channel") ast.channelmodule = fileidx;
                    else if (stem == "time") ast.timemodule = fileidx;
                    else if (stem == "task") ast.taskmodule = fileidx;
                    else ast.streammodule = fileidx;
                }
                break;
            }
        }
        fileof[path] = fileidx;
        importsof.emplace_back();
        auto &[filename, source] = ast.sources.back();
        Parser parser(ast, filename, *source, fileidx);
        parser.ParseTop();
        for (auto &imp : parser.imports) {
            // The package this import declares or loads, where it does.
            string pkgname;
            try {
                if (resolution && !resolution->removing.empty() && !imp.relative &&
                    imp.path.substr(0, imp.path.find('/')) == resolution->removing) {
                    // Follow the first live import back to this entry. The
                    // old lock can be stale or the entry may be a real test.
                    auto chain = resolution->removing;
                    for (auto file = filename; file != rootpath && importedat.contains(file);
                         file = importedat.at(file).first) {
                        auto owner = ast.filepkg[fileof.at(file)];
                        auto parent = ast.filepkg[fileof.at(importedat.at(file).first)];
                        if (owner != parent) chain = ast.packages[owner].name + " -> " + chain;
                    }
                    ImportError(filename, imp, cat("cannot remove ", resolution->removing, ": still imported (",
                                resolution->IncludesTestPackages() ? "tests" : "project", " -> ", chain, ")"));
                }
                auto imppkg = pkg;
                string imppath;
                PackageSource src;
                if (!imp.source.empty()) {
                    if (failedpkgs.count(imp.path)) continue;
                    pkgname = imp.path;
                    try {
                        src = ParsePackageSource(imp.source, DirOf(path));
                    } catch (CompileError &e) {
                        ImportError(filename, imp, e.msg);
                    }
                    auto it = declared.find(imp.path);
                    if (it != declared.end()) select_release(imp.path, it->second);
                    if (fileidx == 0) {
                        // The root declares the package, and imports its entry.
                        if (it != declared.end() && it->second.declaration_file.empty())
                            ImportError(filename, imp, cat("the package ", imp.path,
                                                                " is declared twice"));
                        if (it == declared.end()) {
                            it = declared.emplace(imp.path, DeclaredPackage { src, -1, imp.line.line }).first;
                        } else {
                            auto &d = it->second;
                            bool release = d.declaration_file == project->path && !project->packages.at(imp.path).registry.empty();
                            if (!SameSource(d.source, src) || (!release && d.source.ref != src.ref))
                                ImportError(filename, imp, cat(imp.path, " from ", src.text,
                                    " conflicts with ", d.Location(rootpath),
                                    " declaring ", d.source.text));
                            if (release && d.source.ref != src.ref) {
                                materialize(it->first, d);
                                resolution->CheckRef("", imp.path, src);
                            }
                            d.declaration_file.clear();
                            d.line = imp.line.line;
                        }
                    } else {
                        // A requirement: satisfied by the root's declaration, or
                        // by the blessed table where the root declared nothing.
                        if (it == declared.end())
                            if (auto be = BlessedLookup(imp.path); be && be->package == imp.path) {
                                loadblessed(*be);
                                it = declared.find(imp.path);
                            }
                    }
                    if (it == declared.end()) {
                        // A requirement the root does not satisfy: the error is
                        // the line to add there.
                        ImportError(filename, imp,
                                    cat(ast.packages[pkg].name, " needs the package ", imp.path,
                                        ": add\n    import ", imp.path, " from \"",
                                        SourceForRoot(src, rootdir), "\";\nto ", rootpath,
                                        " (packages are declared by the root file only)"));
                    } else if (fileidx != 0 && !SameSource(it->second.source, src)) {
                        ImportError(filename, imp,
                                    cat(ast.packages[pkg].name, " needs the package ", imp.path,
                                        " from ", src.text, ", which ",
                                        it->second.Location(rootpath), " declared from a different source, ",
                                        it->second.source.text));
                    } else if (fileidx != 0 && it->second.source.ref != src.ref) {
                        if (resolution) {
                            materialize(it->first, it->second);
                            resolution->CheckRef(pkg == 0 ? "" : ast.packages[pkg].name, imp.path, src);
                        } else {
                            ast.Warn(LocOf(imp.line),
                                     cat(ast.packages[pkg].name, " needs the package ", imp.path,
                                         " at ", src.ref, ", which ", it->second.Location(rootpath), " declares at ", it->second.source.ref));
                        }
                    }
                    imppkg = materialize(it->first, it->second);
                    imppath = cat(ast.packages[imppkg].root, imp.path, ".goose");
                } else if (imp.relative) {
                    imppath = cat(DirOf(path), imp.path, ".goose");
                } else {
                    // A file under this package's root; a module of a package the
                    // root declared (`import pkg;` is its entry, `import pkg.sub;`
                    // its sub.goose); a blessed name, its package loaded as if
                    // the root had declared it (§4.5); the standard library.
                    auto local = cat(ast.packages[pkg].root, imp.path, ".goose");
                    track(pkg, local); // Also a missing file that would shadow a package or stdlib.
                    auto first = imp.path.substr(0, imp.path.find('/'));
                    auto rest = imp.path.size() > first.size() ? imp.path.substr(first.size() + 1)
                                                               : first;
                    auto it = declared.find(first);
                    // A package's own name, from inside it, is its own file.
                    if (it != declared.end() && it->second.pkg == pkg) it = declared.end();
                    if (failedpkgs.count(first)) continue;
                    auto blessed = it == declared.end() && !available(local) ? BlessedLookup(first)
                                                                               : nullptr;
                    if (blessed) pkgname = blessed->package;
                    if (it != declared.end()) {
                        if (available(local))
                            ImportError(filename, imp,
                                        cat(imp.path, " is both a file of this package (", local,
                                            ") and the declared package ", first, "'s module"));
                        imppkg = materialize(it->first, it->second);
                        imppath = cat(ast.packages[imppkg].root, rest, ".goose");
                    } else if (blessed) {
                        try {
                            imppkg = loadblessed(*blessed);
                        } catch (CompileError &e) {
                            ImportError(filename, imp, e.msg);
                        }
                        imppath = cat(ast.packages[imppkg].root, rest, ".goose");
                    } else {
                        imppath = local;
                        if (!available(local)) {
                            for (auto &dir : stdlibdirs) {
                                auto cand = cat(dir, imp.path, ".goose");
                                if (available(cand)) {
                                    imppath = cand;
                                    imppkg = stdlibpkg(dir);
                                    break;
                                }
                            }
                            // Not found: where it was looked for, the standard
                            // library being the directories that hold std.goose.
                            if (imppath == local) {
                                auto name = imp.path;
                                for (auto &c : name) if (c == '/') c = '.';
                                auto msg = cat("cannot find the module ", name,
                                               ", looked for\n    ",
                                               ForwardSlashes(AbsolutePath(local)));
                                auto havestd = false;
                                for (auto &dir : stdlibdirs)
                                    if (HasStdlib(dir)) {
                                        havestd = true;
                                        auto cand = cat(dir, imp.path, ".goose");
                                        Append(msg, "\n    ", ForwardSlashes(AbsolutePath(cand)));
                                    }
                                if (!havestd) {
                                    Append(msg, "\nand found no standard library, looking in");
                                    auto searched = stdlibdirs.empty() ? StdlibCandidates(exedir) : stdlibdirs;
                                    for (auto &dir : searched)
                                        Append(msg, "\n    ", ForwardSlashes(AbsolutePath(dir)));
                                    Append(msg, "\nset --stdlib or GOOSE_STDLIB to its directory");
                                }
                                ImportError(filename, imp, msg);
                            }
                        }
                    }
                }
                if (resolution && pkg != imppkg && !ast.packages[imppkg].stdlib)
                    resolution->Edge(pkg == 0 || ast.packages[pkg].stdlib ? "" : ast.packages[pkg].name,
                                     ast.packages[imppkg].name, imp.source.empty() ? nullptr : &src, pkg == 0);
                // What a package requires links after it (§5.5). In a project
                // a plain import can also refer to a manifest-declared package.
                if (pkg != imppkg && fileidx != 0 &&
                    (!imp.source.empty() || (project && !ast.packages[imppkg].stdlib))) {
                    auto &req = ast.packages[pkg].required;
                    if (std::find(req.begin(), req.end(), imppkg) == req.end())
                        req.push_back(imppkg);
                }
                track(imppkg, imppath);
                importsof[fileidx].push_back(imppath);
                ast.imports.push_back({ imp.line, imp.end, imppath });
                if (loaded.insert(imppath).second) {
                    queue.push_back({ imppath, imppkg });
                    importedat.emplace(imppath, make_pair(filename, imp));
                }
            } catch (CompileError &e) {
                if (e.diags.empty()) ast.Report(ImportDiagnostic(filename, imp, e.msg));
                for (auto &d : e.diags) ast.Report(d);
                auto it = declared.find(pkgname);
                if (!pkgname.empty() && (it == declared.end() || it->second.pkg < 0))
                    failedpkgs.insert(pkgname);
            }
        }
    }
    // A namespace alias's target must be a namespace some file declares,
    // which only now are all known. Where an error came first, a file that
    // would have declared it may be the one that failed to load or parse,
    // so the target is not reported as well. An alias may take the name of
    // a namespace: it holds in its own file alone, which then reaches that
    // namespace only through an alias of another name.
    if (ast.errors.empty())
        for (auto &a : ast.nsaliases) {
            if (ast.FindNS(a.target)) continue;
            Diagnostic d;
            d.where = LocOf(a.targetline);
            d.where.endline = a.targetline.line;
            d.where.endcol = a.targetline.col + (int)a.target.size();
            d.message = cat("unknown namespace ", a.target, " in namespace alias ", a.name);
            ast.Report(d);
        }
    // Globals initialize in import order: everything a file imports runs before
    // the file's own, so a global initializer may name an imported global
    // (`let IDENT = Xf { ..., t: float3_0 }`). Files parse in worklist order,
    // which is not that, so rank them by a post-order walk of the import graph
    // and stable-sort the initialization list by rank. A file in an import
    // cycle is visited once, and its rank is then whatever the walk reached
    // first, which is all that order can mean there.
    vector<int> rank(ast.sources.size(), 0);
    vector<char> state(ast.sources.size(), 0);   // 0 unvisited, 1 on the stack, 2 ranked.
    auto next = 0;
    std::function<void(int)> visit = [&](int f) {
        if (state[f]) return;
        state[f] = 1;
        for (auto &p : importsof[f]) {
            auto it = fileof.find(p);
            if (it != fileof.end()) visit(it->second);
        }
        state[f] = 2;
        rank[f] = next++;
    };
    for (size_t i = 0; i < ast.sources.size(); i++) visit((int)i);
    std::stable_sort(ast.globals.begin(), ast.globals.end(),
                     [&](VarDecl *a, VarDecl *b) {
                         return rank[a->line.fileidx] < rank[b->line.fileidx];
                     });
    // A sidecar's dylibs entry names a library some extern block declares
    // (§7.10): the program's, one in any package it uses; a package's, one
    // of its own. A package's blocks are those of all its files, including
    // modules this program does not import, which only a scan of them finds
    // (PackageExternNames); it is made only for a name no parsed block has.
    vector<set<string>> scanned(ast.packages.size());
    vector<bool> isscanned(ast.packages.size());
    auto scannedlibs = [&](size_t p) -> const set<string> & {
        if (!isscanned[p]) {
            PackageExternNames(ast, (int)p, &scanned[p]);
            isscanned[p] = true;
        }
        return scanned[p];
    };
    for (size_t p = 0; p < ast.packages.size(); p++) {
        auto &pkg = ast.packages[p];
        for (auto &d : pkg.dylibs) {
            auto found = false;
            for (auto sf : ast.functions)
                if (sf->dylib == d.name && (p == 0 || ast.filepkg[sf->line.fileidx] == (int)p))
                    found = true;
            for (size_t q = 1; q < ast.packages.size() && !found; q++)
                if ((p == 0 || q == p) && !ast.packages[q].stdlib && ast.packages[q].builtin < 0 &&
                    !ast.packages[q].root.empty() && scannedlibs(q).count(d.name))
                    found = true;
            if (!found)
                throw CompileError { cat(pkg.sidecar, ": dylibs maps ", d.name, ", which no "
                                         "extern block ", p == 0 ? "in the program" : "of the package",
                                         " names") };
        }
    }
}

// Resolve both scopes before publishing a new lock. Reading a locked graph
// primes exactly the same sources for subsequent offline builds and tests.
static int ResolveProjectGraphs(Ast &ast, const ProjectManifest &project, const vector<string> &stdlibdirs,
                                const string &exedir, bool writing, const set<string> &updates,
                                ProjectEdit *edit = nullptr, ProjectVendor *vendor = nullptr) {
    ProjectResolution resolution(project, writing ? ProjectResolution::WriteLock : ProjectResolution::UseLock);
    if (edit && !edit->adding) resolution.removing = edit->name;
    resolution.updates = updates;
    resolution.Read(vendor != nullptr);
    if (edit && resolution.original != edit->old_lock)
        throw CompileError { "lock changed during dependency edit: retry" };
    // A change of scope alone must not update a mutable Git ref or select
    // another compatible release. The newly traversed roots determine access.
    if (writing) resolution.previous.Include(resolution.previous_tests);
    ParseProgram(ast, project.entry, stdlibdirs, exedir, {}, &project, &resolution);
    if (!ast.errors.empty()) return 1;
    if (!writing) {
        resolution.VerifyGraph();
        resolution.VerifyTestRoots();
    }
    ProjectLock combined = resolution.current;
    ProjectResolution tests(project, resolution.mode);
    unique_ptr<Ast> test_ast;
    auto synthetic = cat(DirOf(project.path), ".bit-test-packages");
    if (!project.test_packages.empty()) {
        tests.application_inputs = &resolution.current;
        tests.removing = resolution.removing;
        tests.previous = writing ? resolution.previous : resolution.previous_tests;
        tests.updates = resolution.updates;
        tests.indexes = std::move(resolution.indexes);
        for (auto &[name, node] : resolution.current.packages) {
            auto old = tests.previous.packages.find(name);
            auto edges = node.requires_packages;
            if (old != tests.previous.packages.end() && old->second.SourceIdentity() == node.SourceIdentity())
                edges.insert(old->second.requires_packages.begin(), old->second.requires_packages.end());
            tests.previous.packages[name] = node;
            tests.previous.packages[name].requires_packages = std::move(edges);
        }
        string imports;
        for (auto &name : project.test_packages) Append(imports, "import ", name, ";\n");
        test_ast = make_unique<Ast>();
        test_ast->sink = ast.sink;
        SourceProvider overlay = [&](const string &path) { return path == synthetic ? &imports : nullptr; };
        ParseProgram(*test_ast, synthetic, stdlibdirs, exedir, overlay, &project, &tests);
        if (!test_ast->errors.empty()) return 1;
        // Verify against the stored test edges, without the application-only edges.
        if (!writing) {
            tests.previous = resolution.previous_tests;
            tests.VerifyGraph();
        }
        combined.Include(tests.current);
    }
    if (vendor) vendor->Publish(resolution, combined, ast, test_ast.get(), synthetic);
    if (writing) {
        resolution.CheckUpdates(combined);
        auto test_graph = project.test_packages.empty() ? nullptr : &tests.current;
        optional<FileLock> guard;
        if (edit) {
            if (!edit->CheckTests(project, resolution.current, combined, stdlibdirs, exedir)) return 1;
            guard.emplace(DirOf(project.path) + ".bit.lock.guard", "waiting for bit lock");
        } else ProjectResolution::VerifySource(project.path, project.contents);
        ProjectResolution::VerifySources(ast);
        if (test_ast) ProjectResolution::VerifySources(*test_ast, synthetic);
        if (edit) {
            edit->Publish(resolution.current.Encode(test_graph, project.test_packages));
            if (edit->adding && !combined.packages.contains(edit->name))
                printf("declared %s: not reachable, no lock entry until imported\n", edit->name.c_str());
            else printf("%s %s\n", edit->adding ? "added" : "removed", edit->name.c_str());
        } else resolution.current.Save(resolution.lockfile, resolution.original, test_graph, project.test_packages);
    }
    return 0;
}

static int RunProjectVendor(const string &exe, const vector<string> &args) try {
    ProjectVendor vendor(args);
    auto project = ReadProject(vendor.path);
    auto ast = make_unique<Ast>();
    return ResolveProjectGraphs(*ast, project, StdlibDirs("", exe), DirOf(exe), false, {}, nullptr, &vendor);
} catch (const CompileError &e) {
    fprintf(stderr, "bit vendor: %s\n", e.msg.c_str());
    return 1;
} catch (const filesystem::filesystem_error &e) {
    fprintf(stderr, "bit vendor: %s\n", e.what());
    return 1;
}

static int RunProjectEdit(const string &exe, const string &verb, const vector<string> &args) try {
    ProjectEdit edit(verb == "add", args);
    auto project = edit.Prepare();
    auto ast = make_unique<Ast>();
    return ResolveProjectGraphs(*ast, project, StdlibDirs("", exe), DirOf(exe), true, {}, &edit);
} catch (const CompileError &e) {
    fprintf(stderr, "bit %s: %s\n", verb.c_str(), e.msg.c_str());
    return 1;
} catch (const filesystem::filesystem_error &e) {
    fprintf(stderr, "bit %s: %s\n", verb.c_str(), e.what());
    return 1;
}

// Parses a program's dump as a program of its own and requires that dumping
// that gives back the same text: what `goose --dump` of the dump written to a
// file would print. `path` is where the dump's diagnostics say they are.
void CheckRoundtrip(const string &dumped, const string &path,
                    const vector<string> &stdlibdirs, const string &exedir) {
    Ast again;
    try {
        ParseProgram(again, path, stdlibdirs, exedir,
                     [&](const string &p) -> const string * { return p == path ? &dumped : nullptr; });
    } catch (CompileError &e) {
        throw CompileError { cat("the dump does not parse again:\n", e.msg) };
    }
    string redumped;
    again.Dump(redumped);
    if (redumped == dumped) return;
    // The first line that differs, which is where the two parses part.
    size_t pos = 0, line = 1;
    while (pos < dumped.size() && pos < redumped.size() && dumped[pos] == redumped[pos]) {
        if (dumped[pos] == '\n') line++;
        pos++;
    }
    auto lineat = [&](const string &s) {
        auto start = pos ? s.rfind('\n', pos - 1) : string::npos;
        start = start == string::npos ? 0 : start + 1;
        auto end = s.find('\n', pos);
        return s.substr(start, end == string::npos ? string::npos : end - start);
    };
    throw CompileError { cat("the dump does not roundtrip: its line ", line, " reads\n    ",
                             lineat(dumped), "\nand dumps again as\n    ", lineat(redumped)) };
}

void DumpTokens(const string &path) {
    string contents;
    if (!LoadSource(path, contents)) throw CompileError { cat("cannot open file: ", path) };
    Lexer lex(path, contents.c_str());
    string s;
    while (lex.tok != T_EOF) {
        Append(s, TName(lex.tok));
        switch (lex.tok) {
            case T_IDENT:  Append(s, " ", lex.attr); break;
            case T_INTLIT: Append(s, " ", lex.ival, " (", lex.attr, ")"); break;
            case T_FLTLIT: Append(s, " ", lex.fval); break;
            case T_STRLIT: s += " "; EscapeString(s, lex.sval, '"'); break;
            default: break;
        }
        s += "\n";
        lex.Next();
    }
    fputs(s.c_str(), stdout);
}

// The runtime C sources embedded into the compiler (runtime_inline.h), in the
// order a standalone program holds them (runtime.h has how they divide), and
// goose.h, the header native parts compile against (native.h).
static const char *runtimefiles[] = { "runtime.h", "runtime_impl.h", "runtime_threads.h",
                                      "runtime_ext.h", "runtime_os.h", "runtime_io_abi.h", "runtime_tasks.h", "runtime_task_calls.h", "runtime_channels.h", "runtime_task_io.h", "goose.h", "jit_c.h" };

static string RuntimeSections(std::initializer_list<const char *> names) {
    string s;
    for (auto name : names)
        for (auto &rf : runtime_files)
            if (string_view(rf.name) == name)
                Append(s, "/* ==== ", rf.name, " ==== */\n", rf.text, "\n");
    return s;
}

// What a separately built program and its runtime object must agree on: a
// hash of the runtime's text, which names the runtime's entry point.
string RuntimeVersion() {
    uint64_t h = 14695981039346656037ull;
    for (auto &rf : runtime_files)
        for (auto c : string_view(rf.text)) h = (h ^ (uint8_t)c) * 1099511628211ull;
    char buf[17];
    snprintf(buf, sizeof(buf), "%012llx", (unsigned long long)(h >> 16));
    return buf;
}

// The runtime object's C (goose --emit-runtime): the runtime that programs
// written with -o declare extern, for any program this compiler writes.
string RuntimeObjectSource() {
    return cat("/* The Goose runtime, written by `goose --emit-runtime`. Do not edit.\n"
               "   Compile it once, with the C compiler and flags of the programs it is\n"
               "   for, and link the object with every program `goose -o` writes (all\n"
               "   but --standalone ones). It needs no -D: a program hands the runtime\n"
               "   its configuration as it starts. A program from another version of\n"
               "   the compiler fails to link against it, missing gs_rt_start_<version>. */\n\n"
               "#define GS_SEPARATE_RUNTIME 1\n#define GS_RUNTIME_OBJECT 1\n"
               "#define GS_NEED_THREADS 1\n#define GS_RUNTIME_VERSION ", RuntimeVersion(),
               "\n\n", RuntimeSections({ "runtime.h", "runtime_impl.h", "runtime_threads.h",
                                          "runtime_ext.h", "runtime_os.h", "runtime_io_abi.h", "runtime_tasks.h", "runtime_task_calls.h", "runtime_channels.h", "runtime_task_io.h" }));
}

// Locates the src/runtime/ directory (only needed by --gen-runtime-header):
// an explicit env override, next to the executable, or relative to it in the
// source tree layout.
string FindRuntimeDir(const char *exe) {
    vector<string> cands;
    if (auto env = getenv("GOOSE_RUNTIME")) cands.push_back(cat(env, "/"));
    auto exedir = DirOf(exe);
    cands.push_back(cat(exedir, "runtime/"));
    cands.push_back(cat(exedir, "../../src/runtime/"));
    cands.push_back(cat(exedir, "../src/runtime/"));
    cands.push_back("src/runtime/");
    for (auto &dir : cands) {
        string probe;
        if (LoadFile(cat(dir, runtimefiles[0]), probe)) return dir;
    }
    throw CompileError { "cannot locate the runtime sources (src/runtime); "
                         "set GOOSE_RUNTIME" };
}

// Regenerates src/runtime_inline.h from src/runtime/, so the compiler binary
// is self-contained. Anyone editing the runtime re-runs this and rebuilds.
void GenRuntimeHeader(const char *exe) {
    auto dir = FindRuntimeDir(exe);
    string out = "// Generated by `goose --gen-runtime-header` from src/runtime/. "
                 "Do not edit.\n#pragma once\n\nnamespace goose {\n\n"
                 "struct RuntimeFile {\n    const char *name;\n    string_view text;\n"
                 "};\n\ninline const RuntimeFile runtime_files[] = {\n";
    for (auto rf : runtimefiles) {
        string src;
        if (!LoadFile(cat(dir, rf), src))
            throw CompileError { cat("cannot read runtime file: ", dir, rf) };
        if (src.find(")GSRT\"") != string::npos)
            throw CompileError { cat(rf, " contains the raw-string delimiter )GSRT\"") };
        Append(out, "    { \"", rf, "\", string_view(\n");
        // Blank-line boundaries keep chunks stable when earlier text changes.
        // Older MSVC caps single literals at ~16K, so long paragraphs also split.
        size_t pos = 0;
        while (pos < src.size()) {
            auto end = std::min(pos + 8000, src.size());
            for (auto line = pos; line < end;) {
                auto nl = src.find('\n', line);
                if (nl == string::npos || nl >= end) break;
                if (src.find_first_not_of(" \t\r", line) >= nl) {
                    end = nl + 1;
                    break;
                }
                line = nl + 1;
            }
            if (end < src.size() && src[end - 1] != '\n') {
                auto nl = src.rfind('\n', end - 1);
                if (nl != string::npos && nl >= pos) end = nl + 1;
            }
            Append(out, "R\"GSRT(", string_view(src).substr(pos, end - pos), ")GSRT\"\n");
            pos = end;
        }
        if (src.empty()) out += "\"\"\n";
        out += "    ) },\n";
    }
    out += "};\n\n}  // namespace goose\n";
    auto path = cat(dir, "../runtime_inline.h");
    string previous;
    if (LoadFile(path, previous) && previous == out) {
        printf("unchanged %s (%d bytes)\n", path.c_str(), (int)out.size());
        return;
    }
    ReplaceFileContents(path, out);
    printf("wrote %s (%d bytes)\n", path.c_str(), (int)out.size());
}

// At the end of this file, past the system headers it needs.
int RunOnCompilerStack(const function<int()> &fn);

// What --multi-test prints on a line of its own on stdout and on stderr after
// each file, with the exit code a run on the file alone would have had and
// the file's name as given.
constexpr const char *MULTIMARK = "==== goose --multi-test: exit";

// The options run, build and check share, for their help.
constexpr const char *COMPILEOPTIONS =
R"(  --stats               Print what the compile did: the declarations parsed,
                        the specializations, the optimizations, the bounds
                        checks removed and the files written.
  --color when          Color errors and warnings: auto (on a terminal, unless
                        NO_COLOR is set), always or never.
  --diagnostics json    Print the errors and warnings as JSON on stdout, and
                        the --stats lines on stderr.
  --offline             Fetch nothing: a package that is not fetched is an
                        error at its import, which @cmd@ fetch resolves.
  -D NAME[=VALUE]       Define a C macro in the generated program (or -DNAME).
  --stdlib dir          The standard library's directory (or GOOSE_STDLIB);
                        found from where @cmd@ is by default.
  --update              Fetch packages at a tag or branch again (a commit is
                        never fetched again).
  --stack-reserve size  Address space reserved per data stack, from 64K, with a
                        K, M, G or T suffix (default 2G).
  --stacks              Report the data stacks the program and each worker can
                        take, and the cap that puts on hardware_threads().
  --no-bce              Keep every bounds check.
  --bce-lines           Report the bounds checks elided and kept on each line.
  --specs               Print the specializations of each function.
)";

constexpr const char *DEBUGOPTION =
R"(  --debug               Overflow, range and tag checks that name the source
                        line they fail on.
  -g, --debug-info      --debug, and the C built for a debugger: #line
                        directives, a debug map, -O0 unless an -O is given,
                        and under @cmd@ run the @language@ frames of a failure.
)";

// The help on a command or topic, `goose help` or `goose --help`'s for ""
// or "help", and "" for none. Each starts with its usage lines and a blank
// line, which a command line without a file prints.
static string HelpTemplate(const string &topic) {
    auto input = sunbit_driver ? "[file.goose | --project FILE]" : "file.goose";
    string projectoption = sunbit_driver
        ? "  --project FILE        Use this manifest. With no input, read ./bit.project.\n"
          "  --locked              Require bit.lock in project mode (the default).\n" : "";
    if (sunbit_driver && (topic == "check" || topic == "run" || topic == "build"))
        projectoption += "  --vendored            Verify vendor/ beside the manifest, or use --vendored=DIR.\n";
    if (topic.empty() || topic == "help") return
R"(usage: @cmd@ <command> file.goose [options]
       @cmd@ file.goose [options] [-- program args...]

Commands:
  run        Compile a program and run it in this process, which @cmd@
             file.goose does too.
  build      Build an executable or shared library with a C compiler.
  check      Parse and typecheck a program, and run nothing.
  fetch      Fetch the packages a program declares.
@projectcommands@  format     Rewrite @language@ files in the standard layout.
  toolchain  Report the C compiler, cmake and git found, and @home@.
  version    Print the compiler's version (or --version).
  lsp        Serve an editor over the Language Server Protocol.
  completion Print a shell's completion script for @cmd@.
  help       Print this (or --help, -h); with a command, that command's help.

Common options:
  -O0, -O1, -O2   Inlining level (default -O2; -O0 with -g).
  --debug         Overflow, range and tag checks that name the source line
                  they fail on.
  -g, --debug-info
                  --debug, and the program built for a debugger.
  --stats         Print what the compile did (declarations, bounds checks
                  removed, files written).
  --color when    Color errors and warnings: auto (on a terminal, unless
                  NO_COLOR is set), always or never.
  -- args...      What follows is the program's arguments.

Environment:
  @home@      Settings and default cache for packages and builds
                  (default ~/@dir@).
@cacheenv@  GOOSE_CC        The C compiler, where --cc is not given.
  GOOSE_STDLIB    The standard library, where --stdlib is not given.
  GOOSE_PROGRESS  plain or live: how progress shows on stderr.

@cmd@ <command> --help, or @cmd@ help <command>, lists a command's options.
@cmd@ help c covers writing the C yourself (@cmd@ -o out.c), and @cmd@ help
internals the options for looking into the compiler and testing it. @cmd@
help --man prints all of the help as a man page.
)";
    if (topic == "run") return cat("usage: @cmd@ run ", input,
R"( [options] [-- program args...]
       @cmd@ file.goose [options] [-- program args...]

Compiles the program and runs it in this process with TinyCC, and exits with
its exit code. What follows -- is the program's arguments. Threads and queues
work without an external C compiler. Packages with C sources need one.
Use @cmd@ build for C initialization hooks defined in included headers.

Options:
  -O0, -O1, -O2         Inlining level (default -O2; -O0 with -g).
)", projectoption, DEBUGOPTION, COMPILEOPTIONS,
R"(  --cc name|path        The C compiler for packages' native parts: msvc,
                        clang-cl, clang, gcc, cc or a path (or GOOSE_CC).
  -v                    Print each command that builds a native part, and
                        what it prints.
)");
    if (topic == "build") return cat("usage: @cmd@ build ", input, R"( [options]

Builds an executable beside the source with a C compiler on this machine,
or a shared library with --shared (@cmd@ toolchain says which), linking the
runtime and the native parts of the packages the program uses. Intermediates
go under the cache directory.

Options:
  -o exe                Where the executable goes.
  -O0, -O1, -O2         Inlining level (default -O2; -O0 with -g).
  --profile dev-fast    Skip C optimization for the generated program only.
  --profile small       Minimize the executable using the host linker.
                        On Windows use MSVC or clang-cl. Both profiles
                        keep normal checks and inlining. Incompatible with
                        --debug, -g, --debug-info, --standalone, --shared
                        and --jit.
  --debug               Check overflow, ranges and tags at runtime. Emit C
                        debug information with C optimization off. Keeps
                        the default @language@ inlining level (-O2).
  -g, --debug-info      Add .goose breakpoints and stepping to --debug.
                        Emit #line directives and a .debug.json map beside
                        the C. Use -O0 inlining by default. An explicit -O
                        can inline calls and remove frames.
)", projectoption, COMPILEOPTIONS,
R"(  --cc name|path        The C compiler: msvc, clang-cl, clang, gcc, cc or a
                        path (or GOOSE_CC; by default the first one found).
  --standalone          Compile the runtime into the program rather than link
                        the runtime object built once per C compiler.
  --shared              Build a self-contained shared library (.dll, .dylib or
                        .so). Its export fns and goose_init/goose_exit are the
                        host entry points; implies --standalone.
  --header out.h        With --shared: also write the host's header, declaring
                        the export fns and goose_init/goose_exit.
  -v                    Print each command the build runs and what it prints.
  --dry-run             Print the commands the build would run, and run none.
)");
    if (topic == "check") return cat("usage: @cmd@ check ", input, R"( [options]

Parses and typechecks the program and what it imports, and writes and runs
nothing.

Options:
)", projectoption, COMPILEOPTIONS);
    if (sunbit_driver && (topic == "search" || topic == "info")) {
        bool info = topic == "info";
        return cat(info ? "usage: bit info NAME [--version V]" : "usage: bit search QUERY",
                   " (--index URL | --registry ALIAS) [--project FILE] [--limit N] [--json] [--offline]\n\n",
                   info ? "Show releases and an exact bit add command for an available version.\n"
                        : "Find packages by exact name, prefix or substring in one Git index.\n",
                   "Reads metadata only. A listed version does not establish compatibility.\n"
                   "  --index URL          Query this explicit Git index URL.\n"
                   "  --registry ALIAS     Use an index declared by this project.\n"
                   "  --project FILE       Manifest for --registry (default: bit.project).\n",
                   info ? "  --version V          Inspect an exact MAJOR.MINOR.PATCH release.\n" : "",
                   "  --limit N            Maximum results, 1..100 (default: ", info ? "100" : "10", ").\n"
                   "  --json               Output format 1, with bit add arguments when available.\n"
                   "  --offline            Use the last confirmed local index. It may be stale.\n");
    }
    if (sunbit_driver && (topic == "publish" || topic == "yank")) {
        bool publish = topic == "publish";
        return cat("usage: bit ", topic, " NAME --index URL --version V ",
                   publish ? "--source URL --rev OID " : "", "(--dry-run | --prepare DIR)\n\n",
                   publish ? "Inspect committed sources and propose a new release. Local edits are ignored.\n"
                           : "Propose withdrawal of an existing release. Existing locks remain usable.\n",
                   "Requires Git, Python 3 and a registered SSH signing key. Never pushes.\n"
                   "  --index URL      Public HTTPS Git index with a main branch.\n"
                   "  --version V      Exact MAJOR.MINOR.PATCH release.\n",
                   publish ? "  --source URL     Public HTTPS Git source repository.\n"
                             "  --rev OID        Full lowercase source commit ID.\n" : "",
                   "  --dry-run        Print a preview without signing.\n"
                   "  --prepare DIR    Sign and save proposal.bundle and review.json in a new directory.\n");
    }
    if (sunbit_driver && topic == "registry") return
R"(usage: bit registry mirror set --kind KIND --from URL --to URL [--to URL ...] [--allow-origin]
       bit registry mirror list [--json]
       bit registry mirror remove --kind KIND --from URL

Manage exact HTTPS routes in SUNBIT_HOME/registry-mirrors.json offline.
Set replaces one rule. Pinned source fetches use the listed order.
Index rules require --allow-origin to select releases. The original main
chooses the commit, then mirrors supply it. Existing locks need no index.

Options:
  --kind KIND           index or source, matched independently.
  --from URL            Canonical HTTPS repository URL in the project.
  --to URL              HTTPS mirror URL. Repeat in preferred order.
  --allow-origin        Allow origin for ref lookup and as the last fallback.
  --json                List format 1 settings as JSON.
)";
    if (sunbit_driver && topic == "cache") return
R"(usage: bit cache dir [--set PATH | --reset]

Show the active cache directory and its source. SUNBIT_CACHE_DIR overrides
the saved choice. Otherwise the cache defaults to SUNBIT_HOME (~/.sunbit).
Choose an absolute path for packages, build files and toolchain probes.
Settings stay under SUNBIT_HOME. Switching leaves all old files in place.

Options:
  --set PATH            Check the directory and save it for this user.
  --reset               Clear the saved choice, retaining both caches.
)";
    if (sunbit_driver && topic == "vendor") return
R"(usage: bit vendor --locked [--project FILE] [--offline] [--output DIR]

Export locked Git and registry sources for the application and tests.
Path dependencies stay in place. Reuse an identical export. Choose a new
directory when the lock changes or the destination contains other files.

  --locked              Require the existing lock without updating it.
  --project FILE        Read this manifest (default ./bit.project).
  --offline             Use only packages already available locally.
  --output DIR          Destination relative to the manifest, or an absolute
                        path (default vendor next to the manifest).
)";
    if (sunbit_driver && topic == "doc") return
R"(usage: bit doc [SYMBOL] [--package NAME] [--project FILE] [--vendored[=DIR]]
               [--json] [--locked] [--offline]
       bit doc --std MODULE [SYMBOL] [--json]

Read source declarations and examples without building or fetching packages.
An exact name lists all overloads. Qualify it as ns::name or ::name to narrow
the results. Types include their visible fields and variants.

  --project FILE        Read this project (default ./bit.project).
  --package NAME        Select a reachable dependency in the application lock.
  --std MODULE          Read one standard library module without a project.
  --vendored            Verify vendor/ beside the manifest, or use --vendored=DIR.
  --json                Print a format 1 interface report.
  --locked              Require the project lock (always in project mode).
  --offline             Use local sources only (always in effect).
)";
    if (sunbit_driver && topic == "deps") return
R"(usage: bit deps [--project FILE] [--why PACKAGE] [--tests] [--json] [--locked] [--offline]

List the direct and transitive packages recorded in bit.lock and their sources.
This command only reads the manifest and lock. It works with an empty cache.

Options:
  --project FILE        Read this manifest (default ./bit.project).
  --why PACKAGE         Show all dependency edges leading to this locked package.
  --tests               Include packages reachable from the test roots.
  --json                Print a versioned graph of locked packages and edges.
  --locked              Use the existing lock (always in effect).
  --offline             Read local metadata only (always in effect).
)";
    if (sunbit_driver && topic == "add") return
R"(usage: bit add PACKAGE (--path DIR | --git URL --rev COMMIT |
                       --registry ALIAS --version VERSION [--index URL])
               [--test] [--project FILE] [--offline]

Declare a dependency and lock reachable imports. An unused application
declaration does not fetch the package.

Options:
  --path DIR            Package directory relative to the manifest.
  --git URL             Git repository, requires --rev.
  --rev COMMIT          Full lowercase Git commit ID.
  --registry ALIAS      Registry name, requires --version.
  --index URL           Declare the alias with this Git index URL.
  --version VERSION     Exact version (1.4.0) or explicit ^ or ~ range.
  --test                Authorize this dependency for tests only.
  --project FILE        Edit this manifest (default ./bit.project).
  --offline             Do not fetch or look up remote refs.
)";
    if (sunbit_driver && topic == "remove") return
R"(usage: bit remove PACKAGE [--project FILE] [--offline]

Remove an unused package declaration and any test grant. Resolve the
application and tests first. Imports in source files are never rewritten.

Options:
  --project FILE        Edit this manifest (default ./bit.project).
  --offline             Do not fetch or look up remote refs.
)";
    if (sunbit_driver && topic == "upgrade") return
R"(usage: bit upgrade PACKAGE [--project FILE] [--offline] [--timeout-ms N] [--apply ID]

Preview one locked Git or registry dependency in a copy of a trusted project.
Show both selections, check and build the application, then run its JIT and
native tests. No tests means unverified. Only --apply can replace bit.lock.

Options:
  --project FILE        Use this manifest (default ./bit.project).
  --offline             Do not fetch or look up remote refs.
  --timeout-ms N        Limit each JIT and native test file as in bit test.
  --apply ID            Recreate and retest this preview before adopting it.
)";
    if (sunbit_driver && topic == "dev") return
R"(usage: bit dev [--project FILE] [--locked] [--offline] [--vendored[=DIR]] [-- ARG ...]
       bit dev (--check | --test [TEST_FILE ...]) [--project FILE] [--locked] [--offline] [--vendored[=DIR]]

Run in the project directory. Stop the previous process tree before checking
a save. Errors and exits wait for another edit. Ctrl-C stops watching.

  --check               Check the application without running it.
  --test [TEST_FILE ...]  Recheck and run all tests or just the listed tests/NAME_test.goose
                          files relative to the manifest, once each in filename order.
  --project FILE        Read this manifest (default: ./bit.project).
  --locked              Require an up-to-date bit.lock (always in effect).
  --offline             Use local sources only (always in effect).
  --vendored            Verify vendor/ beside the manifest, or use --vendored=DIR.
)";
    if (sunbit_driver && topic == "debug") return
R"(usage: bit debug --json=1 --test TEST_FILE --break PATH:LINE --watch NAME[,NAME...]
                 [--next 0|1] [--timeout-ms N] [--project FILE] [--locked] [--offline]

Run one trusted project test once with native -g -O0. Requires Apple LLDB DAP
(LLVM 21) on macOS or GDB MI2 on Linux. The program reads EOF. Its output,
compiler diagnostics and debugger logs are discarded.

  --test TEST_FILE      Select a discovered tests/*_test.goose file.
  --break PATH:LINE     First hit at this exact line (1-based). Use a path
                        relative to the manifest or @alias/path for a direct
                        local dependency.
  --watch NAMES         Inspect 1 to 16 distinct comma-separated identifiers.
                        Only integer and boolean scalars are readable.
  --next N              Step over one source line after the hit (0 or 1,
                        default 0).
  --timeout-ms N        Budget for build and run, 1..2147483647 (default 10000).
  --project FILE        Read this manifest (default ./bit.project).
  --locked              Require a current lock (always in effect).
  --offline             Resolve dependencies locally (always in effect).
  --json=1              Required. Write one format 1 report to stdout.

Exit 0 means a complete observation with natural exit and confirmed cleanup.
Check program.exit_code separately and rerun the original test after editing.
Exit 2 indicates an invalid request or unsupported path or backend.
Other failures, including uncertain cleanup, exit 1.
)";
    if (sunbit_driver && topic == "test") return
R"(usage: bit test [--project FILE] [--locked] [--offline] [--vendored[=DIR]] [--jit | --native] [-O0 | -O1 | -O2]
                [--debug | -g | --debug-info] [--stats] [--list | --timeout-ms N]
                [--json | --json=2] [TEST_FILE ...]

Check the application, then run each tests/*_test.goose entry in its own process.
Tests run from the manifest directory. A failed entry does not stop the others.
Pass paths such as tests/parser_test.goose to run only those entries.
Paths are relative to the manifest. Each selected file runs once in filename order.

Options:
  --list                List selected paths without compiling or running the tests.
  --timeout-ms N        Limit each file to 1..2147483647 ms, including native lock,
                        build and execution. Continue after a timeout.
  --json                Write format 1 to stdout. Cannot represent a timeout.
  --json=2              Write format 2. Required for JSON with --timeout-ms.
  --project FILE        Read this manifest (default ./bit.project).
  --locked              Require the application lock (the default).
  --vendored            Verify vendor/ beside the manifest, or use --vendored=DIR.
  --offline             Use only packages already available locally.
  --jit                 Run with TinyCC (the default).
  --native              Build and run with the system C compiler.
  -O0, -O1, -O2         Set the @language@ inlining level for the application check
                        and test entries. The last level wins (default -O2,
                        or -O0 with -g unless explicitly set).
  --debug               Enable runtime overflow, conversion and tag checks.
  -g, --debug-info      Also generate source-level debugging information.
  --stats               Print compiler statistics for the application check
                        and compiled tests to stderr.
)";
    if (sunbit_driver && topic == "init") return
R"(usage: bit init [DIRECTORY]
       bit init --with-tests [DIRECTORY]
       bit init --lib [--name NAME] [DIRECTORY]

Create bit.project, main.goose and bit.lock for an executable project.
The default directory is the current one. A new directory needs an existing
parent. Existing files are never overwritten.

  --with-tests          Create an application with logic.goose and a test.
                        Run bit test tests/logic_test.goose to try it.
  --lib                 Create NAME.goose and tests/NAME_test.goose with
                        a manifest and lock. NAME.build must be absent.
                        Run bit test in the directory.
  --name NAME           Library import name (default: directory name).
)";
    if (sunbit_driver && topic == "lock") return
R"(usage: bit lock [--project FILE] [--update PACKAGE]... [--offline]
       bit lock --recover [--project FILE]

Record reachable path packages and exact Git commits in bit.lock.
Matching Git selections in an existing lock are reused.

Options:
  --project FILE        Read this manifest (default ./bit.project).
  --update PACKAGE      Resolve this package's Git ref again. Repeat to update together.
  --recover             Finish recovery of an interrupted add or remove without resolving.
  --offline             Use only cached commits and existing selections.
)";
    if (topic == "fetch") return cat("usage: @cmd@ fetch ", input, R"( [options]

Fetches the packages the program declares from git into the cache, and
compiles nothing. A run or a build fetches what is missing as well.

Options:
)", projectoption, R"(  --offline             Use packages already present in the cache.
  --update              In file mode, fetch packages at a tag or branch again.
)");
    if (topic == "format") return
R"(usage: @cmd@ format [--check] file.goose|dir...
       @cmd@ format [-]

Rewrites each file in the standard layout, in place: indentation, the
spaces between tokens, blank lines and trailing commas, with the types
and =s of a run of declarations lined up in columns. Line breaks stay
where they are. A directory stands for the .goose files under it, less
those in directories whose names start with a dot and in build trees. With
no files, or -, it formats standard input to standard output. A file that
does not parse is left as it is, with its errors.

Options:
  --check               Write nothing: list the files that are not formatted.

Exit status:
  0                     Every file is formatted (or now is).
  1                     --check found a file that is not.
  2                     A file does not parse or cannot be read or written,
                        or an option is wrong.
)";
    if (topic == "lsp") return cat(
R"(usage: @cmd@ lsp [--stdio] [--stdlib dir]
       @cmd@ lsp --probe

Serves an editor over the Language Server Protocol, on stdin and stdout:
diagnostics as files change, hover, go to definition, references and
rename, document and workspace symbols, semantic highlighting, signature
help, completion, inlay hints, folding and selection ranges, code
lenses, and formatting as @cmd@ format does. It analyzes the programs whose entry files the editor configures
(the initializationOptions' entryFiles, with the standard library's
directory as stdlib) and every open file none of them imports; the
initializationOptions' commands are the client's own commands a code lens
may name (goose.run, goose.showInstantiations). It fetches nothing: a
package not fetched is an error at its import, which @cmd@ fetch resolves.

Options:
  --probe               Print the protocol version and exit.
  --stdio               Serve on stdin and stdout, as it does anyway.
  --stdlib dir          The standard library's directory (or GOOSE_STDLIB).
)", sunbit_driver ? "  --vendored            Verify vendor/ per workspace project, or use --vendored=DIR.\n" : "");
    if (topic == "toolchain") return
R"(usage: @cmd@ toolchain [--cc name|path] [--json] [--refresh]

Reports the C compiler a build would use, cmake, git, @home@ and the
modules compiled into @cmd@. Exits with 1 when there is no C compiler.

Options:
  --cc name|path        Look for this C compiler: msvc, clang-cl, clang, gcc,
                        cc or a path (or GOOSE_CC).
  --json                Report as JSON.
  --refresh             Set up Visual Studio's environment again rather than
                        take the one kept from last time.
)";
    if (topic == "version") return
R"(usage: @cmd@ version
       @cmd@ --version

Prints the compiler's version and the runtime's: a hash of the runtime's
text, which the runtime that @cmd@ --emit-runtime writes has to match.
)";
    if (topic == "completion") return
R"(usage: @cmd@ completion bash|zsh|fish|powershell

Prints the script that completes @cmd@'s commands, options and .goose
files in that shell. To have it in every shell:

  bash        @cmd@ completion bash > ~/.local/share/bash-completion/completions/@cmd@
  zsh         @cmd@ completion zsh > "${fpath[1]}/_@cmd@"
  fish        @cmd@ completion fish > ~/.config/fish/completions/@cmd@.fish
  powershell  @cmd@ completion powershell >> $PROFILE

or, for the shell at hand, source <(@cmd@ completion bash) (or zsh).
)";
    if (topic == "c") return cat(
R"(usage: @cmd@ -o out.c file.goose [options]
       @cmd@ --emit-runtime runtime.c
       @cmd@ --<package>-link msvc|cc

Writes the program's C, for a build of your own or a C host. It links with
the runtime that --emit-runtime writes, compiled once with the C compiler
and flags the programs use. @cmd@ build --dry-run prints the commands for
the program at hand.

Options:
  -o out.c              Write the program's C rather than run it.
  --standalone          Write C that holds the whole runtime and builds alone.
  --header out.h        Also write a header for a C host, which supplies main,
                        starts the program through goose_init and may end it
                        through goose_exit.
  --include header.h    Have the C include this header (may be repeated).
  --jit                 Also run the program in this process.
  --emit-runtime out.c  Write the runtime's C.
  --<package>-link msvc|cc
                        Print the response file that links the native part of
                        a package compiled into @cmd@ (--gfx-link cc).
  -O0, -O1, -O2         Inlining level (default -O2; -O0 with -g).
)", DEBUGOPTION, COMPILEOPTIONS);
    if (topic == "internals") return cat(
R"(usage: @cmd@ [options] file.goose

Options for looking into what the compiler does, and for its test suite.

Options:
  --tokens              Print the file's tokens.
  --parse               Stop after parsing.
  --check               Stop after typechecking, as @cmd@ check does.
  --dump                Print the parsed program back as source.
  --dump-docs           Print the documentation comments of the program's
                        declarations, fields and variants.
  --dump-file out       Write that dump to a file, and go on.
  --roundtrip           Check that the dump parses and dumps back to itself.
  --multi-test file...  Compile each file as a run of its own would, ending what
                        each printed with a line on stdout and on stderr:
                        `)", MULTIMARK, R"( <code> <file>`.
                        A % in -o stands for each file's name.
  --bce-test            Verify the `// bce:elide` and `// bce:keep` annotations.
  --unsafe-no-rf-check  Leave out the checks after calls that a `return ...
                        from` can pass through: unsound, for pricing them only.
  --no-copy-elision     Copy every argument and result of a fixed struct over
                        256 bytes, which the C otherwise often shares: a
                        reference the same program must print the same with.
  --gen-runtime-header  Regenerate src/runtime_inline.h from src/runtime/.

@cmd@ format --verify file.goose|dir... formats each file in memory and
writes nothing: it checks the result as a format does, and that formatting
it again changes nothing, and skips a file that does not parse.
)");
    return "";
}

// Expand only the placeholders in compiler-owned help and shell templates.
static string DriverText(string text) {
    auto substitute = [&](string_view key, string_view value) {
        size_t pos = 0;
        while ((pos = text.find(key, pos)) != string::npos) {
            text.replace(pos, key.size(), value);
            pos += value.size();
        }
    };
    substitute("@cmd@", DriverName());
    substitute("@projectcommands@", sunbit_driver ? "  init       Create an executable or library project.\n"
                                                 "  lock       Record exact project dependencies in bit.lock.\n"
                                                  "  dev        Run, check or test the project after edits.\n"
                                                  "  test       Run the project tests.\n"
                                                  "  debug      Observe one test at a source breakpoint.\n"
                                                  "  deps       Inspect the locked dependency graph.\n"
                                                  "  doc        Query declarations, signatures and examples.\n"
                                                  "  vendor     Export verified dependency sources.\n"
                                                  "  add        Declare a project or test dependency.\n"
                                                  "  remove     Remove an unused dependency.\n"
                                                  "  upgrade    Preview and verify a dependency update.\n"
                                                  "  cache      Show or set the shared cache directory.\n"
                                                  "  registry   Manage user Git mirror settings.\n"
                                                  "  search     Find packages in one Git index.\n"
                                                  "  info       Inspect a package's releases and sources.\n"
                                                  "  publish    Prepare a signed Git release proposal.\n"
                                                  "  yank       Prepare a signed withdrawal proposal.\n" : "");
    substitute("@cacheenv@", sunbit_driver ? "  SUNBIT_CACHE_DIR  Override the saved cache directory with an absolute path.\n" : "");
    substitute("@home@", HomeVariable());
    substitute("@dir@", HomeDirectoryName());
    substitute("@language@", sunbit_driver ? BitLanguage : "Goose");
    return text;
}

string HelpText(const string &topic) { return DriverText(HelpTemplate(topic)); }

// The diagnostics as `--diagnostics json` prints them: an array with one
// object per error or warning, holding its severity, its message, where it
// is (the file as the compiler names it, its 1-based line and byte column,
// and one past its last byte as endLine and endCol, each left out where
// unknown), the related lines after the message the same way, and the text
// the terminal would have shown.
string DiagnosticsJson(const vector<Diagnostic> &diags, const Ast *ast, const string &input = "") {
    string s = "[";
    auto where = [&](const DiagLoc &w, const string &fallback) {
        const string *file = &fallback;
        if (ast && w.fileidx >= 0 && w.fileidx < (int)ast->sources.size())
            file = &ast->sources[w.fileidx].first;
        if (file->empty()) return;
        s += ", \"file\": ";
        JsonQuote(s, *file);
        if (w.line > 0) Append(s, ", \"line\": ", w.line);
        if (w.col > 0) Append(s, ", \"col\": ", w.col);
        if (w.endline > 0) Append(s, ", \"endLine\": ", w.endline, ", \"endCol\": ", w.endcol);
    };
    for (size_t i = 0; i < diags.size(); i++) {
        auto &d = diags[i];
        Append(s, i ? ",\n  {" : "\n  {", "\"severity\": \"", d.warning ? "warning" : "error",
               "\", \"message\": ");
        JsonQuote(s, d.message);
        where(d.where, d.externalfile.empty() ? input : d.externalfile);
        if (!d.related.empty()) {
            s += ", \"related\": [";
            for (size_t j = 0; j < d.related.size(); j++) {
                Append(s, j ? ", {" : "{", "\"message\": ");
                JsonQuote(s, d.related[j].message);
                where(d.related[j].where, input);
                s += "}";
            }
            s += "]";
        }
        s += ", \"text\": ";
        JsonQuote(s, d.text);
        s += "}";
    }
    s += diags.empty() ? "]\n" : "\n]\n";
    return s;
}

// A size with an optional K, M, G or T suffix (--stack-reserve).
bool ParseSize(string s, uint64_t &out) {
    if (!s.empty() && toupper((unsigned char)s.back()) == 'B') s.pop_back();
    if (s.empty()) return false;
    uint64_t mult = 1;
    switch (toupper((unsigned char)s.back())) {
        case 'K': mult = 1ull << 10; s.pop_back(); break;
        case 'M': mult = 1ull << 20; s.pop_back(); break;
        case 'G': mult = 1ull << 30; s.pop_back(); break;
        case 'T': mult = 1ull << 40; s.pop_back(); break;
    }
    if (s.empty() || s.size() > 18 || s.find_first_not_of("0123456789") != string::npos)
        return false;
    auto n = strtoull(s.c_str(), nullptr, 10);
    if (n > UINT64_MAX / mult) return false;
    out = n * mult;
    return true;
}

// The value of a runtime configuration macro as runtime.h spells its
// defaults and a -D may: an integer with C suffixes, or `(N << M)`.
bool ParseConfigValue(string s, uint64_t &out) {
    auto strip = [](string &t) {
        while (!t.empty() && isspace((unsigned char)t.back())) t.pop_back();
        size_t i = 0;
        while (i < t.size() && isspace((unsigned char)t[i])) i++;
        t.erase(0, i);
    };
    strip(s);
    while (s.size() >= 2 && s.front() == '(' && s.back() == ')') {
        s = s.substr(1, s.size() - 2);
        strip(s);
    }
    auto num = [&](string t, uint64_t &v) {
        strip(t);
        while (!t.empty() && (tolower((unsigned char)t.back()) == 'u' ||
                              tolower((unsigned char)t.back()) == 'l'))
            t.pop_back();
        if (t.empty() || t.size() > 19 || t.find_first_not_of("0123456789") != string::npos)
            return false;
        v = strtoull(t.c_str(), nullptr, 10);
        return true;
    };
    if (auto sh = s.find("<<"); sh != string::npos) {
        uint64_t a, b;
        if (!num(s.substr(0, sh), a) || !num(s.substr(sh + 2), b) || b > 63) return false;
        out = a << b;
        return true;
    }
    return num(s, out);
}

// The data stack configuration the generated program compiles with, for
// the --stacks report: the runtime's defaults (runtime.h), then the -D
// given, --stack-reserve's among them. A -D the compiler cannot read keeps
// the default in the report; the C compiler sees it either way.
CodeGen::StackConfig StackConfigOf(const vector<string> &cdefines) {
    string_view runtime;
    for (auto &rf : runtime_files)
        if (string_view(rf.name) == "runtime.h") runtime = rf.text;
    auto value = [&](const char *name, uint64_t &out) {
        auto key = cat("#define ", name, " ");
        if (auto at = runtime.find(key); at != string_view::npos) {
            auto line = runtime.substr(at + key.size());
            line = line.substr(0, line.find('\n'));
            if (auto c = line.find("/*"); c != string_view::npos) line = line.substr(0, c);
            ParseConfigValue(string(line), out);
        }
        for (auto &d : cdefines) {
            auto eq = d.find('=');
            if (d.substr(0, eq) == name)
                ParseConfigValue(eq == string::npos ? string("1") : d.substr(eq + 1), out);
        }
    };
    CodeGen::StackConfig cfg { 0, 0, 0, 0 };
    uint64_t maxstacks = 0;
    value("GS_STACK_RESERVE", cfg.reserve);
    value("GS_STACK_GAP", cfg.gap);
    value("GS_STACK_BUDGET", cfg.budget);
    value("GS_MAX_STACKS", maxstacks);
    cfg.maxstacks = (int64_t)maxstacks;
    return cfg;
}

// The commands, in the order the help lists them.
static vector<string> DriverVerbs() {
    vector<string> verbs { "run", "build", "check", "fetch" };
    if (sunbit_driver) verbs.insert(verbs.end(), { "init", "lock", "dev", "test", "debug", "deps", "doc", "vendor", "upgrade",
                                                 "add", "remove", "cache", "registry", "search", "info", "publish", "yank" });
    verbs.insert(verbs.end(), { "format", "toolchain", "version", "lsp", "completion", "help" });
    return verbs;
}

// The edit distance between two words, for the command a mistyped one meant.
static size_t EditDistance(string_view a, string_view b) {
    vector<size_t> row(b.size() + 1);
    for (size_t j = 0; j <= b.size(); j++) row[j] = j;
    for (size_t i = 1; i <= a.size(); i++) {
        auto diag = row[0];
        row[0] = i;
        for (size_t j = 1; j <= b.size(); j++) {
            auto up = row[j];
            row[j] = min({ row[j] + 1, row[j - 1] + 1, diag + (a[i - 1] != b[j - 1]) });
            diag = up;
        }
    }
    return row[b.size()];
}

// The options a command's help names, for the completion scripts: the
// first word of each spelling on the lines that start with an option.
static vector<string> HelpOptions(const string &topic) {
    vector<string> opts;
    auto text = HelpText(topic);
    for (size_t pos = 0; pos < text.size();) {
        auto e = text.find('\n', pos);
        if (e == string::npos) e = text.size();
        auto line = string_view(text).substr(pos, e - pos);
        pos = e + 1;
        if (line.substr(0, 3) != "  -") continue;
        auto head = line.substr(2, line.find("  ", 2) - 2);
        for (size_t p = 0; p < head.size();) {
            auto comma = head.find(", ", p);
            auto spelling = head.substr(p, comma == string_view::npos ? string_view::npos : comma - p);
            auto word = string(spelling.substr(0, spelling.find(' ')));
            if (word != "--" && word.size() > 1 && find(opts.begin(), opts.end(), word) == opts.end())
                opts.push_back(word);
            if (comma == string_view::npos) break;
            p = comma + 2;
        }
    }
    return opts;
}

// What `goose completion <shell>` prints: completion of the commands, each
// command's options as its help names them, the help's topics, and .goose
// files and directories. "" for a shell it does not know.
static string CompletionScript(const string &shell) {
    auto verbs = DriverVerbs();
    vector<string> topics = verbs;
    topics.push_back("c");
    topics.push_back("internals");
    const vector<string> shells = { "bash", "zsh", "fish", "powershell" };
    // Each command's one-line summary, from the overview.
    map<string, string> summary;
    auto overview = HelpText("");
    for (auto &v : verbs) {
        auto at = overview.find(cat("\n  ", v, " "));
        if (at == string::npos) continue;
        auto start = overview.find_first_not_of(' ', at + 3 + v.size());
        auto end = overview.find('\n', start);
        summary[v] = overview.substr(start, end - start);
        // The lines it wraps onto, indented under it.
        while (overview.compare(end, 6, "\n     ") == 0) {
            auto next = overview.find_first_not_of(' ', end + 1);
            end = overview.find('\n', next);
            Append(summary[v], " ", overview.substr(next, end - next));
        }
    }
    // The options of the commands that take some; a file alone is a run.
    vector<pair<string, vector<string>>> optsof;
    for (auto &v : verbs)
        if (v != "help" && v != "completion" && v != "version") optsof.push_back({ v, HelpOptions(v) });
    auto words = [](const vector<string> &ws) {
        string s;
        for (auto &w : ws) Append(s, s.empty() ? "" : " ", w);
        return DriverText(s);
    };
    auto runopts = words(HelpOptions("run"));
    string s;
    if (shell == "bash") {
        Append(s, "# @cmd@ completion bash: source this, or install it as\n"
                  "# ~/.local/share/bash-completion/completions/@cmd@\n"
                  "_@cmd@() {\n"
                  "    local cur=${COMP_WORDS[COMP_CWORD]} verb= i opts\n"
                  "    for ((i = 1; i < COMP_CWORD; i++)); do\n"
                  "        case ${COMP_WORDS[i]} in -*) ;; *) verb=${COMP_WORDS[i]}; break ;; esac\n"
                  "    done\n"
                  "    case $verb in\n");
        for (auto &[v, opts] : optsof) if (v != "registry") Append(s, "        ", v, ") opts=\"", words(opts), "\" ;;\n");
        if (sunbit_driver) Append(s, R"completion(        registry)
        opts="--kind --from --to --allow-origin"
        if (( COMP_CWORD == 2 )); then opts=mirror
        elif (( COMP_CWORD == 3 )); then opts="set list remove"
        elif [[ ${COMP_WORDS[COMP_CWORD-1]} == --kind ]]; then opts="index source"
        elif [[ ${COMP_WORDS[3]} == list ]]; then opts=--json
        elif [[ ${COMP_WORDS[3]} == remove ]]; then opts="--kind --from"
        fi
        COMPREPLY=($(compgen -W "$opts" -- "$cur"))
        return
        ;;
)completion");
        Append(s, "        help) COMPREPLY=($(compgen -W \"", words(topics), "\" -- \"$cur\")); return ;;\n"
                  "        completion) COMPREPLY=($(compgen -W \"", words(shells), "\" -- \"$cur\")); return ;;\n"
                  "        version) return ;;\n"
                  "        *) opts=\"", runopts, " --help --version\" ;;\n"
                  "    esac\n"
                  "    if [[ $cur == -* ]]; then COMPREPLY=($(compgen -W \"$opts\" -- \"$cur\")); return; fi\n"
                  "    COMPREPLY=()\n"
                  "    [[ -z $verb ]] && COMPREPLY=($(compgen -W \"", words(verbs), "\" -- \"$cur\"))\n"
                  "    COMPREPLY+=($(compgen -f -X '!*.goose' -- \"$cur\") $(compgen -d -- \"$cur\"))\n"
                  "}\n"
                  "complete -o filenames -F _@cmd@ @cmd@\n");
    } else if (shell == "zsh") {
        Append(s, "#compdef @cmd@\n"
                  "# @cmd@ completion zsh: source this, or install it as _@cmd@ in a\n"
                  "# directory on $fpath\n"
                  "_@cmd@() {\n"
                  "    local verb word\n"
                  "    for word in ${words[2,CURRENT-1]}; do\n"
                  "        [[ $word == -* ]] || { verb=$word; break }\n"
                  "    done\n"
                  "    local -a opts\n"
                  "    case $verb in\n");
        for (auto &[v, opts] : optsof) if (v != "registry") Append(s, "        ", v, ") opts=(", words(opts), ") ;;\n");
        if (sunbit_driver) Append(s, R"completion(        registry)
        if (( CURRENT == 3 )); then compadd -- mirror
        elif (( CURRENT == 4 )); then compadd -- set list remove
        elif [[ $words[CURRENT-1] == --kind ]]; then compadd -- index source
        elif [[ $words[4] == list ]]; then compadd -- --json
        elif [[ $words[4] == remove ]]; then compadd -- --kind --from
        else compadd -- --kind --from --to --allow-origin
        fi
        return
        ;;
)completion");
        Append(s, "        help) compadd -- ", words(topics), "; return ;;\n"
                  "        completion) compadd -- ", words(shells), "; return ;;\n"
                  "        version) return ;;\n"
                  "        *) opts=(", runopts, " --help --version) ;;\n"
                  "    esac\n"
                  "    if [[ $PREFIX == -* ]]; then compadd -- $opts; return; fi\n"
                  "    if [[ -z $verb ]]; then\n"
                  "        local -a commands\n"
                  "        commands=(\n");
        for (auto &v : verbs) {
            string d;
            for (auto c : summary[v]) { if (c == '\'') d += "'\\''"; else if (c == ':') d += "\\:"; else d += c; }
            Append(s, "            '", v, ":", d, "'\n");
        }
        Append(s, "        )\n"
                  "        _describe command commands\n"
                  "    fi\n"
                  "    _files -g '*.goose'\n"
                  "}\n"
                  "if [[ $zsh_eval_context[-1] == loadautofunc ]]; then _@cmd@ \"$@\"; else compdef _@cmd@ @cmd@; fi\n");
    } else if (shell == "fish") {
        auto quote = [](const string &t) {
            string q = "'";
            for (auto c : t) { if (c == '\'' || c == '\\') q += '\\'; q += c; }
            return q + "'";
        };
        Append(s, "# @cmd@ completion fish: install it as ~/.config/fish/completions/@cmd@.fish\n"
                  "complete -c @cmd@ -f\n");
        for (auto &v : verbs)
            Append(s, "complete -c @cmd@ -n __fish_use_subcommand -a ", v, " -d ", quote(summary[v]), "\n");
        auto flag = [&](const string &cond, const string &o) {
            Append(s, "complete -c @cmd@ -n ", quote(cond), " ");
            if (o.rfind("--", 0) == 0) Append(s, "-l ", o.substr(2));
            else if (o.size() == 2) Append(s, "-s ", o.substr(1));
            else Append(s, "-o ", o.substr(1));
            s += "\n";
        };
        for (auto &[v, opts] : optsof)
            for (auto &o : opts) flag(cat("__fish_seen_subcommand_from ", v), o);
        if (sunbit_driver) Append(s,
            "complete -c bit -n '__fish_seen_subcommand_from registry; and not __fish_seen_subcommand_from mirror' -a mirror\n"
            "complete -c bit -n '__fish_seen_subcommand_from registry; and __fish_seen_subcommand_from mirror; and not __fish_seen_subcommand_from set list remove' -a 'set list remove'\n"
            "complete -c bit -n '__fish_seen_subcommand_from registry' -l kind -r -a 'index source'\n");
        string verbset;
        for (auto &v : verbs) Append(verbset, " ", v);
        for (auto &o : HelpOptions("run")) flag(cat("not __fish_seen_subcommand_from", verbset), o);
        Append(s, "complete -c @cmd@ -n '__fish_seen_subcommand_from help' -a ", quote(words(topics)), "\n"
                  "complete -c @cmd@ -n '__fish_seen_subcommand_from completion' -a ", quote(words(shells)), "\n"
                  "complete -c @cmd@ -n 'not __fish_seen_subcommand_from help completion version toolchain lsp' "
                  "-a '(__fish_complete_suffix .goose)'\n");
    } else if (shell == "powershell") {
        auto list = [](const vector<string> &ws) {
            string l = "@(";
            for (size_t i = 0; i < ws.size(); i++) Append(l, i ? ", " : "", "'", ws[i], "'");
            return l + ")";
        };
        Append(s, "# @cmd@ completion powershell: add this to $PROFILE\n"
                  "Register-ArgumentCompleter -Native -CommandName @cmd@, @cmd@.exe -ScriptBlock {\n"
                  "    param($wordToComplete, $commandAst, $cursorPosition)\n"
                  "    $words = @($commandAst.CommandElements | Select-Object -Skip 1 | ForEach-Object { $_.ToString() })\n"
                  "    if ($wordToComplete -and $words.Count -gt 0) { $words = @($words | Select-Object -First ($words.Count - 1)) }\n"
                  "    $verb = $words | Where-Object { $_ -notlike '-*' } | Select-Object -First 1\n"
                  "    $opts = switch ($verb) {\n");
        for (auto &[v, opts] : optsof) Append(s, "        '", v, "' { ", list(opts), " }\n");
        auto runlist = HelpOptions("run");
        runlist.push_back("--help");
        runlist.push_back("--version");
        Append(s, "        default { ", list(runlist), " }\n"
                  "    }\n"
                  "    $candidates = if ($verb -eq 'help') { ", list(topics), " }\n"
                  "        elseif ($verb -eq 'completion') { ", list(shells), " }\n"
                  "        elseif ($verb -eq 'version') { @() }\n");
        if (sunbit_driver) Append(s,
                  "        elseif ($verb -eq 'registry' -and $words.Count -eq 1) { 'mirror' }\n"
                  "        elseif ($verb -eq 'registry' -and $words.Count -eq 2) { @('set','list','remove') }\n"
                  "        elseif ($verb -eq 'registry' -and $words[-1] -eq '--kind') { @('index','source') }\n");
        Append(s,
                  "        elseif ($wordToComplete -like '-*') { $opts }\n"
                  "        else {\n"
                  "            $dir = Split-Path $wordToComplete\n"
                  "            $files = @(Get-ChildItem -Path \"$wordToComplete*\" -ErrorAction SilentlyContinue |\n"
                  "                Where-Object { $_.PSIsContainer -or $_.Extension -eq '.goose' } |\n"
                  "                ForEach-Object { if ($dir) { Join-Path $dir $_.Name } else { $_.Name } })\n"
                  "            if ($verb) { $files } else { ", list(verbs), " + $files }\n"
                  "        }\n"
                  "    $candidates | Where-Object { $_ -like \"$wordToComplete*\" } | ForEach-Object {\n"
                  "        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)\n"
                  "    }\n"
                  "}\n");
    }
    return DriverText(s);
}

// What `goose help --man` prints: the help of every command and topic as a
// man page, each kept as the terminal shows it.
static string ManPage() {
    auto roff = [](const string &text) {
        string s = ".nf\n";
        for (size_t pos = 0; pos < text.size();) {
            auto e = text.find('\n', pos);
            if (e == string::npos) e = text.size();
            auto line = string_view(text).substr(pos, e - pos);
            pos = e + 1;
            if (!line.empty() && (line[0] == '.' || line[0] == '\'')) s += "\\&";
            for (size_t i = 0; i < line.size(); i++) {
                auto c = line[i];
                if (c == '\\') s += "\\e";
                else if (c == '-') s += "\\-";
                else s += c;
                // troff takes `.`, `!` or `?` (past any closing `)]"'*`) followed by
                // spaces mid-line as the end of a sentence, and groff 1.25's -w style
                // warns about it, e.g. at "args...  What". `\&` keeps it a plain
                // character and prints nothing.
                if (c == '.' || c == '!' || c == '?') {
                    auto j = line.find_first_not_of(")]\"'*", i + 1);
                    if (j != string_view::npos && line[j] == ' ') s += "\\&";
                }
            }
            s += '\n';
        }
        return s + ".fi\n";
    };
    auto overview = HelpText("");
    auto body = overview.substr(overview.find("\n\n") + 2);
    string s;
    Append(s, ".TH ", sunbit_driver ? "BIT" : "GOOSE", " 1 \"\" \"", DriverName(), " ",
           sunbit_driver ? SunbitVersion() : CompilerVersion(), "\" \"",
           DriverText("@language@ Manual\"\n.SH NAME\n@cmd@ \\- the @language@ compiler, "
                      "its build tool and its language server\n.SH SYNOPSIS\n"),
           roff(overview.substr(0, overview.find("\n\n"))),
              ".SH DESCRIPTION\n", roff(body), ".SH COMMANDS\n");
    for (auto &v : DriverVerbs()) {
        if (string_view(v) == "help") continue;
        Append(s, ".SS ", v, "\n", roff(HelpText(v)));
    }
    Append(s, ".SH WRITING THE C\n", roff(HelpText("c")),
              ".SH INTERNALS\n", roff(HelpText("internals")));
    return s;
}

static int RunInit(int argc, char **argv);

static int InitProject(int argc, char **argv) {
    auto usage = [] {
        fputs("usage: bit init [DIRECTORY]\n"
              "       bit init --with-tests [DIRECTORY]\n"
              "       bit init --lib [--name NAME] [DIRECTORY]\n", stderr);
        return 1;
    };
    enum class Kind { App, TestedApp, Library };
    auto kind = Kind::App;
    string target, name;
    for (int i = 0; i < argc; ++i) {
        string_view arg = argv[i];
        if (arg == "--lib" && kind == Kind::App) kind = Kind::Library;
        else if (arg == "--with-tests" && kind == Kind::App) kind = Kind::TestedApp;
        else if (arg == "--name" && name.empty()) {
            if (++i == argc || !argv[i][0] || argv[i][0] == '-') return usage();
            name = argv[i];
        } else if (target.empty() && !arg.empty() && arg.front() != '-') target = arg;
        else return usage();
    }
    const bool library = kind == Kind::Library;
    if (!library && !name.empty()) return usage();
    if (target.empty()) target = ".";
    filesystem::path dir(u8string(target.begin(), target.end()));
    vector<filesystem::path> created;
    created.reserve(7);  // Five files and up to two directories.
    string failure;
    try {
        // Keep generated project names portable, including the spelling
        // supplied before resolving any symlinks.
        if (dir.generic_u8string().find(u8'\\') != u8string::npos)
            throw CompileError { "project path contains a literal backslash" };
        if (filesystem::create_directory(dir)) created.push_back(dir);
        auto root = filesystem::canonical(dir);
        // --project normalizes ".." before following links. If that would
        // select a different directory, do not initialize either project.
        auto absolute = filesystem::absolute(dir);
        auto normalized = absolute.lexically_normal();
        error_code ec;
        if (absolute != normalized && !filesystem::equivalent(root, normalized, ec))
            throw CompileError { "ambiguous directory for --project: use the resolved path without '..'" };
        // Apply the same initialization rule to the resolved target.
        if (root.generic_u8string().find(u8'\\') != u8string::npos)
            throw CompileError { "project path contains a literal backslash" };
        auto basename = root.filename().u8string();
        ProjectLock lock;
        lock.name = name.empty() ? string(basename.begin(), basename.end()) : name;
        if (library) {
            auto lower = lock.name;
            for (auto &c : lower) if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
            if (!ProjectImportName(lock.name) || lower == "main" || WindowsDeviceStem(lower))
                throw CompileError { cat("invalid library name '", lock.name,
                                         "': use --name with a portable import identifier other than main") };
        } else if (lock.name.empty()) lock.name = "app";
        lock.entry = library ? lock.name + ".goose" : "main.goose";
        auto unused = [&](const string &filename) {
            if (filesystem::exists(filesystem::symlink_status(dir / filename)))
                throw CompileError { cat(filename, " already exists") };
        };
        unused(lock.entry);
        unused("bit.lock");
        unused("bit.project");
        // Readers refuse an unfinished dependency edit even in a directory
        // where the previous manifest and lock have been removed.
        unused(ProjectEditJournal("bit.project"));
        string test;
        if (kind != Kind::App) {
            auto tests = filesystem::symlink_status(dir / "tests");
            if (filesystem::exists(tests) && !filesystem::is_directory(tests))
                throw CompileError { "expected a tests directory" };
            // Never pick up an existing native sidecar for the sample.
            if (library) {
                unused(lock.name + ".build");
                test = cat("tests/", lock.name, "_test.goose");
            } else {
                unused("main.build");
                unused("logic.goose");
                unused("logic.build");
                unused("tests/logic_test.build");
                test = "tests/logic_test.goose";
            }
            unused(test);
        }
        string manifest = "format = 1;\nname = ";
        EscapeString(manifest, lock.name, '"');
        Append(manifest, ";\nentry = \"", lock.entry, "\";\n");

        auto write_new = [&](const string &filename, string_view contents) {
            auto path = dir / filename;
#ifdef _WIN32
            FILE *f = _wfopen(path.c_str(), L"wbx");
#else
            FILE *f = fopen(path.c_str(), "wbx");
#endif
            if (!f) throw CompileError { cat("cannot create ", filename, ": ", strerror(errno)) };
            created.push_back(std::move(path));
            bool written = contents.empty() || fwrite(contents.data(), 1, contents.size(), f) == contents.size();
            if (fclose(f) != 0 || !written) throw CompileError { cat("could not write ", filename) };
        };
        // A library named logic claims this same module before bit.lock.
        // Keep that order in both modes so concurrent writers can't each
        // hold a file the other one needs.
        if (kind == Kind::TestedApp)
            write_new("logic.goose", "namespace logic;\n\n"
                                     "fn add(a: i64, b: i64) -> i64 {\n    return a + b;\n}\n");
        if (library)
            write_new(lock.entry, cat("namespace ", lock.name, ";\n\n"
                                      "// Returns the sample answer.\n"
                                      "// ```sunbit\n"
                                      "// import ", lock.name, ";\n"
                                      "// fn main() { print(", lock.name, "::answer()); }\n"
                                      "// ```\n"
                                      "fn answer() -> i64 {\n    return 42;\n}\n"));
        else if (kind == Kind::TestedApp)
            write_new(lock.entry, "import logic;\n\nfn main() {\n    print(logic::add(19, 23));\n}\n");
        else
            write_new(lock.entry, cat("fn main() {\n    print(\"Hello, ", BitLanguage, "!\");\n}\n"));
        // Claim the shared lock before creating the test directory. Publish
        // the manifest last so project commands see a complete project.
        write_new("bit.lock", lock.Encode());
        if (!test.empty()) {
            auto tests = dir / "tests";
            if (filesystem::create_directory(tests)) created.push_back(std::move(tests));
            else if (!filesystem::is_directory(filesystem::symlink_status(tests)))
                throw CompileError { "expected a tests directory" };
            if (library)
                write_new(test, cat("import ", lock.name, ";\n\nfn main() {\n    assert(", lock.name, "::answer() == 42);\n}\n"));
            else
                write_new(test, "import logic;\n\nfn main() {\n"
                                "    assert(logic::add(19, 23) == 42);\n"
                                "    assert(logic::add(2, 3) == 5);\n}\n");
        }
        write_new("bit.project", manifest);
        return 0;
    } catch (const CompileError &e) {
        failure = e.msg;
    } catch (const filesystem::filesystem_error &e) {
        failure = e.what();
    }
    // Diagnostics can block on a full pipe. Finish rollback before writing
    // anything, even when a cleanup step itself reports an error.
    for (auto it = created.rbegin(); it != created.rend(); ++it) {
        error_code ec;
        filesystem::remove(*it, ec);
        if (ec) Append(failure, "\nbit init: cleanup failed: ", ec.message());
    }
    fprintf(stderr, "bit init: %s\n", failure.c_str());
    return 1;
}

static int CompileCommand(const string &exe, const string &driver, string verb, int argc,
                          char **argv, int firstarg, string testentry, DebugArtifacts *artifacts);

int Main(int argc, char **argv) {
    sunbit_driver = LowerNoExe(BaseName(argv[0])) == "bit";
    auto exe = ExePath(argv[0]);
    // The verb forms, `goose run|build|check|fetch|format|toolchain|version|help ...`.
    // A first argument that is none of them is read as an option or a file,
    // as it always was, so `goose foo.goose` is `goose run foo.goose`.
    string verb;
    auto firstarg = 1;
    if (argc > 1) {
        string v = argv[1];
        for (auto &known : DriverVerbs())
            if (v == known) {
                verb = v;
                firstarg = 2;
            }
    }
    // Errors and warnings in color on a terminal (--color changes it).
    stderrcolor = StderrColor(false);
    // A malformed JSON request must never turn into a successful help
    // page. Accept the normal help forms only when used on their own.
    auto entry = sunbit_driver && argc >= 2 ? string_view(argv[1]) : string_view{};
    if (verb == "debug" || entry == "--sunbit-debug-dap" || entry == "--sunbit-debug-mi" ||
        entry == "--sunbit-debug-artifacts") {
        if (verb == "debug" && argc == 3 && (string_view(argv[2]) == "--help" || string_view(argv[2]) == "-h")) {
            fputs(HelpText(verb).c_str(), stdout);
            return 0;
        }
        auto backend = HostDebugger();
        if (entry == "--sunbit-debug-dap") backend = DebugBackend::Dap;
        if (entry == "--sunbit-debug-mi") backend = DebugBackend::Mi;
        return RunProjectDebug(vector<string>(argv + 2, argv + argc), [&](DebugArtifacts &build) {
            return CompileCommand(exe, {}, "build", 0, nullptr, 0, {}, &build);
        }, backend, entry == "--sunbit-debug-artifacts" ? ProbeDebugArtifacts : nullptr);
    }
    // --help anywhere before a `--` is the help on the command given, or on
    // all of them when none is; --version likewise prints the version.
    for (int i = firstarg; i < argc; i++) {
        string arg = argv[i];
        if (arg == "--") break;
        if (arg == "--help" || arg == "-h") {
            fputs(HelpText(verb).c_str(), stdout);
            return 0;
        }
        if (arg == "--version" && (verb.empty() || verb == "version")) verb = "version";
    }
    // A first word that is no command, no option and no file is a command
    // mistyped, not a program: `goose biuld x.goose`.
    if (verb.empty() && argc > 1 && argv[1][0] != '-') {
        string v = argv[1];
        if (v.find_first_of("/\\.") == string::npos && !PathExists(v)) {
            string near;
            for (auto &known : DriverVerbs())
                if (EditDistance(v, known) <= 2 && near.empty()) near = known;
            fprintf(stderr, "%s: unknown command %s%s (%s help lists the commands)\n", DriverName(), v.c_str(),
                    near.empty() ? "" : cat(": did you mean ", near, "?").c_str(), DriverName());
            return 1;
        }
    }
    if (verb == "completion") {
        auto shell = argc > 2 ? string(argv[2]) : string();
        auto script = CompletionScript(shell);
        if (script.empty() || argc > 3) {
            fprintf(stderr, "%s completion takes bash, zsh, fish or powershell%s\n", DriverName(),
                    shell.empty() ? "" : cat(", not ", shell).c_str());
            return 1;
        }
        fputs(script.c_str(), stdout);
        return 0;
    }
    if (verb == "help") {
        auto topic = argc > 2 ? string(argv[2]) : string();
        if (topic == "--man") {
            fputs(ManPage().c_str(), stdout);
            return 0;
        }
        auto help = HelpText(topic);
        if (help.empty()) {
            fprintf(stderr, "no help on %s: %s help lists the commands\n", topic.c_str(), DriverName());
            return 1;
        }
        fputs(help.c_str(), stdout);
        return 0;
    }
    if (verb == "version") {
        if (sunbit_driver)
            printf("%s %s (Goose baseline %s, build %s, runtime %s)\n",
                   BitLanguage, SunbitVersion(), GooseBaseline(), CompilerVersion(), RuntimeVersion().c_str());
        else
            printf("goose %s (runtime %s)\n", CompilerVersion(), RuntimeVersion().c_str());
        return 0;
    }
    if (verb == "search" || verb == "info")
        return RunRegistryQuery(verb, vector<string>(argv + firstarg, argv + argc));
    if (verb == "publish" || verb == "yank")
        return RunProposal(exe, verb, vector<string>(argv + firstarg, argv + argc));
    if (verb == "registry") return RunRegistry(vector<string>(argv + firstarg, argv + argc));
    if (verb == "cache") return RunCache(vector<string>(argv + firstarg, argv + argc));
    if (verb == "vendor") return RunProjectVendor(exe, vector<string>(argv + firstarg, argv + argc));
    if (verb == "deps") return RunProjectDeps(vector<string>(argv + firstarg, argv + argc));
    if (verb == "doc") return RunProjectDoc(exe, vector<string>(argv + firstarg, argv + argc));
    if (verb == "add" || verb == "remove")
        return RunProjectEdit(exe, verb, vector<string>(argv + firstarg, argv + argc));
    string driver;
    if (verb == "test" || verb == "upgrade" || verb == "dev") {
        // A bit symlink may resolve to goose; keep the name that selects the Sunbit driver.
        driver = LowerNoExe(BaseName(exe)) == "bit" ? exe : FindOnPath(argv[0]);
        if (driver.empty()) { fprintf(stderr, "bit %s: cannot locate bit executable\n", verb.c_str()); return 1; }
        driver = AbsolutePath(driver);
        if (verb == "upgrade") return RunProjectUpgrade(driver, vector<string>(argv + firstarg, argv + argc));
        if (verb == "test") return RunProjectTests(driver, vector<string>(argv + firstarg, argv + argc));
    }
    // Private worker invocation so that a JIT assertion or exit ends only one test.
    string testentry;
    if (sunbit_driver && argc >= 3 && (string_view(argv[1]) == "--sunbit-test-jit" ||
                                       string_view(argv[1]) == "--sunbit-test-native")) {
        testentry = argv[2];
        if (!ProjectTestName(testentry)) { fputs("invalid test entry name\n", stderr); return 1; }
        firstarg = 3;
        verb = string_view(argv[1]) == "--sunbit-test-native" ? "build" : "run";
    }
    if (verb == "init") return RunInit(argc - firstarg, argv + firstarg);
    if (verb == "lsp") return RunLsp(exe, vector<string>(argv + firstarg, argv + argc));
    if (verb == "format") return RunFormat(vector<string>(argv + firstarg, argv + argc));
    return CompileCommand(exe, driver, verb, argc, argv, firstarg, testentry, nullptr);
}

static int CompileCommand(const string &exe, const string &driver, string verb, int argc,
                          char **argv, int firstarg, string testentry, DebugArtifacts *artifacts) {
    string outname, headername, stdlibdir, shaderfile, shadersource, dumpfile, projectpath, vendored;
    ProjectWatch watch;
    const bool watching = verb == "dev";
    if (watching) verb = "check";
    bool projectcommand = sunbit_driver && (verb == "check" || verb == "build" || verb == "run" ||
                                            verb == "lock" || verb == "fetch");
    bool locked = false, recover = false;
    auto dump = false, dumpdocs = false, tokens = false, parseonly = false, specs = false;
    auto nocgen = false;
    auto roundtrip = false, multitest = false;
    auto nobce = false, bcetest = false, bcelines = false, norfcheck = false;
    auto noelide = false;
    auto stacks = false;
    auto stats = false;
    auto forcejit = false, standalone = false, shared = false;
    auto profile = BuildProfile::Default;
    auto json = false, refresh = false, debug = false, verbose = false, dryrun = false;
    auto debuginfo = false;   // -g: --debug, and the C built for stepping the Goose source.
    auto jsondiag = false;
    string ccrequest;
    // The inlining at its highest: what a run or build defaults to
    // (DEFAULTOPTLEVEL, optimize.h). The C compiler optimizes whatever the
    // level, unless --debug or --profile dev-fast (Builder::CFlags).
    // -g keeps every function as a frame of its own: no inlining,
    // unless an -O asks for it.
    auto optlevel = -1;
    vector<string> cdefines, progargs, includenames, files;
    set<string> lockupdates, watchoptions;
    for (int i = firstarg; i < argc; i++) {
        string arg = argv[i];
        if (watching) {
            if (watch.mode == ProjectWatch::Test && !arg.starts_with("-")) {
                if (!AddProjectTest(arg, watch.inputs.selected_tests, "bit dev")) return 1;
                continue;
            }
            bool mode = arg == "--check" || arg == "--test";
            if (!watchoptions.insert(arg).second || (mode && watch.mode != ProjectWatch::RunApp) ||
                (arg == "--" && watch.mode != ProjectWatch::RunApp) ||
                (!mode && arg != "--" && arg != "--project" && arg != "--locked" &&
                 arg != "--offline" && arg != "--vendored" && !arg.starts_with("--vendored="))) {
                fprintf(stderr, "unexpected bit dev argument: %s\n", arg.c_str());
                return 1;
            }
            if (mode) {
                watch.mode = arg == "--check" ? ProjectWatch::Check : ProjectWatch::Test;
                continue;
            }
        }
        if (verb == "lock" && arg != "--project" && arg != "--offline" && arg != "--update" &&
            arg != "--recover" && arg != "--diagnostics" && arg != "--color") {
            fprintf(stderr, "unexpected bit lock argument: %s\n", arg.c_str());
            return 1;
        }
        // Everything past `--` belongs to the program being run, not here.
        if (arg == "--") {
            int count = argc;
            auto args = gs_cli_args(&count, argv);
            if (!args) { fprintf(stderr, "cannot decode process arguments as UTF-8\n"); return 1; }
            for (int j = i + 1; j < count; j++) progargs.push_back(args[j]);
            if (args != argv) free(args);
            break;
        }
        if (arg == "--dump") dump = true;
        else if (arg == "--tokens") tokens = true;
        else if (arg == "--parse") parseonly = true;
        else if (arg == "--roundtrip") roundtrip = true;
        else if (arg == "--dump-file" && i + 1 < argc) dumpfile = argv[++i];
        else if (arg == "--specs") specs = true;
        else if (arg == "--stacks") stacks = true;
        else if (arg == "--stack-reserve" && i + 1 < argc) {
            uint64_t size;
            // A whole page at least, 64 KB being the largest a platform
            // uses: the runtime rounds a reservation down to whole pages.
            if (!ParseSize(argv[++i], size) || size < (64ull << 10) || size > (1ull << 48)) {
                fprintf(stderr, "--stack-reserve takes a size from 64 KB to 256 TB (2^48, "
                                "goose_spec.md 10.4), with an optional K, M, G or T suffix: %s\n",
                        argv[i]);
                return 1;
            }
            cdefines.push_back(cat("GS_STACK_RESERVE=", size, "ull"));
        }
        else if (arg == "--check") nocgen = true;
        else if (sunbit_driver && arg == "--locked" && projectcommand) locked = true;
        else if (projectcommand && verb != "fetch" && TakeVendorOption(arg, vendored)) package_nofetch = true;
        else if (sunbit_driver && arg == "--project") {
            if (!projectcommand || !projectpath.empty() || i + 1 == argc || !argv[i + 1][0] ||
                argv[i + 1][0] == '-') {
                fprintf(stderr, "--project takes one manifest on a project command\n");
                return 1;
            }
            projectpath = argv[++i];
        }
        else if (arg == "--diagnostics" && i + 1 < argc) {
            string how = argv[++i];
            if (how == "json") jsondiag = true;
            else if (how != "text") {
                fprintf(stderr, "--diagnostics takes json or text, not %s\n", how.c_str());
                return 1;
            }
        }
        else if (arg == "--no-bce") nobce = true;
        else if (arg == "--bce-test") bcetest = true;
        else if (arg == "--bce-lines") bcelines = true;
        // Unsound; a measurement aid only (see CodeGen::norfcheck).
        else if (arg == "--unsafe-no-rf-check") norfcheck = true;
        // A reference for testing (see CodeGen::noelide).
        else if (arg == "--no-copy-elision") noelide = true;
        else if (arg == "--jit") forcejit = true;
        else if (arg == "--standalone") standalone = true;
        else if (arg == "--shared") shared = true;
        else if (arg == "--profile") {
            if (verb != "build") {
                fprintf(stderr, "--profile is an option of %s build\n", DriverName());
                return 1;
            }
            string_view name = i + 1 < argc ? argv[i + 1] : "";
            if (profile != BuildProfile::Default || (name != "dev-fast" && name != "small")) {
                fprintf(stderr, "%s build accepts --profile dev-fast or --profile small once\n", DriverName());
                return 1;
            }
            i++;
            profile = name == "small" ? BuildProfile::Small : BuildProfile::DevFast;
        }
        else if (arg == "--multi-test") multitest = true;
        else if (arg == "--gen-runtime-header") {
            try {
                GenRuntimeHeader(exe.c_str());
            } catch (CompileError &e) {
                PrintDiagnosticText(e.msg);
                return 1;
            }
            return 0;
        }
        else if (arg == "--emit-runtime" && i + 1 < argc) {
            auto path = argv[++i];
            auto src = RuntimeObjectSource();
            auto f = fopen(path, "wb");
            if (!f) {
                fprintf(stderr, "cannot write output file: %s\n", path);
                return 1;
            }
            fwrite(src.data(), 1, src.size(), f);
            fclose(f);
            printf("wrote %s (%d bytes)\n", path, (int)src.size());
            return 0;
        }
        // Hidden: what a shader compiles to, without a program around it.
        else if (arg == "--compile-shader" && i + 1 < argc) shaderfile = argv[++i];
        else if (arg == "--shader-source" && i + 1 < argc) shadersource = argv[++i];
        // `--<name>-link msvc|cc`: the response file of a blessed package
        // compiled into this compiler (builtin.h).
        else if (arg.size() > 7 && arg.rfind("--", 0) == 0 &&
                 arg.compare(arg.size() - 5, 5, "-link") == 0 && i + 1 < argc) {
            try {
                auto style = argv[++i];
                auto path = BuiltinLinkFile(arg.substr(2, arg.size() - 7), style, DirOf(exe));
                printf("%s\n", path.c_str());
            } catch (CompileError &e) {
                PrintDiagnosticText(e.msg);
                return 1;
            }
            return 0;
        }
        else if (int level = OptimizationFlagLevel(arg); level >= 0) optlevel = level;
        else if (arg == "-o" && i + 1 < argc) outname = argv[++i];
        else if (arg == "--header" && i + 1 < argc) headername = argv[++i];
        else if (arg == "--include" && i + 1 < argc) includenames.push_back(argv[++i]);
        else if (arg == "--stdlib" && i + 1 < argc) stdlibdir = argv[++i];
        else if (arg == "--cc" && i + 1 < argc) ccrequest = argv[++i];
        else if (arg == "--json") json = true;
        else if (arg == "--refresh") refresh = true;
        else if (arg == "--debug" || arg == "-g" || arg == "--debug-info") {
            if (arg != "--debug") debuginfo = true;
            if (!debug) cdefines.push_back("GS_DEBUG=1");
            debug = true;
        }
        else if (arg == "-v") verbose = true;
        else if (arg == "--stats") stats = true;
        else if (arg == "--color" && i + 1 < argc) {
            string when = argv[++i];
            if (when != "auto" && when != "always" && when != "never") {
                fprintf(stderr, "--color takes auto, always or never, not %s\n", when.c_str());
                return 1;
            }
            stderrcolor = when == "always" ? StderrColor(true) : when == "auto" && StderrColor(false);
        }
        else if (arg == "--dry-run") dryrun = true;
        else if (arg == "--recover" && verb == "lock") recover = true;
        else if (arg == "--update" && verb == "lock") {
            if (i + 1 == argc || !argv[i + 1][0] || argv[i + 1][0] == '-') {
                fprintf(stderr, "bit lock --update requires a package name\n");
                return 1;
            }
            lockupdates.insert(argv[++i]);
        }
        else if (arg == "--update") package_update = true;
        else if (arg == "--offline") package_nofetch = true;
        else if (arg == "--dump-docs") dumpdocs = true;
        // A -D lands in the generated C itself rather than on some backend's
        // command line, so a JIT run and a compiled one see the same source.
        else if (arg == "-D" && i + 1 < argc) cdefines.push_back(argv[++i]);
        else if (arg.rfind("-D", 0) == 0 && arg.size() > 2) cdefines.push_back(arg.substr(2));
        else if (!arg.empty() && arg[0] == '-') {
            fprintf(stderr, "unknown option: %s (%s --help lists them)\n", arg.c_str(), DriverName());
            return 1;
        }
        else files.push_back(arg);
    }
    if (artifacts) {
        projectpath = ProjectManifestPath(artifacts->request.project);
        package_nofetch = locked = debug = debuginfo = true;
        optlevel = 0;
        cdefines.push_back("GS_DEBUG=1");
    }
    if (watching) {
        projectpath = ProjectManifestPath(projectpath);
        package_nofetch = true;
    }
    if (verbose || dryrun) ProgressPlain();
    if (verb == "toolchain") {
        try {
            auto tools = FindTools(ccrequest, refresh);
            // The modules a program can import without a build: those of
            // the blessed packages compiled in.
            vector<string> builtin;
            for (auto &e : BlessedTable())
                if (BuiltinLookup(e.package)) builtin.push_back(e.import);
            fputs(ToolsReport(tools, json, builtin).c_str(), stdout);
            return tools.havecc ? 0 : 1;
        } catch (CompileError &e) {
            PrintDiagnosticText(e.msg);
            return 1;
        }
    }
    if (shared && verb != "build") {
        fprintf(stderr, "--shared is an option of %s build\n", DriverName());
        return 1;
    }
    // What `goose build` builds with; its -o names the executable or shared
    // library, and the C goes to the program's build directory (build.h).
    BuildOptions buildopts;
    string builddir;
    if (verb == "run") {
        if (!outname.empty()) {
            fprintf(stderr, "%s run takes no -o: it compiles and runs the program in this "
                            "process\n", DriverName());
            return 1;
        }
        forcejit = true;
    } else if (verb == "check") {
        nocgen = true;
    } else if (verb == "fetch") {
        // Parsing is what fetches: every package the root declares is
        // fetched as its entry is reached.
        parseonly = true;
    } else if (verb == "build") {
        if (profile != BuildProfile::Default && (debug || shared || standalone || forcejit)) {
            fprintf(stderr, "--profile %s cannot be combined with --debug, -g, "
                            "--debug-info, --shared, --standalone or --jit\n",
                            profile == BuildProfile::Small ? "small" : "dev-fast");
            return 1;
        }
        if (multitest || (!headername.empty() && !shared)) {
            fprintf(stderr, "%s build takes one program, and --header only with --shared; "
                            "the flag form (-o out.c) writes the C for a C host\n", DriverName());
            return 1;
        }
        if (shared) standalone = true;
        buildopts = BuildOptions { debug, verbose, dryrun, standalone, shared, outname, profile };
        outname.clear();
    }
    if (files.size() > 1 && !multitest) {
        fprintf(stderr, "multiple input files given\n");
        return 1;
    }
    if (!shaderfile.empty()) {
        try {
            DumpShader(shaderfile, shadersource);
        } catch (CompileError &e) {
            PrintDiagnosticText(e.msg);
            return 1;
        }
        return 0;
    }
    ProjectManifest project;
    optional<FileLock> projectwriter;
    if (projectcommand && projectpath.empty() && files.empty() && !multitest) projectpath = "bit.project";
    if ((locked || !vendored.empty()) && projectpath.empty()) {
        fprintf(stderr, "%s requires a %s project\n", vendored.empty() ? "--locked" : "--vendored", BitLanguage);
        return 1;
    }
    if (!watching && !projectpath.empty()) {
        if (!files.empty() || multitest) {
            fprintf(stderr, "--project cannot be combined with input files or --multi-test\n");
            return 1;
        }
        if (package_update) {
            fprintf(stderr, "use bit lock --update PACKAGE to update a project dependency\n");
            return 1;
        }
        try {
            if (verb == "lock") {
                if (!PathExists(projectpath)) throw CompileError { cat("cannot read project manifest: ", projectpath) };
                auto directory = DirOf(ForwardSlashes(AbsolutePath(projectpath)));
                projectwriter.emplace(cat(directory, ".bit.lock.guard"), "waiting for bit lock");
                if (recover) {
                    if (!lockupdates.empty()) throw CompileError { "cannot combine --recover and --update" };
                    try { ProjectEdit::Recover(ForwardSlashes(AbsolutePath(projectpath))); }
                    catch (const filesystem::filesystem_error &e) { throw CompileError { e.what() }; }
                    puts("dependency edit recovered");
                    return 0;
                }
            }
            project = artifacts ? artifacts->Open() : ReadProject(projectpath);
        } catch (CompileError &e) {
            if (jsondiag) {
                if (e.diags.empty()) {
                    Diagnostic d;
                    d.text = d.message = e.msg;
                    e.diags.push_back(std::move(d));
                }
                fputs(DiagnosticsJson(e.diags, nullptr, projectpath).c_str(), stdout);
            } else PrintDiagnosticText(e.msg);
            return 1;
        }
        files.push_back(testentry.empty() ? project.entry : cat(DirOf(project.path), "tests/", testentry));
    }
    if (!watching && files.empty()) {
        auto help = HelpText(verb);
        fprintf(stderr, "%s\n%s%s\n", help.substr(0, help.find("\n\n") + 1).c_str(), DriverName(),
                verb.empty() ? " --help lists the commands and common options."
                             : cat(" ", verb, " --help lists its options.").c_str());
        return 1;
    }
    // With no output file the program is compiled into this process and run,
    // which is what --jit asks for explicitly; a build writes the C to its
    // build directory instead.
    auto jit = verb != "build" && (forcejit || outname.empty());
    if (!headername.empty() && (jit || multitest)) {
        fprintf(stderr, "--header requires C output for a single input file\n");
        return 1;
    }
    // A header is for a C host, which supplies its own main and starts the
    // program through goose_init (and may end it through goose_exit).
    auto library = !headername.empty() || shared;
    if (multitest && (tokens || !dumpfile.empty() || !progargs.empty() ||
                      (!outname.empty() && outname.find('%') == string::npos) ||
                      (jit && !nocgen && !parseonly && !dump))) {
        fprintf(stderr, "--multi-test runs no programs and writes no dump files: it takes "
                        "--check, --parse, --dump or an -o with a %%, and no --tokens, "
                        "--dump-file, --jit or program arguments\n");
        return 1;
    }
    // The program shares stdout in JIT mode, and the diagnostics have it as
    // JSON; progress goes to stderr then.
    auto msgs = jit || jsondiag || artifacts ? stderr : stdout;
    // The file being compiled, the C file it goes to, if any, and the
    // --include headers as that C file names them.
    string filename, outfile;
    bool wrote_c = false;
    vector<string> includes;
    // What a JIT run compiles and starts, once the compile produced it.
    string program;
    bool jitthreads = false;
    // The program's Ast outlives the compile: a build and a JIT run read
    // its packages, for the native parts the program needs (native.h).
    unique_ptr<Ast> astp;
    string io_dir;
    vector<int> nativepkgs;
    // The compile's diagnostics as data (--diagnostics json): the warnings
    // as they come, then the error's.
    vector<Diagnostic> found;
    auto inputs = artifacts ? &artifacts->inputs : watching ? &watch.inputs : nullptr;
    SourceProvider snapshot;
    if (artifacts) snapshot = [&](const string &path) { return inputs->Track(path); };
    if (watching) snapshot = [&](const string &path) { return watch.inputs.Lookup(path); };
    auto compile = [&]() -> int {
        optional<ProcessBudget> budget;
        if (artifacts) budget.emplace(artifacts->deadline, watch_interrupted);
        if (tokens && projectpath.empty()) {
            DumpTokens(filename);
            return 0;
        }
        astp = make_unique<Ast>();
        auto &ast = *astp;
        if (artifacts) {
            ast.check_budget = [artifacts] { artifacts->CheckTime(); };
            ast.CheckCancel();
        }
        if (jsondiag) ast.sink = [&](const Diagnostic &d) { found.push_back(d); };
        if (inputs) {
            ast.embedded_input = [&](const string &path) { return inputs->Track(path); };
            ast.cancel = &watch_interrupted;
        }
        if (watching) {
            ast.sink = [&](const Diagnostic &d) {
                // A child reports warnings from its own compilation.
                if (!d.warning || watch.mode == ProjectWatch::Check) watch.Diagnostic(d.text);
            };
        }
        auto stdlibdirs = StdlibDirs(stdlibdir, exe);
        if ((verb == "lock" || verb == "fetch") && !projectpath.empty())
            return ResolveProjectGraphs(ast, project, stdlibdirs, DirOf(exe), verb == "lock", lockupdates);
        if (projectpath.empty()) ParseProgram(ast, filename, stdlibdirs, DirOf(exe));
        else {
            ProjectResolution resolution(project, testentry.empty() ? ProjectResolution::UseLock : ProjectResolution::TestLock);
            resolution.cancel = ast.cancel;
            resolution.vendor.directory = VendorDirectory(project.path, vendored);
            resolution.Read(false, inputs ? &inputs->Capture(resolution.lockfile) : nullptr);
            ParseProgram(ast, filename, stdlibdirs, DirOf(exe), snapshot, &project, &resolution, inputs);
            if (!ast.errors.empty()) return 1;
            resolution.VerifyGraph();
            if (artifacts && !testentry.empty()) artifacts->SelectSource(ast, resolution);
            if (tokens) { DumpTokens(filename); return 0; }
        }
        // The parser reported what it recovered from as it went; nothing
        // further is asked of a program with a syntax error.
        if (!ast.errors.empty()) return 1;
        if (dumpdocs) {
            string s;
            DumpDocs(ast, s);
            fputs(s.c_str(), stdout);
            return 0;
        }
        if (dump) {
            // Dump is parse-level output: no name resolution or typecheck,
            // so parse-only test files can roundtrip, and every name shows
            // as written.
            string s;
            ast.Dump(s);
            fputs(s.c_str(), stdout);
            return 0;
        }
        // The dump as --dump prints it, taken before resolution.
        string dumped;
        if (roundtrip || !dumpfile.empty()) ast.Dump(dumped);
        if (!dumpfile.empty()) {
            auto f = fopen(dumpfile.c_str(), "wb");
            if (!f) throw CompileError { cat("cannot write dump file: ", dumpfile) };
            fwrite(dumped.data(), 1, dumped.size(), f);
            fclose(f);
        }
        ResolveTypeNames(ast);
        if (artifacts) artifacts->CheckTime();
        // As after the parse, which an unknown type name is part of.
        if (!ast.errors.empty()) return 1;
        // With --stats, printed by every run that gets this far, so that one
        // which goes on to fail says by itself which side of resolution it
        // failed on.
        if (stats) fprintf(msgs, "parsed ok: %d top-level declarations, %d file(s)\n",
                (int)ast.topdecls.size(), (int)ast.sources.size());
        // After resolution, so that a program that does not resolve fails as
        // it would without --roundtrip.
        if (roundtrip) {
            CheckRoundtrip(dumped, dumpfile.empty() ? cat(filename, ".dump") : dumpfile,
                           stdlibdirs, DirOf(exe));
            if (stats) fprintf(msgs, "roundtrip ok: %d bytes of dump\n", (int)dumped.size());
        }
        if (parseonly) return 0;
        TypeCheckProgram(ast, library, nocgen);
        if (artifacts) artifacts->CheckTime();
        // The checker reported the errors it went on past, root by root.
        if (!ast.errors.empty()) return 1;
        if (optlevel < 0) optlevel = debuginfo ? 0 : DEFAULTOPTLEVEL;
        Optimizer opt(ast, optlevel);
        if (artifacts) artifacts->CheckTime();
        if (specs) {
            string s;
            opt.DumpSpecs(s);
            fputs(s.c_str(), stdout);
        }
        if (stats) fprintf(msgs, "typechecked ok: %d specialization(s), %d struct/%d enum instance(s); "
                "optimized -O%d: %d inlined, %d base case(s), %d folded, %d propagated, "
                "%d tail loop(s), %d reassociated\n",
                (int)ast.fnspecs.size(), (int)ast.structinsts.size(),
                (int)ast.enuminsts.size(), optlevel, opt.inlined, opt.basecases,
                opt.folded, opt.propagated, opt.tailloops, opt.reassociated);
        BCE bce(ast);
        if (!nobce) {
            bce.RunAll();
            if (stats) fprintf(msgs, "bce: elided %d/%d index and %d/%d slice checks\n",
                    bce.idxelided, bce.idxtotal, bce.slelided, bce.sltotal);
            if (!bce.checkfreefails.empty()) throw bce.CheckfreeError();
        } else {
            for (auto sf : ast.functions)
                // Not for the standard library's checkfree helpers, or every
                // program that imports std would get the warning.
                if (sf->checkfree && !sf->isnested && !ast.StdlibFile(sf->line.fileidx)) {
                    ast.Warn(DiagLoc {}, "checkfree is not verified under --no-bce");
                    break;
                }
        }
        // Per-line outcomes, for comparing two builds of the pass.
        if (bcelines)
            for (auto &[where, counts] : bce.lineout)
                fprintf(msgs, "bce-line: %s:%d: %d elided, %d kept\n",
                        ast.sources[where.first].first.c_str(), where.second,
                        counts.first, counts.second);
        if (bcetest) {
            auto fails = bce.VerifyAnnotations();
            if (fails) {
                fprintf(stderr, "bce-test: %d annotation failure(s)\n", fails);
                return 1;
            }
            fprintf(msgs, "bce-test: all annotations verified\n");
        }
        // --stacks needs the generated program's bounds, so --check runs
        // the backend for them and writes nothing.
        if (nocgen && !stacks) return 0;
        // Sidecar headers share --include's position after generated types.
        // They belong to every loaded package, not just those with a native
        // part: a header-only adapter needs no separate compilation or loading.
        for (auto &pkg : ast.packages)
            includes.insert(includes.end(), pkg.cheaders.begin(), pkg.cheaders.end());
        // The extern-support runtime is written against the generated types,
        // so it goes in after them rather than up front.
        string_view runtime_ext_text;
        for (auto &rf : runtime_files)
            if (string_view(rf.name) == "runtime_ext.h") runtime_ext_text = rf.text;
        auto stackcfg = StackConfigOf(cdefines);
        CodeGen cg(ast, runtime_ext_text, norfcheck, library, shared,
                   stackcfg.maxstacks, noelide, debuginfo, artifacts ? &artifacts->functions : nullptr,
                   artifacts ? &opt.consts : nullptr);
        if (stacks) cg.StackReport(msgs, stackcfg);
        // The packages whose native parts the program needs, which a JIT
        // run takes functions from and a build links: its own, when it has
        // one, and every package an extern fn it calls was declared in,
        // each before the packages it requires, which is the order a
        // linker resolves their archives in.
        nativepkgs = NativePackagesUsed(ast, cg.usedexterns);
        io_dir.clear();
        for (auto sp : cg.usedexterns)
            if (sp->sf->cname == "gs_uv_stop_token" || sp->sf->cname == "gs_uv_backend_token" ||
                sp->sf->cname == "gs_uv_thread_token" ||
                sp->sf->cname == "gs_uv_file_errno" || sp->sf->cname == "gs_process_capture" ||
                sp->sf->cname == "gs_process_capture_managed")
                io_dir = cat(JitLibPath(DirOf(exe)), "/async");
        // Assemble: compiler-set feature defines, the embedded runtime, then
        // the generated program. A program built with a separate runtime
        // holds what runtime.h has of it and the extern support's
        // declarations; a standalone one holds all of it.
        auto assemble = [&](bool separate, bool embedded = false) {
            string out = cat("/* Generated by the Goose compiler from ", filename,
                             ". Do not edit.\n"
                             "   Names from the program carry a _g suffix, which keeps them clear of\n"
                             "   the C keywords, of the runtime's gs_ names and of whatever this\n"
                             "   platform's headers declare; a namespaced name ns::x is ns_x_g followed\n"
                             "   by the namespace's length. An --include header names them that way.",
                             separate ? "\n   Link it with the runtime that `goose --emit-runtime` "
                                        "writes. */\n\n#define GS_SEPARATE_RUNTIME 1\n"
                                      + (embedded ? string() :
                                         "#define GS_RUNTIME_VERSION " + RuntimeVersion() + "\n")
                                      : " */\n\n",
                             cg.predefs);
            // -D goes into the source rather than onto a backend's command
            // line, so both backends compile the same text.
            for (auto &d : cdefines) {
                auto eq = d.find('=');
                Append(out, "#define ", eq == string::npos ? d : d.substr(0, eq), " ",
                       eq == string::npos ? string("1") : d.substr(eq + 1), "\n");
            }
            if (embedded)
                Append(out, "#define GS_EMBEDDED_JIT 1\n",
                       RuntimeSections({ "jit_c.h" }));
            if (separate)
                Append(out, RuntimeSections({ "runtime.h" }), cg.head,
                       RuntimeSections({ "runtime_ext.h" }));
            else
                Append(out, RuntimeSections({ "runtime.h", "runtime_impl.h", "runtime_threads.h" }),
                       cg.head, RuntimeSections({ "runtime_ext.h", "runtime_os.h", "runtime_io_abi.h", "runtime_tasks.h", "runtime_task_calls.h", "runtime_channels.h", "runtime_task_io.h" }));
            Append(out, "\n/* ---- includes ---- */\n");
            for (auto &inc : includes)
                Append(out, "#include \"", ForwardSlashes(IncludePath(inc, outfile, embedded)), "\"\n");
            out += cg.result;
            // -g's #line directives hand the C back to the C file
            // after each function, by the name it is compiled under.
            if (debuginfo) {
                std::error_code ec;
                auto cfile = outfile.empty() ? cat(PathStem(filename), ".c")
                    : filesystem::absolute(filesystem::path(outfile), ec).lexically_normal()
                          .generic_string();
                out = CodeGen::ResetLines(out, cfile);
            }
            return out;
        };
        if (!outfile.empty() && !nocgen) {
            auto out = assemble(!standalone);
            if (artifacts) artifacts->Mark(out);
            if (!WriteFileMakingDirs(outfile, out))
                throw CompileError { cat("cannot write output file: ", outfile, ": ", strerror(errno)) };
            wrote_c = true;
            // -g's map, beside the C a debugger finds through its
            // debug information (codegen_debugmap.h).
            if (debuginfo) {
                auto mapfile = outfile.size() > 2 && outfile.compare(outfile.size() - 2, 2, ".c") == 0
                                   ? outfile.substr(0, outfile.size() - 2) : outfile;
                mapfile += ".debug.json";
                auto mapping = cg.DebugMap();
                if (!WriteFileMakingDirs(mapfile, mapping))
                    throw CompileError { cat("cannot write output file: ", mapfile) };
                if (artifacts) {
                    artifacts->outputs.emplace(outfile, ContentDigest(out));
                    artifacts->outputs.emplace(mapfile, ContentDigest(mapping));
                }
            }
            if (stats) fprintf(msgs, "wrote %s (%d bytes)\n", outfile.c_str(), (int)out.size());
        }
        if (!headername.empty()) {
            auto header = cg.ExportHeader();
            if (!WriteFileMakingDirs(headername, header))
                throw CompileError { cat("cannot write export header: ", headername) };
            if (stats) fprintf(msgs, "wrote %s (%d bytes)\n", headername.c_str(), (int)header.size());
        }
        if (jit && !nocgen) {
            jitthreads = cg.usesthreads;
            program = assemble(true, true);
        }
        return 0;
    };
    // The C toolchain everything this command builds is built with, found
    // when first needed: the native parts, the runtime object and the link
    // have to agree on it.
    Toolchain tc;
    string tcwhy;
    bool tclooked = false, havetc = false;
    auto findtc = [&] {
        if (!tclooked) havetc = FindToolchain(ccrequest, tc, tcwhy);
        tclooked = true;
        if (!havetc) fprintf(stderr, "%s\n", tcwhy.c_str());
        return havetc;
    };
    auto run = [&](const string &file) -> int {
        filename = file;
        outfile = outname;
        wrote_c = false;
        if (multitest && !outfile.empty()) {
            auto stem = PathStem(file);
            for (auto pos = outfile.find('%'); pos != string::npos;
                 pos = outfile.find('%', pos + stem.size()))
                outfile.replace(pos, 1, stem);
        }
        includes = includenames;
        program.clear();
        astp.reset();
        nativepkgs.clear();
        found.clear();
        auto attempt = [&]() -> int {
            optional<FileLock> program_lock;
            bool building = verb == "build" && !(artifacts && testentry.empty());
            if (building) {
                builddir = ProgramBuildDir(file);
                // Different profiles can build the same entry point concurrently.
                // Keep their generated C, MSVC intermediates and link logs apart.
                if (profile == BuildProfile::DevFast) builddir += "/dev-fast";
                if (profile == BuildProfile::Small) builddir += "/small";
                CreateCacheDirectory(builddir);
                // Two builds of one entry may have different inputs or -D flags
                // even when they share a profile. Keep the C stable through link.
                program_lock.emplace(cat(builddir, "/program.lock"), "waiting for another build of this program",
                                     artifacts ? artifacts->deadline : ProcessDeadline::max());
                // A previously built executable may still refer to the -g C and its
                // adjacent map. Keep that path even when rebuilding without -g.
                if (artifacts) {
                    if (!program_lock->acquired()) throw DebugArtifacts::Failure { "timeout" };
                    artifacts->Reserve(builddir);
                    builddir = artifacts->directory + "/obj";
                    outfile = builddir + "/test.c";
                    buildopts.exe = artifacts->program;
                } else outfile = cat(builddir, debuginfo ? "/" : "/generated/", PathStem(file), ".c");
            }
            // The compile has a thread of its own. The program a JIT run
            // starts runs back on this one, the main thread, which a window
            // on macOS has to be made on, and whose stack the link reserves
            // as large as the compile thread's where the platform lets it
            // (CMakeLists.txt).
            auto code = RunOnCompilerStack(compile);
            if (artifacts) artifacts->CheckTime();
            if (code) return code;
            if (building) {
                // Inspection modes can stop before code generation. Never link
                // a previous invocation's C, even if it is still on disk.
                if (!wrote_c) return 0;
                // The native parts first, so that the link can take their
                // response files: a builtin package's from the compiler's
                // build, the others' built now.
                if (!findtc()) return 1;
                vector<string> exports;
                if (profile == BuildProfile::Small) {
                    #ifdef _WIN32
                        if (tc.style != "msvc") {
                            fprintf(stderr, "--profile small on Windows requires MSVC or clang-cl\n");
                            return 1;
                        }
                    #endif
                    for (auto sf : astp->functions)
                        if (sf->isexport) exports.push_back(sf->cname);
                }
                Builder b { tc, buildopts, msgs };
                vector<string> rsps;
                for (auto pkg : nativepkgs) {
                    auto &p = astp->packages[pkg];
                    if (p.builtin >= 0) {
                        rsps.push_back(BuiltinPackageLinkFile(builtin_packages[p.builtin],
                                                              tc.style, DirOf(exe)));
                        continue;
                    }
                    NativeBuild nb;
                    auto private_dir = artifacts ? cat(builddir, "/native-", pkg) : string();
                    if (!BuildNativePart(*astp, pkg, filename, b, false, nb, private_dir)) return 1;
                    rsps.push_back(nb.rsp);
                }
                if (!io_dir.empty()) rsps.push_back(cat(io_dir, "/link-", tc.style == "msvc" ? "msvc" : "cc", ".rsp"));
                vector<string> linked;
                function<void(const string &)> record;
                if (artifacts) record = [&](const string &path) {
                    if (!inputs->Track(path)) throw DebugArtifacts::Failure { "build_failed" };
                };
                auto result = BuildExecutable(filename, outfile, builddir, tc, buildopts, msgs, rsps,
                                              astp->packages[0].output, io_dir, exports,
                                              artifacts ? &linked : nullptr, record);
                if (!result && artifacts) artifacts->Publish(tc, linked);
                return result;
            }
            if (program.empty()) return code;
            // The native parts the program reaches hand the run their
            // functions by name: a builtin package's from the table compiled
            // in with it, the others' from libraries built now and loaded.
            vector<pair<string, const void *>> symbols;
            BuildOptions jitopts;
            jitopts.verbose = verbose;
            for (auto pkg : nativepkgs) {
                auto &p = astp->packages[pkg];
                if (p.builtin >= 0) {
                    if (auto table = builtin_packages[p.builtin].symbols)
                        for (auto e = table(); e->name; e++) symbols.emplace_back(e->name, e->addr);
                    continue;
                }
                if (!findtc()) return 1;
                Builder b { tc, jitopts, msgs };
                NativeBuild nb;
                if (!BuildNativePart(*astp, pkg, filename, b, true, nb)) return 1;
                string err;
                if (!LoadSharedSymbols(nb.jitlib, symbols, err)) {
                    fprintf(stderr, "cannot load the package %s's library: %s\n", p.name.c_str(),
                            err.c_str());
                    return 1;
                }
            }
            // TinyCC's parser recurses as deep as the C nests, so TinyCC
            // compiles on a compile thread's stack as well: a Linux main
            // thread has only `ulimit -s`.
            TCCState *jit = nullptr;
            RunOnCompilerStack([&]() -> int {
                jit = CompileJit(program, JitLibPath(DirOf(exe)), symbols, debuginfo);
                return 0;
            });
            // The program shares this process, so its exit code becomes ours
            // and whatever it wrote is already on the same streams.
            fflush(msgs);
            // A worker can end the process before the driver gets control back.
            auto exitdiags = jitthreads && jsondiag ? DiagnosticsJson(found, astp.get()) : string();
            return RunJit(jit, filename, progargs, jitthreads, exitdiags.c_str());
        };
        auto code = 0;
        try {
            code = attempt();
        } catch (CompileError &e) {
            if (watching) watch.Diagnostic(e.msg);
            else if (!jsondiag) PrintDiagnosticText(e.msg);
            // A driver's error has no place in the program: its text is all
            // there is to report.
            if (e.diags.empty()) {
                Diagnostic d;
                d.message = d.text = e.msg;
                found.push_back(std::move(d));
            } else {
                found.insert(found.end(), e.diags.begin(), e.diags.end());
            }
            code = 1;
        }
        if (jsondiag) fputs(DiagnosticsJson(found, astp.get()).c_str(), stdout);
        return code;
    };
    if (watching) return watch.Run(driver, projectpath, vendored, progargs, [&]() {
        project = ReadProject(projectpath, [&](const string &path) { return watch.inputs.Track(path); });
        // No user code runs in this process. Reuse the normal front end
        // for each root to collect the inputs of both dependency scopes.
        testentry.clear();
        auto result = run(project.entry);
        astp.reset();
        if (!result && watch.mode == ProjectWatch::Test) {
            const auto root = DirOf(project.path);
            for (const auto &name : watch.inputs.DiscoverTests(root)) {
                testentry = name;
                auto path = cat(root, "tests/", name);
                watch.inputs.Track(path);
                if (run(path)) result = 1;
                astp.reset();
            }
        }
        return result;
    });
    if (artifacts) {
        // Check the application before selecting the locked test scope.
        nocgen = true;
        if (run(project.entry)) return 1;
        nocgen = false;
        artifacts->Build(run, testentry);
        return 0;
    }
    if (!multitest) return run(files[0]);
    // Each file has an Ast and a compile thread of its own, which is all the
    // state a compile has. The mark goes after a line break of its own, so a
    // reader drops the one before it and gets what the file printed exactly.
    // Whatever is not a CompileError ends the process, as it would a run on
    // the file alone; a reader then has no mark for that file or any after.
    for (auto &file : files) {
        auto code = run(file);
        for (auto f : { stdout, stderr }) {
            fflush(f);
            fprintf(f, "\n%s %d %s\n", MULTIMARK, code, file.c_str());
            fflush(f);
        }
    }
    return 0;
}

}  // namespace goose

// The thread the compile runs on. The system headers come after the whole
// compiler, so that none of their macros reach it.
#ifdef _WIN32
    #define WIN32_LEAN_AND_MEAN
    #define NOMINMAX
    #include <windows.h>
    #include <process.h>
    #include <io.h>
    #include <fcntl.h>
#else
    #include <fcntl.h>
    #include <sys/stat.h>
    #include <poll.h>
    #include <pthread.h>
    #include <signal.h>
    #include <unistd.h>
    #ifdef __APPLE__
        #include <mach-o/dyld.h>
    #endif
#endif

namespace goose {

// A debug invocation is the only operation of this driver process. Keep
// the JSON destination out of all compiler and debugger child processes.
static FILE *OpenDebugOutput() {
#ifdef _WIN32
    // No Windows backend. The private adapter probes also fail before build.
    return nullptr;
#else
    int fd = fcntl(STDOUT_FILENO, F_DUPFD_CLOEXEC, 3);
    if (fd < 0) return nullptr;
    auto output = fdopen(fd, "wb");
    if (!output) { close(fd); return nullptr; }
    int sink = open("/dev/null", O_WRONLY | O_CLOEXEC);
    if (sink < 0 || dup2(sink, STDERR_FILENO) < 0 || dup2(sink, STDOUT_FILENO) < 0) {
        if (sink >= 0) close(sink);
        fclose(output);
        return nullptr;
    }
    if (sink > STDERR_FILENO) close(sink);
    return output;
#endif
}

bool ArtifactDirectory::Open(const string &path) {
#ifdef _WIN32
    auto h = CreateFileW(filesystem::path(path).c_str(), FILE_READ_ATTRIBUTES,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    handle = reinterpret_cast<intptr_t>(h);
#else
    handle = open(path.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
#endif
    return handle != -1;
}

bool ArtifactDirectory::Owns(const string &path) const {
    if (handle == -1) return false;
#ifdef _WIN32
    ArtifactDirectory current;
    BY_HANDLE_FILE_INFORMATION original {}, now {};
    return current.Open(path) && GetFileInformationByHandle(reinterpret_cast<HANDLE>(handle), &original) &&
           GetFileInformationByHandle(reinterpret_cast<HANDLE>(current.handle), &now) &&
           (now.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) && !(now.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
           original.dwVolumeSerialNumber == now.dwVolumeSerialNumber &&
           original.nFileIndexHigh == now.nFileIndexHigh && original.nFileIndexLow == now.nFileIndexLow;
#else
    struct stat original {}, now {};
    return !fstat(handle, &original) && !lstat(path.c_str(), &now) && S_ISDIR(now.st_mode) &&
           original.st_dev == now.st_dev && original.st_ino == now.st_ino;
#endif
}

ArtifactDirectory::~ArtifactDirectory() {
    if (handle == -1) return;
#ifdef _WIN32
    CloseHandle(reinterpret_cast<HANDLE>(handle));
#else
    close(handle);
#endif
}

// The internal probe accepts a few fixed tokens on a pipe. Never leave
// its private outputs behind because a test stopped halfway through a token.
static int ArtifactProbeByte(const DebugArtifacts &artifacts) {
    for (;;) {
        artifacts.CheckTime();
        unsigned char byte;
#ifdef _WIN32
        auto input = GetStdHandle(STD_INPUT_HANDLE);
        DWORD count;
        if (!PeekNamedPipe(input, nullptr, 0, nullptr, &count, nullptr)) return EOF;
        if (count) return ReadFile(input, &byte, 1, &count, nullptr) && count ? byte : EOF;
        this_thread::sleep_for(chrono::milliseconds(10));
#else
        pollfd input { STDIN_FILENO, POLLIN, 0 };
        auto ready = poll(&input, 1, 10);
        if (ready > 0) return read(input.fd, &byte, 1) == 1 ? byte : EOF;
        if (ready < 0 && errno != EINTR) return EOF;
#endif
    }
}

static bool CanLaunchArtifact(const string &path) {
#ifdef _WIN32
    return PathExists(path);
#else
    return access(path.c_str(), X_OK) == 0;
#endif
}

// Signal handlers only set a lock-free flag. The compiler and any active
// checkout verification unwind on their own stacks.
#ifdef _WIN32
static BOOL WINAPI WatchConsoleEvent(DWORD event) {
    if (event != CTRL_C_EVENT && event != CTRL_BREAK_EVENT) return FALSE;
    watch_interrupted = true;
    return TRUE;
}

static bool InstallWatchInterrupt() {
    return SetConsoleCtrlHandler(WatchConsoleEvent, TRUE) != 0;
}

static long long WatchCpuMicros() {
    FILETIME created, exited, kernel, user;
    if (!GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user)) return 0;
    auto ticks = [](FILETIME t) { return ((uint64_t)t.dwHighDateTime << 32) | t.dwLowDateTime; };
    return (long long)((ticks(kernel) + ticks(user)) / 10);
}
#else
static bool InstallWatchInterrupt() {
    struct sigaction action {};
    action.sa_handler = [](int) { watch_interrupted = true; };
    sigemptyset(&action.sa_mask);
    action.sa_flags = SA_RESTART;
    if (sigaction(SIGINT, &action, nullptr) || sigaction(SIGTERM, &action, nullptr)) return false;
    action.sa_handler = SIG_IGN;
    return sigaction(SIGPIPE, &action, nullptr) == 0;
}

static long long WatchCpuMicros() {
    timespec t {};
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t);
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}
#endif

// Init runs on the main thread without workers. Defer ordinary interrupts
// until the new files are complete or the failed writes have been undone.
#ifdef _WIN32
static BOOL WINAPI InitConsoleEvent(DWORD event) {
    return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}
#endif

static int RunInit(int argc, char **argv) {
#ifdef _WIN32
    if (!SetConsoleCtrlHandler(InitConsoleEvent, TRUE)) {
#else
    sigset_t blocked, saved;
    sigemptyset(&blocked);
    for (int sig : { SIGINT, SIGTERM, SIGHUP, SIGXFSZ }) sigaddset(&blocked, sig);
    if (pthread_sigmask(SIG_BLOCK, &blocked, &saved) != 0) {
#endif
        fputs("bit init: cannot guard project creation against interruption\n", stderr);
        return 1;
    }
    auto result = InitProject(argc, argv);
#ifdef _WIN32
    SetConsoleCtrlHandler(InitConsoleEvent, FALSE);
#else
    pthread_sigmask(SIG_SETMASK, &saved, nullptr);
#endif
    return result;
}

// The language server's streams carry bytes with Content-Length counts,
// which the text mode Windows gives them, translating line breaks, would
// put off.
void SetBinaryStdio() {
    #ifdef _WIN32
        _setmode(_fileno(stdin), _O_BINARY);
        _setmode(_fileno(stdout), _O_BINARY);
    #endif
}

// The running executable's path with links resolved, so that what is found
// relative to the compiler (the standard library, the runtime sources) is found
// however it was started: by a path, through PATH or through a link to it.
// argv[0] where the system cannot say.
string ExePath(const char *argv0) {
    #ifdef _WIN32
        char path[4096];
        auto n = GetModuleFileNameA(nullptr, path, sizeof path);
        if (n && n < sizeof path) return string(path, n);
    #elif defined(__linux__)
        char path[4096];
        auto n = readlink("/proc/self/exe", path, sizeof path);
        if (n > 0 && (size_t)n < sizeof path) return string(path, (size_t)n);
    #elif defined(__APPLE__)
        char path[4096];
        uint32_t size = sizeof path;
        if (_NSGetExecutablePath(path, &size) == 0) {
            if (auto resolved = realpath(path, nullptr)) {
                string s = resolved;
                free(resolved);
                return s;
            }
        }
    #endif
    return argv0;
}

// The compile's native stack: address space reserved up front, of which only
// what a program's depth reaches is ever committed. The typechecker stops at
// stackfloor, STACKHEADROOM short of the end, which leaves room for the frames
// a body nests below its last check and for reporting the error.
constexpr size_t COMPILERSTACK = (size_t)64 << 20;
constexpr size_t STACKHEADROOM = (size_t)4 << 20;

struct CompilerThread {
    const function<int()> &fn;
    int code = 0;
    exception_ptr failure;

    void Run() {
        stackfloor = StackPointer() - (COMPILERSTACK - STACKHEADROOM);
        try {
            code = fn();
        } catch (...) {
            failure = current_exception();
        }
    }
};

#ifdef _WIN32
static unsigned __stdcall CompilerThreadMain(void *t) {
    ((CompilerThread *)t)->Run();
    return 0;
}
#else
static void *CompilerThreadMain(void *t) {
    ((CompilerThread *)t)->Run();
    return nullptr;
}
#endif

// Runs fn on a thread with a COMPILERSTACK stack, and returns or throws here
// what it returned or threw. Where no such thread can be had, fn runs on this
// one, and nothing checks its depth.
int RunOnCompilerStack(const function<int()> &fn) {
    CompilerThread t { fn };
    #ifdef _WIN32
        // Without the flag, the size would be committed rather than reserved.
        auto h = (HANDLE)_beginthreadex(nullptr, (unsigned)COMPILERSTACK, CompilerThreadMain,
                                        &t, STACK_SIZE_PARAM_IS_A_RESERVATION, nullptr);
        if (!h) return fn();
        WaitForSingleObject(h, INFINITE);
        CloseHandle(h);
    #else
        pthread_attr_t attr;
        pthread_t th;
        if (pthread_attr_init(&attr)) return fn();
        auto failed = pthread_attr_setstacksize(&attr, COMPILERSTACK) ||
                      pthread_create(&th, &attr, CompilerThreadMain, &t);
        pthread_attr_destroy(&attr);
        if (failed) return fn();
        pthread_join(th, nullptr);
    #endif
    if (t.failure) rethrow_exception(t.failure);
    return t.code;
}

}  // namespace goose

// Defined by the runtime (runtime_impl.h). Linux raises the soft stack
// limit; everywhere else it does nothing.
extern "C" void gs_raise_main_stack(void);

int main(int argc, char **argv) {
    // Before anything that runs on this thread, including a JIT program,
    // whose runtime records the stack bounds from the limit in force then.
    gs_raise_main_stack();
    #ifdef _MSC_VER
        // Asserts and aborts go to stderr and exit, never a dialog, so failing
        // debug runs terminate cleanly under test automation.
        _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
        _CrtSetReportMode(_CRT_ASSERT, _CRTDBG_MODE_FILE);
        _CrtSetReportFile(_CRT_ASSERT, _CRTDBG_FILE_STDERR);
        _CrtSetReportMode(_CRT_ERROR, _CRTDBG_MODE_FILE);
        _CrtSetReportFile(_CRT_ERROR, _CRTDBG_FILE_STDERR);
    #endif
    return goose::Main(argc, argv);
}
