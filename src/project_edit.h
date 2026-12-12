// Sunbit dependency declarations. Edit only the affected tokens, resolve the
// result in memory and publish the manifest and lock under one writer guard.
#pragma once

namespace goose {

struct ManifestEditor {
    const string &text;
    BuildFile file;
    string newline, extra;
    struct Change { size_t start, end; string value; };
    vector<Change> changes;

    explicit ManifestEditor(const ProjectManifest &project)
        : text(project.contents), file(ParseBuildFile(project.path, text)),
          newline(text.find("\r\n") == string::npos ? "\n" : "\r\n") {}

    static string Quote(const string &s) {
        string result;
        EscapeString(result, s, '"');
        return result;
    }

    void Require(int format) {
        auto &value = *file.Get("format");
        if (value.i < format) changes.push_back({value.start, value.end, to_string(format)});
    }

    void Add(const string &key, const string &row) {
        auto list = file.Get(key);
        if (!list) {
            if (extra.empty() && !text.ends_with('\n')) extra += newline;
            Append(extra, key, " = [", row, "];", newline);
            return;
        }
        size_t close = list->end - 1;
        auto last = list->list.empty() ? nullptr : &list->list.back();
        bool trailing = last && last->comma != string::npos;
        if (last && !trailing) changes.push_back({last->end, last->end, ","});
        auto line = text.rfind('\n', close) + 1;
        bool multiline = line > list->start && text.find_first_not_of(" \t", line) == close;
        string entry;
        if (multiline) {
            auto start = last ? text.rfind('\n', last->start) + 1 : 0;
            entry = last && text.find_first_not_of(" \t", start) == last->start
                ? text.substr(start, last->start - start) : text.substr(line, close - line) + "    ";
        } else if (last) entry = " ";
        Append(entry, row, trailing ? "," : "", multiline ? newline : "");
        auto at = multiline ? line : close;
        changes.push_back({at, at, std::move(entry)});
    }

    void Remove(const string &name) {
        for (auto key : {"paths", "git", "releases", "test_packages"}) {
            auto rows = file.Get(key);
            if (!rows) continue;
            for (size_t i = 0; i < rows->list.size(); ++i) {
                const auto &row = rows->list[i];
                if ((row.kind == BuildValue::LIST ? row.list.front().s : row.s) != name) continue;
                // A comment may even sit between a name and its source.
                // Drop just the tokens in that case, including inner commas.
                if (row.kind == BuildValue::LIST && (text.find('\n', row.start) < row.end ||
                                                    text.find("/*", row.start) < row.end)) {
                    changes.push_back({row.start, row.start + 1, ""});
                    for (const auto &value : row.list) {
                        changes.push_back({value.start, value.end, ""});
                        if (value.comma != string::npos) changes.push_back({value.comma, value.comma + 1, ""});
                    }
                    changes.push_back({row.end - 1, row.end, ""});
                } else changes.push_back({row.start, row.end, ""});
                if (row.comma != string::npos) {
                    auto end = row.comma + 1;
                    if (i + 1 < rows->list.size() && text[end] == ' ') ++end;
                    changes.push_back({row.comma, end, ""});
                } else if (i) {
                    auto comma = rows->list[i - 1].comma;
                    changes.push_back({comma, comma + (text[comma + 1] == ' ' ? 2 : 1), ""});
                }
            }
        }
    }

    string Finish() {
        // For an inline list without a trailing comma the new comma and
        // the new row have the same insertion point. Keep their order.
        stable_sort(changes.begin(), changes.end(), [](const Change &a, const Change &b) {
            return a.start < b.start;
        });
        string result;
        size_t at = 0;
        for (const auto &c : changes) {
            result.append(text, at, c.start - at);
            result += c.value;
            at = c.end;
        }
        result.append(text, at);
        return result + extra;
    }
};

struct ProjectEdit {
    string path, name, before, after;
    optional<string> old_lock;
    bool adding;
    map<string, string> options;

