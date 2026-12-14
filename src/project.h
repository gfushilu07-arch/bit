// Sunbit project input shared by the command line and workspace analysis.
#pragma once

namespace goose {

struct ProjectPackage {
    PackageSource source;
    int line;
    string registry, version;  // Index URL and manifest version requirement.
};

struct ProjectManifest {
    string path, name, entry, contents;
    map<string, ProjectPackage> packages;
    set<string> test_packages;
    map<string, string> registries;
};

// The manifest and a generated library entry must use the same spelling
// that the parser accepts after "import", including keyword exclusions.
inline bool ProjectImportName(const string &name) {
    return !name.empty() && IsIdentStart(name.front()) &&
           std::all_of(name.begin(), name.end(), IsIdentCont) &&
           Lexer("<package>", name.c_str()).tok == T_IDENT;
}

// The lock is versioned. HTTP userinfo can be a token even without a
// password; an SSH login such as ssh://git@host is a transport identity.
inline bool ProjectUrlHasCredentials(const string &url) {
    auto scheme = url.find("://");
    if (scheme == string::npos) return false;
    auto start = scheme + 3;
    auto authority = url.substr(start, url.find_first_of("/?#", start) - start);
    auto at = authority.rfind('@');
    if (at == string::npos) return false;
    auto protocol = url.substr(0, scheme);
    for (char &c : protocol) c = (char)tolower((unsigned char)c);
    return protocol != "ssh" || authority.substr(0, at).find(':') != string::npos;
}

inline bool RegistryName(const string &name) {
    return !name.empty() && name[0] >= 'a' && name[0] <= 'z' &&
           std::all_of(name.begin(), name.end(), [](char c) {
               return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
           });
}

inline bool ReleaseVersion(const string &version) {
    size_t at = 0;
    for (int part = 0; part < 3; ++part) {
        size_t start = at;
        while (at < version.size() && version[at] >= '0' && version[at] <= '9') ++at;
        if (at == start || (at > start + 1 && version[start] == '0')) return false;
        if (part < 2 && (at == version.size() || version[at++] != '.')) return false;
    }
    return at == version.size();
}

// The index admits unbounded decimal components. Compare by length before
// digits so selection never depends on machine integer width.
inline int CompareReleaseVersions(string_view left, string_view right, int parts = 3) {
    for (int i = 0; i < parts; ++i) {
        auto a = left.substr(0, left.find('.')), b = right.substr(0, right.find('.'));
        if (a.size() != b.size()) return a.size() < b.size() ? -1 : 1;
        if (int cmp = a.compare(b)) return cmp;
        left.remove_prefix(std::min(left.size(), a.size() + 1));
        right.remove_prefix(std::min(right.size(), b.size() + 1));
    }
    return 0;
}

inline bool MatchesRelease(const string &requirement, const string &version) {
    if (requirement.front() != '^' && requirement.front() != '~') return requirement == version;
    auto floor = string_view(requirement).substr(1);
    int fixed = requirement.front() == '~' ? 2 : !floor.starts_with("0.") ? 1 :
                !floor.starts_with("0.0.") ? 2 : 3;
    return CompareReleaseVersions(version, floor) >= 0 && CompareReleaseVersions(version, floor, fixed) == 0;
}

// Index-published locations are data. Only accept explicit Git transport URLs.
inline bool RegistryUrl(const string &url) {
    auto scheme = url.find("://");
    if (scheme == string::npos || url.size() <= scheme + 3 || ProjectUrlHasCredentials(url) ||
        std::any_of(url.begin(), url.end(), [](unsigned char c) { return c <= ' ' || c == 127; })) return false;
    auto protocol = url.substr(0, scheme);
    return protocol == "file" || protocol == "https" || protocol == "http" || protocol == "ssh" || protocol == "git";
}

enum class ProjectFiles { RequireEntry, ManifestOnly };

inline string ProjectEditJournal(const string &manifest) {
    return DirOf(manifest) + ".bit.edit.pending";
}

inline void CheckProjectEdit(const string &manifest) {
    if (PathExists(ProjectEditJournal(manifest)))
        throw CompileError { cat("unfinished dependency edit in ", DirOf(manifest),
                                 ": wait for the writer or run bit lock --recover --project ", manifest) };
}

inline ProjectManifest ReadProject(const string &path, const SourceProvider &sources = {},
                                   ProjectFiles files = ProjectFiles::RequireEntry) try {
    ProjectManifest project;
    project.path = ForwardSlashes(AbsolutePath(path));
    CheckProjectEdit(project.path);
    if (auto overlay = sources ? sources(project.path) : nullptr) {
        project.contents = *overlay;
        StripBom(project.contents);
    } else if (!LoadSource(project.path, project.contents))
        throw CompileError { cat("cannot read project manifest: ", project.path) };
    auto file = ParseBuildFile(project.path, project.contents);
    auto required = [&](const string &key) -> const BuildValue & {
        auto value = file.Get(key);
        if (!value) throw CompileError { cat(file.path, ": missing project key ", key) };
        return *value;
    };
    auto problem = [&](const BuildValue &at, const string &message) {
        Diagnostic d;
        d.where.line = at.line;
        d.message = message;
        d.text = RenderDiagnostic(d, file.path, {});
        return CompileError { d.text, { d } };
    };
    auto text = [&](const BuildValue &value, const string &key) -> const string & {
        if (value.kind != BuildValue::STR || value.s.empty() || value.s.find('\0') != string::npos)
            throw problem(value, cat(key, " requires a nonempty string without NUL bytes"));
        return value.s;
    };
    auto relative = [&](const BuildValue &value, const string &key) {
        auto name = ProjectSlashes(text(value, key));
        if (IsAbsoluteSource(name)) throw problem(value, cat(key, " requires a relative path"));
        return name;
    };
    auto &format = required("format");
    if (format.kind != BuildValue::INT || format.i < 1 || format.i > 3)
        throw problem(format, "unsupported project format (expected 1, 2 or 3)");
    if (format.i == 1) file.CheckKeys({ "format", "name", "entry", "paths", "git" });
    else if (format.i == 2) file.CheckKeys({ "format", "name", "entry", "paths", "git", "registries", "releases" });
    else file.CheckKeys({ "format", "name", "entry", "paths", "git", "registries", "releases", "test_packages" });
    auto &registries = project.registries;
    if (auto rows = file.Get("registries")) {
        if (rows->kind != BuildValue::LIST) throw problem(*rows, "registries must be a list");
        for (auto &row : rows->list) {
            if (row.kind != BuildValue::LIST || row.list.size() != 2)
                throw problem(row, "registries entries are [alias, index URL]");
            auto &alias = text(row.list[0], "registry alias");
            if (!RegistryName(alias)) throw problem(row, "invalid registry alias");
            auto &url = text(row.list[1], "registry URL");
            if (!RegistryUrl(url)) throw problem(row, "expected a Git transport URL without embedded credentials");
            if (!registries.emplace(alias, url).second) throw problem(row, cat("duplicate registry alias: ", alias));
        }
    }
    project.name = text(required("name"), "name");
    auto dir = filesystem::path(file.path).parent_path();
    auto &entry = required("entry");
    project.entry = (dir / relative(entry, "entry")).lexically_normal().generic_string();
    std::error_code ec;
    if (files == ProjectFiles::RequireEntry && !(sources && sources(project.entry)) &&
        !filesystem::is_regular_file(project.entry, ec))
        throw problem(entry, cat("entry is not a source file: ", project.entry));
    for (auto &item : file.order) {
        auto &key = item.name;
        if (key != "paths" && key != "git" && key != "releases") continue;
        auto &rows = *file.Get(key);
        if (rows.kind != BuildValue::LIST) throw problem(rows, cat(key, " must be a list"));
        bool local = key == "paths";
        for (auto &row : rows.list) {
            if (row.kind != BuildValue::LIST || row.list.size() != (local ? 2u : 3u))
                throw problem(row, local ? "paths entries are [package name, relative directory]"
                                         : key == "releases" ? "releases entries are [package name, registry alias, version requirement]"
                                         : "git entries are [package name, repository, ref]");
            auto &name = text(row.list[0], "package name");
            if (!ProjectImportName(name))
                throw problem(row, cat("invalid import name in ", key, ": ", name));
            ProjectPackage package { {}, row.line };
            auto &source = package.source;
            if (local) {
                source.text = relative(row.list[1], "paths");
                source.ispath = true;
                source.dir = PackageDir((dir / source.text).string());
            } else if (key == "releases") {
                if (!RegistryName(name)) throw problem(row, "registry package names must be lowercase ASCII import names");
                auto &alias = text(row.list[1], "registry alias");
                auto registry = registries.find(alias);
                if (registry == registries.end()) throw problem(row, cat("unknown registry alias: ", alias));
                package.registry = registry->second;
                package.version = text(row.list[2], "release version");
                bool range = format.i >= 3 && (package.version.front() == '^' || package.version.front() == '~');
                if (!ReleaseVersion(range ? package.version.substr(1) : package.version))
                    throw problem(row, format.i < 3 ? "expected an exact three-part release version"
                                                   : "expected a three-part release version, optionally prefixed by ^ or ~");
                source.text = cat(alias, "/", name, "@", package.version);
            } else {
                auto &repo = text(row.list[1], "git repository");
                auto &ref = text(row.list[2], "git ref");
                if (ProjectUrlHasCredentials(repo))
                    throw problem(row, cat("use a Git credential helper or SSH agent for ", name));
                try {
                    source = GitPackageSource(repo, ref);
                } catch (CompileError &e) {
                    throw problem(row, e.msg);
                }
            }
            if (!project.packages.emplace(name, std::move(package)).second)
                throw problem(row, cat("duplicate package in ", key, ": ", name));
        }
    }
    if (auto tests = file.Get("test_packages")) {
        if (tests->kind != BuildValue::LIST) throw problem(*tests, "test_packages must be a list of package names");
        for (auto &value : tests->list) {
            auto &name = text(value, "test package name");
            if (!project.packages.contains(name)) throw problem(value, cat("undeclared test package: ", name));
            if (!project.test_packages.insert(name).second) throw problem(value, cat("duplicate test package: ", name));
        }
    }
    return project;
} catch (CompileError &e) {
    // A test entry and the application can report the same manifest error.
    // Both must use the manifest's URI and its own source coordinates.
    if (e.diags.empty()) {
        Diagnostic d;
        d.text = d.message = e.msg;
        e.diags.push_back(std::move(d));
    }
    for (auto &d : e.diags) d.externalfile = path;
    throw;
}

}  // namespace goose
