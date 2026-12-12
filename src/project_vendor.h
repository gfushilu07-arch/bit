// A locked export uses exactly the application and test graph traversal of
// bit fetch. No registry lookup, second version selector or cache slot scan.
#pragma once
#include "vendor.h"

namespace goose {

struct ProjectVendor {
    string path, output, manifest;

    explicit ProjectVendor(const vector<string> &args) {
        bool locked = false;
        for (size_t i = 0; i < args.size(); ++i) {
            auto &arg = args[i];
            if (arg == "--locked" && !locked) { locked = true; continue; }
            if (arg == "--offline") { package_nofetch = true; continue; }
            if (arg == "--project" || arg == "--output") {
                auto &target = arg == "--project" ? path : output;
                if (target.empty() && i + 1 < args.size() && !args[i + 1].empty() && args[i + 1][0] != '-') {
                    target = args[++i];
                    continue;
                }
            }
            throw CompileError { cat("invalid or repeated argument ", arg, " (see bit help vendor)") };
        }
        if (!locked) throw CompileError { "requires --locked (see bit help vendor)" };
        path = ForwardSlashes(AbsolutePath(path.empty() ? "bit.project" : path));
        auto input = ReadFileSnapshot(path);
        if (!input) throw CompileError { cat("cannot read project manifest: ", path) };
        manifest = std::move(*input);
        namespace fs = filesystem;
        auto dir = (fs::path(path).parent_path() / (output.empty() ? "vendor" : output)).lexically_normal();
        if (!dir.has_filename() && dir != dir.root_path()) dir = dir.parent_path();
        if (!dir.is_absolute() || dir == dir.root_path() || dir.filename() == ".bit.lock.guard" ||
            dir.filename() == ".bit.edit.pending")
            throw CompileError { cat("invalid vendor destination ", dir.string()) };
        output = dir.generic_string();
        SetEnvVar("GIT_NO_LAZY_FETCH", "1");
    }

    void Publish(const ProjectResolution &resolution, const ProjectLock &combined,
                 const Ast &ast, const Ast *tests, const string &synthetic) const {
        map<string, string> checkouts;
        auto collect = [&](const Ast &program) {
            for (auto &pkg : program.packages)
                if (!pkg.cachekey.empty()) checkouts.emplace(pkg.name, pkg.root);
        };
        collect(ast);
        if (tests) collect(*tests);
        vector<VendorRoot> roots;
        auto parent = filesystem::weakly_canonical(filesystem::path(output).parent_path());
        for (auto &[name, node] : combined.packages) {
            if (node.url.empty()) continue;
            auto found = checkouts.find(name);
            if (found == checkouts.end() || GitObjectFormat(node.commit).empty())
                throw CompileError { cat("missing locked checkout for ", name, ": run bit fetch") };
            auto root = filesystem::canonical(found->second);
            for (auto p = parent; p != p.root_path(); p = p.parent_path())
                if (filesystem::exists(p) && filesystem::equivalent(p, root))
                    throw CompileError { cat("cannot export inside the checkout for ", name, ": choose another --output DIR") };
            roots.push_back({ name, node.commit, found->second });
        }
        optional<FileLock> guard;
        auto verify = [&] {
            CheckProjectEdit(path);
            if (ReadFileSnapshot(path) != manifest || ReadFileSnapshot(resolution.lockfile) != resolution.original)
                throw CompileError { cat("manifest or lock changed during export at ", path, ": retry bit vendor --locked") };
            ProjectResolution::VerifySources(ast);
            if (tests) ProjectResolution::VerifySources(*tests, synthetic);
        };
        verify();
        ExportVendor(output, *resolution.original, roots, roots.empty() ? "" : ProjectGit(), [&] {
            if (!guard) guard.emplace(DirOf(path) + ".bit.lock.guard", "waiting to publish vendor directory");
            verify();
        });
        printf("verified %zu locked packages in %s\n", roots.size(), output.c_str());
    }
};

}  // namespace goose