    ProjectEdit(bool add, const vector<string> &args) : adding(add) {
        for (size_t i = 0; i < args.size(); ++i) {
            string key = args[i];
            if (key == "--offline" || (add && key == "--test")) {
                if (!options.emplace(key, "").second) throw CompileError { cat("repeated option ", key) };
            } else if (key == "--project" || (add && (key == "--path" || key == "--git" || key == "--rev" ||
                       key == "--registry" || key == "--index" || key == "--version"))) {
                if (++i == args.size() || args[i].empty() || args[i].front() == '-' || !options.emplace(key, args[i]).second)
                    throw CompileError { cat("missing or repeated ", key, " value") };
            } else if (name.empty() && !key.empty() && key.front() != '-') name = key;
            else throw CompileError { cat("unexpected argument ", key) };
        }
        if (name.empty()) throw CompileError { "expected a package name" };
        path = ForwardSlashes(AbsolutePath(options.contains("--project") ? options.at("--project") : "bit.project"));
        package_nofetch = options.contains("--offline");
    }

    void Declare(ManifestEditor &editor) {
        bool local = options.contains("--path"), git = options.contains("--git"), registry = options.contains("--registry");
        if (local + git + registry != 1 || git != options.contains("--rev") ||
            registry != options.contains("--version") || (!registry && options.contains("--index")))
            throw CompileError { "choose --path DIR, --git URL --rev COMMIT, or --registry ALIAS --version VERSION [--index URL]" };
        auto quote = ManifestEditor::Quote;
        auto prefix = "[" + quote(name) + ", ";
        bool test = options.contains("--test");
        int format = test ? 3 : 1;
        if (local) editor.Add("paths", prefix + quote(options.at("--path")) + "]");
        if (git) {
            auto &revision = options.at("--rev");
            if (GitObjectFormat(revision).empty()) throw CompileError { "--rev requires a full lowercase Git commit ID" };
            editor.Add("git", prefix + quote(options.at("--git")) + ", " + quote(revision) + "]");
        }
        if (registry) {
            auto &alias = options.at("--registry"), &version = options.at("--version");
            format = test || version.front() == '^' || version.front() == '~' ? 3 : 2;
            if (options.contains("--index")) {
                auto &url = options.at("--index");
                bool known = false;
                if (auto rows = editor.file.Get("registries")) {
                    for (auto &row : rows->list) {
                        if (row.list[0].s != alias) continue;
                        if (row.list[1].s != url) throw CompileError { cat("different index already declared for ", alias) };
                        known = true;
                    }
                }
                if (!known) editor.Add("registries", "[" + quote(alias) + ", " + quote(url) + "]");
            }
            editor.Add("releases", prefix + quote(alias) + ", " + quote(version) + "]");
        }
        if (test) editor.Add("test_packages", quote(name));
        editor.Require(format);
    }

    ProjectManifest Prepare() {
        namespace fs = filesystem;
        auto lock = DirOf(path) + "bit.lock";
        CheckProjectEdit(path);
        if (!fs::is_regular_file(fs::symlink_status(path)) || fs::is_symlink(fs::symlink_status(lock)) ||
            path == lock || path == DirOf(path) + ".bit.lock.guard" || path.ends_with(".goose"))
            throw CompileError { "expected a regular project manifest and a separate, non-symlink lock" };
        auto input = ReadFileSnapshot(path);
        if (!input) throw CompileError { cat("cannot read ", path) };
        before = std::move(*input);
        old_lock = ReadFileSnapshot(lock);
        auto read = [&](const string &data) {
            return ReadProject(path, [&](const string &file) { return file == path ? &data : nullptr; });
        };
        auto original = read(before);
        if (original.packages.contains(name) == adding)
            throw CompileError { cat(adding ? "package already declared: " : "unknown package: ", name) };
        ManifestEditor editor(original);
        if (adding) Declare(editor);
        else editor.Remove(name);
        // ReadProject strips the UTF-8 BOM for the lexer only.
        after = before.substr(0, before.size() - original.contents.size()) + editor.Finish();
        return read(after);
    }

