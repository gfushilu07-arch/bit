// The compiler owns the language checks. Only the optional author commands
// start the registry helper, which owns the Git snapshot and signing policy.
#pragma once

namespace goose {

// The helper materializes only these regular blobs in an empty directory.
// Parse the entry in isolation: ParseProgram would follow imports and may
// fetch dependencies. No build, lock, plugin, or user test runs here.
inline string InspectPublication(const string &dir, const string &name) {
    auto root = PackageDir(dir);
    auto entry = root + name + ".goose";
    if (PathExists(root + "bit.project")) {
        auto project = ReadProject(root + "bit.project", {}, ProjectFiles::ManifestOnly);
        if (project.name != name || project.entry != entry)
            throw CompileError { cat("bit.project must name ", name, " and select ", name, ".goose") };
    }
    Ast ast;
    ast.sink = [](const Diagnostic &) {};
    ast.sources.emplace_back(entry, make_unique<string>());
    auto &text = *ast.sources[0].second;
    if (!LoadSource(entry, text) || text.find('\0') != string::npos)
        throw CompileError { "invalid package entry" };
    Parser parser(ast, ast.sources[0].first, text, 0);
    parser.ParseTop();
    if (!ast.errors.empty()) throw CompileError { ast.errors.front().text };

    Package package { name, root, false };
    LoadSidecar(package, false);
    JsonOut out;
    out.BeginObject();
    out.Key("hostLibraries");
    out.BeginArray();
    for (auto &lib : package.clibs) out.Str(lib);
    for (auto &lib : package.dylibs) out.Str(lib.name);
    out.EndArray();
    out.Member("cmakeTarget", package.cmake_target);
    out.Member("extern", std::any_of(ast.functions.begin(), ast.functions.end(),
                                    [](auto fn) { return fn->isextern; }));
    out.EndObject();
    return out.s;
}

inline int RunProposal(const string &exe, const string &verb, const vector<string> &args) try {
    if (args.empty() || !RegistryName(args[0]) || !ProjectImportName(args[0]))
        throw CompileError { "expected a lowercase, non-reserved package name" };
    map<string, string> options;
    for (size_t i = 1; i < args.size(); ++i) {
        auto &key = args[i];
        if (options.contains(key)) throw CompileError { "duplicate proposal option" };
        if (key == "--dry-run") options[key] = "yes";
        else if ((key == "--index" || key == "--version" || key == "--prepare" ||
                  (verb == "publish" && (key == "--source" || key == "--rev"))) &&
                 i + 1 < args.size() && !args[i + 1].empty() && args[i + 1][0] != '-')
            options[key] = args[++i];
        else throw CompileError { cat("invalid argument (see bit help ", verb, ")") };
    }
    if (options.contains("--dry-run") == options.contains("--prepare"))
        throw CompileError { "choose exactly one of --dry-run and --prepare DIR" };
    if (!ReleaseVersion(options["--version"])) throw CompileError { "expected --version MAJOR.MINOR.PATCH" };
    if (!MirrorUrl(options["--index"]) || (verb == "publish" && !MirrorUrl(options["--source"])))
        throw CompileError { "expected canonical public HTTPS URLs for the index and source" };
    if (verb == "publish" && GitObjectFormat(options["--rev"]).empty())
        throw CompileError { "expected --rev with a full lowercase Git commit ID" };

    auto script = DirOf(exe) + "scripts/registry_proposal.py";
    if (!IsAbsoluteSource(script) || !PathExists(script))
        throw CompileError { "missing scripts/registry_proposal.py beside bit. Install the complete toolchain" };
#ifdef _WIN32
    auto python = FindOnPath("python");
#else
    auto python = FindOnPath("python3");
#endif
    if (python.empty()) throw CompileError { "Python 3 is required for registry proposals" };
    string report;
    RunProcessSession({ python, "-I", "-B", "-u", script, verb, args[0], options["--version"],
                        options["--index"], options["--source"], options["--rev"], options["--prepare"] },
        [&](FILE *in, FILE *out) {
            // Each request and reply occupies one JSON line, including paths
            // with whitespace. A failed inspection lets the helper clean up.
            string line;
            for (int c; (c = fgetc(out)) != EOF;) {
                if (c != '\n') { line += (char)c; continue; }
                auto message = ParseJson(line);
                line.clear();
                if (message.Get("report")) { report = message.Str("report"); continue; }
                string reply;
                try {
                    if (message.Get("inspect")) reply = InspectPublication(message.Str("inspect"), args[0]);
                    else if (message.Get("ready")) reply = "{\"ok\":true}";
                    else throw CompileError { "unexpected registry helper request" };
                } catch (const CompileError &error) {
                    JsonOut failure;
                    failure.BeginObject();
                    failure.Member("error", error.msg);
                    failure.EndObject();
                    reply = failure.s;
                }
                fprintf(in, "%s\n", reply.c_str());
                fflush(in);
            }
        });
    if (report.empty()) throw CompileError { "missing registry proposal report" };
    puts(report.c_str());
    return 0;
} catch (const CompileError &error) {
    fprintf(stderr, "bit %s: %s\n", verb.c_str(), error.msg.c_str());
    return 1;
}

}  // namespace goose
