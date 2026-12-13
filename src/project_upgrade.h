// Preview one change with the normal resolver, compiler and test drivers.
// Only the parent may publish, and only after rechecking the reviewed inputs.
#pragma once

namespace goose {

struct UpgradeWorkspace {
    filesystem::path dir;
    vector<pair<string, string>> sources;

    UpgradeWorkspace() {
        auto parent = filesystem::path(CacheDir()) / "upgrade";
        filesystem::create_directories(parent);
        auto stamp = chrono::steady_clock::now().time_since_epoch().count();
        do {
            dir = parent / to_string(stamp++);
        } while (!filesystem::create_directory(dir));
#ifndef _WIN32
        std::error_code ec;
        filesystem::permissions(dir, filesystem::perms::owner_all, ec);
        if (ec) {
            RemoveTree(dir.generic_string());
            throw CompileError { cat("cannot make private upgrade directory: ", ec.message()) };
        }
#endif
    }
    UpgradeWorkspace(const UpgradeWorkspace &) = delete;
    ~UpgradeWorkspace() { RemoveTree(dir.generic_string()); }

    // A test may write relative to its working directory. Copy ordinary
    // files, never hard-link them to the project or follow directory links.
    void CopyTree(const filesystem::path &src, const filesystem::path &dest) {
        namespace fs = filesystem;
        if (!fs::is_directory(fs::symlink_status(src)) || fs::equivalent(src, CacheDir()))
            throw CompileError { cat("cannot copy project directory ", src.generic_string()) };
        fs::create_directories(dest);
        for (fs::recursive_directory_iterator it(src), end; it != end; ++it) {
            const auto &path = it->path();
            auto name = path.filename();
            auto status = it->symlink_status();
            if (name == ".git" || name == ".bit.lock.guard" ||
                (fs::is_directory(status) && fs::equivalent(path, CacheDir()))) {
                it.disable_recursion_pending();
                continue;
            }
            auto target = dest / path.lexically_relative(src);
            if (fs::is_directory(status)) fs::create_directory(target);
            else if (fs::is_regular_file(status)) {
                fs::copy_file(path, target);
                if (path.extension() == ".goose" || path.extension() == ".build")
                    sources.emplace_back(path.generic_string(), target.generic_string());
            } else throw CompileError { cat("upgrade requires ordinary files and directories: ", path.generic_string()) };
        }
    }

    string Copy(const ProjectManifest &project, const ProjectResolution &old) {
        namespace fs = filesystem;
        fs::path manifest(project.path), root = manifest.parent_path();
        auto inside = [](const fs::path &path, const fs::path &ancestor) {
            auto rel = path.lexically_relative(ancestor);
            return !rel.empty() && *rel.begin() != "..";
        };
        if (root == root.root_path() || !inside(project.entry, root))
            throw CompileError { "upgrade requires a project directory containing its entry" };
        // Mirror external path packages without copying the intervening
        // ancestors (which may include an entire home directory).
        set<fs::path> roots { root };
        auto mirror = [&](const string &name, const string &relative) {
            auto path = (root / relative).lexically_normal();
            if (!path.has_filename()) path = path.parent_path();
            if (inside(path, root)) return;
            if (path.root_path() != root.root_path() || inside(root, path))
                throw CompileError { cat("cannot isolate ancestor package ", name) };
            // Unused declarations need not exist. Let the resolver report
            // missing directories only when it actually needs the package.
            if (fs::exists(path)) roots.insert(path);
        };
        // New transitive imports can reach an as-yet unlocked declaration.
        // A current declaration also supersedes an old location in the lock.
        for (const auto &[name, p] : project.packages)
            if (p.source.ispath) mirror(name, p.source.text);
        for (auto graph : { &old.previous, &old.previous_tests }) {
            for (const auto &[name, p] : graph->packages) {
                if (!p.path.empty() && !project.packages.contains(name)) mirror(name, p.path);
            }
        }
        auto base = root;
        for (const auto &src : roots) {
            while (!inside(src, base)) {
                if (base == base.root_path()) throw CompileError { "cannot mirror external path package" };
                base = base.parent_path();
            }
        }
        auto tree = dir / "tree" / "jit";
        for (const auto &src : roots) {
            auto dest = tree / src.lexically_relative(base);
            if (!fs::exists(dest)) CopyTree(src, dest);
        }
        return (tree / manifest.lexically_relative(base)).generic_string();
    }

    void VerifySources() const {
        for (const auto &[from, to] : sources) {
            auto original = ReadFileSnapshot(from);
            if (!original || ReadFileSnapshot(to) != original)
                throw CompileError { cat("source changed during upgrade: ", from) };
        }
    }