    // Real test files are not lock roots. Resolve them against the candidate
    // as bit test would, so removing the synthetic test grant cannot hide a use.
    map<string, string> test_sources;
    vector<string> entries;
    bool CheckTests(const ProjectManifest &project, const ProjectLock &app, const ProjectLock &combined,
                    const vector<string> &stdlibdirs, const string &exedir) {
        if (adding) return true;
        auto root = DirOf(path);
        entries = ProjectTestsIn(root);
        for (auto &entry : entries) {
            auto ast = make_unique<Ast>();
            ProjectResolution scope(project, ProjectResolution::TestLock);
            scope.removing = name;
            scope.previous = combined;
            scope.application_inputs = &app;
            scope.SetTestImports(app);
            ParseProgram(*ast, root + "tests/" + entry, stdlibdirs, exedir, {}, &project, &scope);
            if (!ast->errors.empty()) return false;
            scope.VerifyGraph();
            for (auto &[file, source] : ast->sources) {
                auto [it, inserted] = test_sources.try_emplace(file, std::move(*source));
                if (!inserted && it->second != *source) throw CompileError { cat("test source changed: ", file) };
            }
        }
        return true;
    }

    static void Write(const string &file, const string &data) {
        if (!sunbit_write_file_atomic(file.c_str(), data.data(), data.size()))
            throw CompileError { cat("could not atomically write ", file) };
    }

    static void RestoreLock(const string &lock, const optional<string> &old) {
        if (old) Write(lock, *old);
        else filesystem::remove(lock);
    }

    // A journal can only refer to this manifest and its adjacent bit.lock.
    // Manifest publication commits the pair. Before that point only the lock
    // may need undoing. Never replace an independent edit during recovery.
    static void Recover(const string &manifest) {
        auto journal = ProjectEditJournal(manifest), lock = DirOf(manifest) + "bit.lock";
        auto bytes = ReadFileSnapshot(journal);
        if (!bytes) throw CompileError { "no interrupted dependency edit to recover" };
        vector<string> fields;
        for (size_t i = 0; i < bytes->size();) {
            auto end = bytes->find('\0', i);
            if (end == string::npos || fields.size() == 6)
                throw CompileError { cat("invalid dependency edit journal: ", journal) };
            fields.push_back(bytes->substr(i, end - i));
            i = end + 1;
        }
        if (fields.size() != 6 || fields[0] != "sunbit-edit-v1" ||
            fields[1] != BaseName(manifest) || fields[2].empty() || fields[3].empty() || fields[5].empty())
            throw CompileError { cat("invalid journal or different manifest: ", journal) };
        auto current = ReadFileSnapshot(manifest), now = ReadFileSnapshot(lock);
        optional<string> old;
        if (!fields[4].empty()) old = fields[4];
        if (current == fields[2] && now == fields[5]) {
            RestoreLock(lock, old);
        } else if (!(current == fields[2] && now == old) && !(current == fields[3] && now == fields[5])) {
            throw CompileError { cat("manifest or lock independently changed, review ", journal, " before recovery") };
        }
        filesystem::remove(journal);
    }

    void Publish(const string &next) const {
        auto root = DirOf(path), lock = root + "bit.lock", journal = ProjectEditJournal(path);
        CheckProjectEdit(path);
        if (!adding && ProjectTestsIn(root) != entries) throw CompileError { "test list changed during removal" };
        for (auto &[file, snapshot] : test_sources) ProjectResolution::VerifySource(file, snapshot);
        auto verify = [&](const auto &expected) {
            if (ReadFileSnapshot(path) != before || ReadFileSnapshot(lock) != expected)
                throw CompileError { "manifest or lock changed during dependency edit: retry" };
        };
        verify(old_lock);
        if (old_lock == next) return Write(path, after);
        // All fields are NUL-free. An empty old lock denotes an absent file.
        // An existing empty file would already have failed lock decoding.
        string data;
        auto field = [&](string_view value) { data += value; data += '\0'; };
        field("sunbit-edit-v1");
        field(BaseName(path));
        field(before);
        field(after);
        field(old_lock ? string_view(*old_lock) : string_view());
        field(next);
        Write(journal, data);
        bool replaced = false;
        try {
            verify(old_lock);
            Write(lock, next);
            replaced = true;
            verify(next);
            Write(path, after);
        } catch (...) {
            // A live writer knows the manifest was never committed. Undo
            // only our lock, even if an editor has since saved the manifest.
            if (replaced && ReadFileSnapshot(lock) == next) RestoreLock(lock, old_lock);
            filesystem::remove(journal);
            throw;
        }
        filesystem::remove(journal);
    }
};

}  // namespace goose