    // Bind an approval to both input files and the entire candidate, including
    // test edges and index revisions. Git is already required for this update.
    string ReviewId(const string &name, const string &manifest, const string &before, const string &after) const {
        string record = "sunbit-upgrade-v1\n";
        for (auto part : { &name, &manifest, &before, &after }) Append(record, part->size(), ":", *part);
        auto file = (dir / "review").generic_string();
        if (!WriteFileIfChanged(file, record)) throw CompileError { "cannot record upgrade inputs" };
        auto id = RunGit(ProjectGit(), { "-C", dir.generic_string(), "hash-object", "--no-filters", "--", "review" });
        while (!id.empty() && (id.back() == '\n' || id.back() == '\r')) id.pop_back();
        if (GitObjectFormat(id).empty()) throw CompileError { "cannot identify upgrade candidate" };
        return id;
    }
};

inline void UpgradeReport(const string &line) {
    if (puts(line.c_str()) == EOF || fflush(stdout) == EOF || ferror(stdout))
        throw CompileError { "cannot write upgrade report" };
}

inline string UpgradeSelection(const ProjectResolution &resolution, const string &name) {
    ProjectDeps deps;
    deps.Collect(resolution.previous, ProjectDeps::Application, name, false);
    deps.Collect(resolution.previous_tests, ProjectDeps::Tests, name, false);
    if (deps.nodes.empty()) throw CompileError { cat("no package ", ProjectDeps::Quote(name), " in bit.lock") };
    if (deps.nodes.at(name).source->url.empty())
        throw CompileError { cat("cannot upgrade ", name, ": a path package uses the working tree") };
    auto result = deps.Text(resolution.previous.name, name);
    result.pop_back();
    return result;
}

// The target's reverse paths explain who needs it. Also show changes
// downstream, for example a library newly imported by the candidate.
inline void UpgradeChanges(const ProjectLock &old, const ProjectLock &next, const string &scope, const string &target) {
    auto difference = [&](const ProjectLock &a, const ProjectLock &b, const string &sign) {
        auto prefix = cat(sign, " ", scope, " ");
        for (auto &edge : a.roots)
            if (!b.roots.contains(edge)) UpgradeReport(prefix + ProjectDeps::EdgeText("root", edge));
        for (auto &[name, node] : a.packages) {
            auto it = b.packages.find(name);
            if (name != target && (it == b.packages.end() || it->second.SourceIdentity() != node.SourceIdentity()))
                UpgradeReport(prefix + ProjectDeps::SourceText(name, node));
            for (auto &edge : node.requires_packages)
                if (it == b.packages.end() || !it->second.requires_packages.contains(edge))
                    UpgradeReport(prefix + ProjectDeps::EdgeText(ProjectDeps::Quote(name), edge));
        }
    };
    difference(old, next, "-");
    difference(next, old, "+");
}

inline int RunProjectUpgrade(const string &exe, const vector<string> &args) try {
    string name, path, apply;
    bool offline = false;
    int timeout_ms = 0;
    for (size_t i = 0; i < args.size(); ++i) {
        const auto &arg = args[i];
        if (arg == "--offline") offline = true;
        else if (arg == "--timeout-ms") {
            if (!TakeTestTimeout(args, i, timeout_ms))
                throw CompileError { "--timeout-ms expects one integer in 1..2147483647" };
        } else if (arg == "--project" || arg == "--apply") {
            auto &value = arg == "--project" ? path : apply;
            if (!value.empty() || ++i == args.size() || args[i].empty() || args[i].front() == '-')
                throw CompileError { cat("missing or repeated ", arg, " value") };
            value = args[i];
        } else if (name.empty() && !arg.empty() && arg.front() != '-') name = arg;
        else throw CompileError { cat("unexpected argument ", arg, " (see bit help upgrade)") };
    }
    if (name.empty()) throw CompileError { "expected a package name (see bit help upgrade)" };
    if (!apply.empty() && GitObjectFormat(apply).empty()) throw CompileError { "expected the full preview ID after --apply" };
    path = ForwardSlashes(AbsolutePath(path.empty() ? "bit.project" : path));
    const auto root = DirOf(path), lock = root + "bit.lock";
    const auto manifest = ReadFileSnapshot(path), before = ReadFileSnapshot(lock);
    if (!manifest || !before) throw CompileError { "expected a manifest and existing bit.lock (run bit lock first)" };
    auto project = ReadProject(path);
    ProjectResolution old(project, ProjectResolution::UseLock);
    old.Read();
    UpgradeReport("current " + UpgradeSelection(old, name));
    SetEnvVar(HomeVariable(), AbsolutePath(GooseHome()));
    const auto cache = CacheDir();
    auto verify = [&] {
        if (ResolveCache().dir != cache) throw CompileError { "cache directory changed during upgrade" };
        if (ReadFileSnapshot(path) != manifest || ReadFileSnapshot(lock) != before)
            throw CompileError { "manifest or lock changed during upgrade: preview again" };
    };
    verify();
    UpgradeWorkspace work;
    auto copy = work.Copy(project, old), cwd = DirOf(copy), staged = cwd + "bit.lock";
    auto candidate = before;
    auto verify_copy = [&] {
        if (ReadFileSnapshot(copy) != manifest || ReadFileSnapshot(staged) != candidate)
            throw CompileError { "manifest or lock changed in the upgrade copy" };
    };
    verify_copy();
    auto run = [&](const string &phase, vector<string> command, bool resolve = false) {
        verify();
        verify_copy();
        command.insert(command.end(), { "--project", copy });
        if (!resolve) command.push_back("--locked");
        if (!resolve || offline) command.push_back("--offline");
        auto result = RunProcess(command, cwd, false, stderr);
        if (!result.started) throw CompileError { result.output };
        if (ferror(stderr)) throw CompileError { "cannot forward upgrade diagnostics" };
        UpgradeReport(cat(phase, result.code ? ": failed" : ": passed"));
        verify();
        if (!resolve) verify_copy();
        return result.code == 0;
    };
    if (!run("resolve", { exe, "lock", "--update", name }, true)) return 1;
    candidate = ReadFileSnapshot(staged);
    if (!candidate) throw CompileError { "missing candidate lock" };
    verify_copy();
    auto updated = ReadProject(copy);
    ProjectResolution next(updated, ProjectResolution::UseLock);
    next.Read();
    UpgradeReport("candidate " + UpgradeSelection(next, name));
    UpgradeChanges(old.previous, next.previous, "application", name);
    UpgradeChanges(old.previous_tests, next.previous_tests, "tests", name);
    auto id = work.ReviewId(name, *manifest, *before, *candidate);
    if (!apply.empty() && apply != id) throw CompileError { "candidate or inputs changed: preview again" };
    if (!run("check", { exe, "check" })) return 1;
    if (!run("build", { exe, "build", "-o", (work.dir / "application").generic_string() })) return 1;
    auto entries = ProjectTestsIn(cwd);
    if (entries.empty()) {
        UpgradeReport("unverified: no tests found, not applied");
        return apply.empty() ? 0 : 1;
    }
    auto verify_sources = [&] {
        if (ProjectTestsIn(cwd) != entries || ProjectTestsIn(root) != entries)
            throw CompileError { "test list changed during upgrade" };
        work.VerifySources();
    };
    auto tests = [&](const string &backend) {
        vector<string> command { exe, "test", "--" + backend };
        if (timeout_ms) command.insert(command.end(), { "--timeout-ms", to_string(timeout_ms) });
        auto passed = run("test " + backend, std::move(command));
        verify_sources();
        return passed;
    };
    // Native tests must not inherit files produced by JIT tests.
    auto tree = work.dir / "tree";
    auto native_copy = tree / "native" / filesystem::path(copy).lexically_relative(tree / "jit");
    work.CopyTree(tree / "jit", tree / "native");
    bool jit = tests("jit");
    copy = native_copy.generic_string();
    cwd = DirOf(copy);
    staged = cwd + "bit.lock";
    bool native = tests("native");
    if (!jit || !native) return 1;
    if (*candidate == *before) {
        UpgradeReport("already locked: no changes");
        return 0;
    }
    if (apply.empty()) {
        UpgradeReport("preview " + id + "\nverified: rerun with --apply " + id + " to replace bit.lock");
        return 0;
    }
    // Don't hold the project writer lock during network access or tests.
    FileLock guard(root + ".bit.lock.guard", "waiting for bit lock");
    CheckProjectEdit(path);
    verify_sources();
    verify_copy();
    verify();
    if (!sunbit_write_file_atomic(lock.c_str(), candidate->data(), candidate->size()))
        throw CompileError { cat("could not atomically write ", lock) };
    UpgradeReport("applied " + id);
    return 0;
} catch (const CompileError &e) {
    fprintf(stderr, "bit upgrade: %s\n", e.msg.c_str());
    return 1;
} catch (const filesystem::filesystem_error &e) {
    fprintf(stderr, "bit upgrade: %s\n", e.what());
    return 1;
}

}  // namespace goose
