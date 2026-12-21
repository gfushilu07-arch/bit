// Goose compiler — the language server's workspace (docs/design/
// language_server.md §4): the documents the editor has open, served to the
// compiler before the disk; the roots, which are the programs analyzed
// (the entry files the editor configured, and the open files none of
// those reaches); when each is analyzed again; and the diagnostics
// published for a root's files.
#pragma once

namespace goose {

struct ProjectInputs;

// In main.cpp.
vector<string> StdlibDirs(const string &stdlibdir, const string &exe);
void ParseProgram(Ast &ast, const string &rootpath, const vector<string> &stdlibdirs,
                  const string &exedir, const SourceProvider &sources = {},
                  const ProjectManifest *project = nullptr, ProjectResolution *resolution = nullptr,
                  ProjectInputs *inputs = nullptr);
int RunOnCompilerStack(const function<int()> &fn);

// The client can restart its numbering after a close. Only the local
// revision identifies a particular buffer across all roots (zero for disk).
struct DocumentStamp {
    uint64_t revision = 0;
    optional<int> version;
};

struct Document {
    string path;        // Canonical.
    string text;
    DocumentStamp stamp;
};

// A diagnostic as the protocol's JSON. Its key, the range, severity and
// message it starts with, is what two roots' reports of one error in a
// file both reach share; the related lines after it, an instantiation
// chain, may differ by root.
struct PublishedDiagnostic {
    string json;
    size_t keylen = 0;
    string_view Key() const { return string_view(json).substr(0, keylen); }
};

struct FileDiagnostics {
    DocumentStamp stamp;
    vector<PublishedDiagnostic> items;
};

struct Root {
    string path, key;               // CanonicalPath and PathKey.
    bool configured = false;        // An entry file the editor configured, else an open file.
    bool project = false;           // path identifies a workspace folder's manifest.
    string testmanifest;            // Manifest of a tests/NAME_test.goose entry in a workspace folder.
    string lockkey;
    string vendorkey;               // Watch proofs and unimported files too.
    string entrykey;                // Actual entry of the last project analysis.
    bool stale = false;             // Queries retained an older tree after a failed analysis.
    bool incomplete = false;        // Retry on file creation when a dependency was missing.
    unique_ptr<Analysis> analysis;  // The latest that got past resolution, which queries read.
    set<string> files;              // Keys of the files the latest attempt reached.
    // A missing local module can later override a standard-library match.
    // Lookup candidates invalidate this root but do not make it own a file.
    set<string> candidates;
    // The diagnostics the latest attempt gave each file it reached, by
    // URI, an empty list for one it found none in.
    map<string, FileDiagnostics> published;
    bool dirty = true;
    chrono::steady_clock::time_point due;

    // Whether the root is the file or its latest attempt reached it.
    bool Reaches(const string &k) const { return k == key || k == entrykey || k == lockkey || files.count(k) > 0; }
    bool UsesProjectLock() const { return project || !testmanifest.empty(); }
    bool WatchesVendor(const string &k) const {
        return !vendorkey.empty() && (k == vendorkey || (k.starts_with(vendorkey) && k[vendorkey.size()] == '/'));
    }
};

struct Workspace {
    Transport &rpc;
    string exe;
    string startup_stdlib;
    vector<string> stdlibdirs;
    map<string, Document> open;     // By PathKey.
    uint64_t revision = 0;
    bool versionSupport = false;
    vector<unique_ptr<Root>> roots;
    map<string, string> manifests;  // Candidate manifest paths in explicitly selected folders.
    string vendored;                // Resolve anew against each workspace manifest.
    bool bad_vendor_option = false;
    map<string, string> entries;    // Explicit source entries, including ones a project already checks.
    // The commands the client runs itself, which code lenses may name: the
    // protocol has no way to ask, so its initialization options list them
    // (`commands`).
    set<string> clientcommands;
    // The refresh requests the client takes (`workspace/codeLens/refresh`,
    // `workspace/semanticTokens/refresh`, `workspace/inlayHint/refresh`),
    // and the id of the last request the server sent.
    vector<string> refreshes;
    int64_t requests = 0;
    // How long after the last change to a root's files it is analyzed again.
    static constexpr int DEBOUNCE_MS = 150;
    // The analyses let go of, and the thread that frees them (Reap).
    mutex reapm;
    condition_variable reapcv;
    deque<unique_ptr<Analysis>> reapq;
    bool reapstop = false;
    thread reaper;

    Workspace(Transport &r, const string &e, const string &stdlib)
        : rpc(r), exe(e), startup_stdlib(stdlib) {
        stdlibdirs = StdlibDirs(stdlib, exe);
    }

    ~Workspace() {
        {
            lock_guard<mutex> lock(reapm);
            reapstop = true;
        }
        reapcv.notify_all();
        if (reaper.joinable()) reaper.join();
    }

    // Frees an analysis a root no longer reads, on a thread of its own: a
    // large program's tree takes a tenth of the time to free that it took
    // to check, and the requests that follow a root's analysis (the
    // editor's refreshes among them) or a close would otherwise wait for
    // it. The Ast owns everything it frees, so the next analysis can run
    // meanwhile.
    void Reap(unique_ptr<Analysis> old) {
        if (!old) return;
        lock_guard<mutex> lock(reapm);
        reapq.push_back(std::move(old));
        if (!reaper.joinable())
            reaper = thread([this] {
                unique_lock<mutex> lock(reapm);
                for (;;) {
                    reapcv.wait(lock, [&] { return reapstop || !reapq.empty(); });
                    if (reapq.empty()) return;
                    auto a = std::move(reapq.front());
                    reapq.pop_front();
                    lock.unlock();
                    a.reset();
                    lock.lock();
                }
            });
        reapcv.notify_all();
    }

    // The editor's options: `entryFiles`, the programs to analyze, and
    // `stdlib`, the standard library's directory.
    void Configure(const Json *options) {
        if (!options || options->kind != Json::OBJECT) return;
        if (auto setting = options->Get("vendored"); sunbit_driver && setting) {
            bad_vendor_option = false;
            if (setting->kind == Json::BOOL) vendored = setting->b ? "vendor" : "";
            else if (setting->kind == Json::STRING && !setting->str.empty()) vendored = setting->str;
            else bad_vendor_option = true;
        }
        // Omitted settings leave the override alone. Clearing it restores
        // the command line (or the normal environment and installation lookup).
        if (auto lib = options->Get("stdlib"); lib && lib->kind == Json::STRING)
            stdlibdirs = StdlibDirs(lib->str.empty() ? startup_stdlib : lib->str, exe);
        if (auto paths = options->Get("entryFiles"); paths && paths->kind == Json::ARRAY) {
            entries.clear();
            for (auto &e : paths->arr) {
                if (e.kind != Json::STRING || e.str.empty()) continue;
                entries.emplace(PathKey(e.str), e.str);
            }
            for (auto &r : roots)
                r->configured = entries.count(r->key) != 0;
            PruneUnreached();
        }
        for (auto &r : roots) Dirty(*r, 0);
    }

    Root *FindRoot(const string &key) {
        for (auto &r : roots) if (r->key == key) return r.get();
        return nullptr;
    }

    Root *AddRoot(const string &path, bool configured) {
        auto r = make_unique<Root>();
        r->path = CanonicalPath(path);
        r->key = PathKey(path);
        r->configured = configured;
        Dirty(*r, 0);
        roots.push_back(std::move(r));
        return roots.back().get();
    }

    void Folder(const string &uri, bool add) {
        if (!sunbit_driver || uri.rfind("file://", 0) != 0) return;
        auto path = (filesystem::path(PathOfUri(uri)) / "bit.project").generic_string();
        auto key = PathKey(path);
        if (add) {
            manifests[key] = path;
            Touch(key);
        } else {
            manifests.erase(key);
            if (auto r = FindRoot(key); r && r->project) RemoveRoot(r);
            PruneUnreached();
        }
    }

    // A root goes; the files it reached keep the diagnostics the other
    // roots reaching them gave.
    void RemoveRoot(Root *root, set<string> *affected = nullptr) {
        auto it = find_if(roots.begin(), roots.end(), [&](const unique_ptr<Root> &r) { return r.get() == root; });
        if (it == roots.end()) return;
        auto gone = std::move(*it);
        roots.erase(it);
        Reap(std::move(gone->analysis));
        for (auto &[uri, diags] : gone->published) {
            if (affected) affected->insert(uri);
            else PublishDiagnostics(uri);
        }
    }

    bool Reached(const string &key) const {
        for (auto &r : roots) if (r->Reaches(key)) return true;
        return false;
    }

    string TestManifest(const string &path) {
        if (manifests.empty() || !path.ends_with("_test.goose")) return {};
        auto file = filesystem::path(path);
        if (!ProjectTestName(file.filename().string())) return {};
        auto dir = file.parent_path();
        auto manifest = manifests.find(PathKey((dir.parent_path() / "bit.project").generic_string()));
        if (manifest == manifests.end() || !FindRoot(manifest->first) ||
            PathKey(dir.generic_string()) != PathKey((dir.parent_path() / "tests").generic_string())) return {};
        // Match CLI discovery, including its exclusion of symlinked entries and directories.
        // A new test can also be analyzed from its editor buffer before its first save.
        std::error_code ec;
        if (!filesystem::is_directory(filesystem::symlink_status(dir, ec))) return {};
        auto status = filesystem::symlink_status(file, ec);
        if (!filesystem::is_regular_file(status) && status.type() != filesystem::file_type::not_found) return {};
        return manifest->second;
    }

    // Every open file no root reaches becomes a root of its own: one just
    // opened, or one whose root went or stopped reaching it.
    void RootOpenFiles() {
        for (auto &[key, path] : entries)
            if (!FindRoot(key) && !IsProjectEntry(key)) AddRoot(path, true);
        for (auto &[key, doc] : open) {
            if (sunbit_driver && (BaseName(doc.path) == "bit.project" || BaseName(doc.path) == "bit.lock")) continue;
            if (!Reached(key) || (!FindRoot(key) && !TestManifest(doc.path).empty())) AddRoot(doc.path, false);
        }
        for (auto &r : roots) {
            if (r->project) continue;
            auto manifest = TestManifest(r->path);
            if (manifest == r->testmanifest) continue;
            r->testmanifest = manifest;
            r->vendorkey.clear();
            r->lockkey = manifest.empty() ? string() : PathKey(cat(DirOf(manifest), "bit.lock"));
            Reap(std::move(r->analysis));
            Dirty(*r, 0);
        }
    }

    bool IsProjectEntry(const string &key) const {
        for (auto &r : roots) if (r->project && r->entrykey == key) return true;
        return false;
    }

    // An open-file root is dropped where a root reaches its file, which is
    // then checked as part of that program; where a root no longer
    // configured is open, it stays as an open file's root, else it goes.
    // An open file that only the roots gone reached gets a root again.
    void PruneUnreached(set<string> affected = {}) {
        for (size_t i = 0; i < roots.size();) {
            auto &r = *roots[i];
            auto reached = false;
            for (auto &o : roots) if (o.get() != &r && o->Reaches(r.key)) reached = true;
            if (!r.project && ((!r.configured && !open.count(r.key)) ||
                (r.testmanifest.empty() && (IsProjectEntry(r.key) || (!r.configured && reached)))))
                RemoveRoot(&r, &affected);
            else i++;
        }
        RootOpenFiles();
        // A repaired project can take its entry back from a temporary
        // standalone root. Retire that root before merging its old errors.
        for (auto &uri : affected) PublishDiagnostics(uri);
    }

    void Dirty(Root &r, int delayms) {
        r.dirty = true;
        r.due = chrono::steady_clock::now() + chrono::milliseconds(delayms);
    }

    // A file changed: every root reaching it is analyzed again; an open
    // file no root reaches becomes a root of its own.
    void Touch(const string &key) {
        if (auto it = manifests.find(key); it != manifests.end()) {
            auto root = FindRoot(key);
            if (TextOf(it->second) || PathExists(it->second)) {
                if (!root) root = AddRoot(it->second, false);
                root->project = true;
                root->lockkey = PathKey(cat(DirOf(it->second), "bit.lock"));
            } else if (root) {
                RemoveRoot(root);
                PruneUnreached();
            }
        }
        for (auto &r : roots) {
            // Let a new project claim its entry before standalone analysis
            // can report spurious import errors. Keep its original deadline.
            if (r->project && !r->analysis) continue;
            // Resolve a newly available module in its importer's project
            // before RootOpenFiles starts a standalone check without packages.
            if (r->candidates.count(key)) Dirty(*r, 0);
            else if (r->Reaches(key) || r->WatchesVendor(key) ||
                     (!r->testmanifest.empty() && PathKey(r->testmanifest) == key))
                Dirty(*r, DEBOUNCE_MS);
        }
        RootOpenFiles();
    }

    void Open(const string &uri, const string &text, optional<int> version) {
        auto path = PathOfUri(uri);
        auto key = PathKey(path);
        open[key] = Document { CanonicalPath(path), text, { ++revision, version } };
        Touch(key);
    }

    // An incremental edit: the range (protocol positions) in `text` that
    // `replacement` replaces. Clamped to the text, like OffsetOfPosition.
    static string Splice(const string &text, const Json &range, const string &replacement) {
        TextIndex t;
        t.Index(text);
        auto pos = [&](const Json *p) {
            return t.OffsetOfPosition(JsonInt(p ? p->Get("line") : nullptr), JsonInt(p ? p->Get("character") : nullptr));
        };
        auto from = range.kind == Json::OBJECT ? pos(range.Get("start")) : 0;
        auto to = range.kind == Json::OBJECT ? pos(range.Get("end")) : text.size();
        from = min(from, text.size());
        to = min(max(to, from), text.size());
        auto out = text;
        return out.replace(from, to - from, replacement);
    }

    // Applies one didChange notification: every incremental edit (one with
    // a range) spliced into the overlay text in order, else the last full
    // text (textDocumentSync Full, and a client that batches a save behind
    // its edits), so that a client sending fragments never reads as the
    // whole file.
    void ChangeEdits(const string &uri, const Json &changes, optional<int> version) {
        if (changes.kind != Json::ARRAY || changes.arr.empty()) return;
        auto key = PathKey(PathOfUri(uri));
        auto it = open.find(key);
        if (it == open.end()) return;
        bool edited = false;
        for (auto &c : changes.arr) {
            if (c.kind != Json::OBJECT || !c.Get("text") || c.Get("text")->kind != Json::STRING) continue;
            edited = true;
            if (auto r = c.Get("range"); r && r->kind == Json::OBJECT)
                it->second.text = Splice(it->second.text, *r, JsonStr(c.Get("text")));
            else
                it->second.text = JsonStr(c.Get("text"));
        }
        if (!edited) return;
        it->second.stamp = { ++revision, version };
        Touch(key);
    }

    void Close(const string &uri) {
        auto key = PathKey(PathOfUri(uri));
        open.erase(key);
        if (auto r = FindRoot(key); r && !r->configured && !r->project) {
            RemoveRoot(r);
        }
        Touch(key);   // Its text is the disk's again for every other root.
    }

    // The next moment an analysis is due, if any root is dirty.
    optional<chrono::steady_clock::time_point> NextDue() const {
        optional<chrono::steady_clock::time_point> due;
        for (auto &r : roots)
            if (r->dirty && (!due || r->due < *due)) due = r->due;
        return due;
    }

    // The dirty root due first, if any.
    Root *FirstDue() {
        Root *next = nullptr;
        for (auto &r : roots)
            if (r->dirty && (!next || r->due < next->due)) next = r.get();
        return next;
    }

    // Analyzes the dirty root due first, if its time has come.
    bool AnalyzeDue() {
        auto next = FirstDue();
        if (!next || next->due > chrono::steady_clock::now()) return false;
        Analyze(*next);
        return true;
    }

    // Analyzes every dirty root now, its debounce not waited out, so that a
    // request is answered from the documents as they stand when it arrives
    // rather than from the analysis before their last change, or from none
    // yet. A change arriving after the request cancels none of these: the
    // request asks about the text before it.
    void Settle() {
        while (auto next = FirstDue()) Analyze(*next, false);
    }

    // The text of a file as the editor has it, else null for the disk's.
    const string *TextOf(const string &path) {
        auto it = open.find(PathKey(path));
        return it == open.end() ? nullptr : &it->second.text;
    }

    // One analysis of a root: the whole program as `check` sees it, from
    // the editor's buffers, fetching nothing. Its diagnostics are
    // published for every file it reached; one that got past resolution
    // replaces the analysis queries read. A cancelled one leaves the root
    // dirty for the next; one not cancellable runs to its end.
    void Analyze(Root &r, bool cancellable = true) {
        selected_cache.reset();  // A saved directory can change while the server is open.
        auto an = make_unique<Analysis>();
        an->ast = make_unique<Ast>();
        auto &ast = *an->ast;
        ast.cancel = cancellable ? &rpc.cancel : nullptr;
        ast.exemplars = true;
        ast.sink = [&](const Diagnostic &d) { an->diags.push_back(d); };
        // Only buffers consulted by this analysis can supply a version.
        // In particular the lock and verified vendor files bypass overlays.
        map<string, DocumentStamp> overlays;
        set<string> candidates;
        SourceProvider sources = [&](const string &path) -> const string * {
            auto key = PathKey(path);
            candidates.insert(key);
            auto it = open.find(key);
            if (it == open.end()) return nullptr;
            overlays.emplace(it->first, it->second.stamp);
            return &it->second.text;
        };
        string entrykey, vendorkey;
        try {
            RunOnCompilerStack([&]() -> int {
                // The parser and the checker go on past the errors they
                // recover from, which the sink collects; the passes after
                // the check want a program without any.
                if (r.UsesProjectLock()) {
                    auto project = ReadProject(r.project ? r.path : r.testmanifest, sources);
                    if (r.project) entrykey = PathKey(project.entry);
                    ProjectResolution resolution(project, r.project ? ProjectResolution::UseLock : ProjectResolution::TestLock);
                    if (bad_vendor_option)
                        ProjectResolution::FileError(project.path, "vendored must be a boolean or a nonempty directory");
                    resolution.vendor.directory = VendorDirectory(project.path, vendored);
                    if (!resolution.vendor.directory.empty()) vendorkey = PathKey(resolution.vendor.directory);
                    resolution.Read();
                    ParseProgram(ast, r.project ? project.entry : r.path, stdlibdirs, DirOf(exe), sources, &project, &resolution);
                    if (ast.errors.empty()) resolution.VerifyGraph();
                } else ParseProgram(ast, r.path, stdlibdirs, DirOf(exe), sources);
                ResolveTypeNames(ast);
                an->parsed = true;
                // The source's indexes stand on the tree as written, which
                // the check rewrites where it checks in place (a global's
                // initializer); the clones' on the tree as the checker left
                // it: the optimizer then rewrites the bodies, inlining calls
                // and dropping constants, and the nodes the features read
                // with them.
                an->IndexSource();
                TypeCheckProgram(ast, false, true);
                an->Build();
                if (!ast.errors.empty()) return 0;
                // At the level a run or build defaults to (DEFAULTOPTLEVEL),
                // so that the checkfree verdicts here are theirs.
                Optimizer opt(ast, DEFAULTOPTLEVEL);
                BCE bce(ast);
                bce.RunAll();
                if (!bce.checkfreefails.empty()) throw bce.CheckfreeError();
                return 0;
            });
        } catch (CompileError &e) {
            if (e.diags.empty()) {
                Diagnostic d;
                d.message = d.text = e.msg;
                an->diags.push_back(std::move(d));
            } else {
                an->diags.insert(an->diags.end(), e.diags.begin(), e.diags.end());
            }
        } catch (Cancelled &) {
            return;
        }
        // An edit may arrive after the last compiler cancellation poll.
        if (cancellable && rpc.cancel.load(memory_order_relaxed)) return;
        r.entrykey = std::move(entrykey);
        r.vendorkey = std::move(vendorkey);
        r.dirty = false;
        r.incomplete = std::any_of(an->diags.begin(), an->diags.end(),
                                   [](const Diagnostic &d) { return !d.warning; });
        r.files.clear();
        for (auto &[path, text] : ast.sources) {
            auto key = PathKey(path);
            candidates.erase(key);
            r.files.insert(std::move(key));
        }
        r.candidates = std::move(candidates);
        if (!an->indexed) an->IndexFiles();
        // The compiler strips the mark before indexing. Record it on
        // this analysis for all subsequent queries, even after an edit.
        for (auto &[key, stamp] : overlays) {
            auto i = an->FileOf(key);
            if (i < 0) continue;
            auto &text = open.at(key).text;
            if (text.starts_with("\xEF\xBB\xBF")) an->files[(size_t)i].text.firstprefix = ProtocolCol(text, 3);
        }
        auto affected = UpdateDiagnostics(r, *an, overlays);
        r.stale = !r.UsesProjectLock() && !an->parsed && r.analysis;
        if (!r.stale) {
            if (!an->built) an->Build();
            Reap(std::move(r.analysis));
            r.analysis = std::move(an);
            // An editor asks for lenses, semantic tokens and inlay hints as
            // a file opens or changes, which may be before the analysis
            // answering it, and asks again only when told to.
            for (auto &method : refreshes) Request(method);
        }
        PruneUnreached(std::move(affected));
    }

    // A request of the server's without parameters; the reply is ignored.
    void Request(const string &method) {
        JsonOut j;
        j.BeginObject();
        j.Member("jsonrpc", "2.0");
        j.Member("id", ++requests);
        j.Member("method", method);
        j.EndObject();
        rpc.Send(j.s);
    }

    // Where a file's queries are answered from: the analysis of the first
    // root (the configured ones first) that reached it.
    bool Locate(const string &key, Analysis *&an, int &fileidx) {
        if (auto r = FindRoot(key); r && !r->testmanifest.empty()) {
            an = r->analysis.get();
            return an && (fileidx = an->FileOf(key)) >= 0;
        }
        for (auto configured : { true, false })
            for (auto &r : roots) {
                if (r->configured != configured || !r->analysis) continue;
                auto f = r->analysis->FileOf(key);
                if (f < 0) continue;
                an = r->analysis.get();
                fileidx = f;
                return true;
            }
        return false;
    }

    // --- diagnostics -----------------------------------------------------

    // A place as the protocol's range: where the compiler gave no end, the
    // name at the start, or one byte; where no column, the line's text.
    static void WriteRangeOf(JsonOut &j, const DiagLoc &w, const TextIndex &t) {
        auto line = max(0, w.line - 1);
        auto ltext = t.LineText(line);
        size_t sc = 0, ec = 0;
        auto eline = line;
        if (w.col > 0) {
            sc = min((size_t)(w.col - 1), ltext.size());
            if (w.endline > 0) {
                eline = max(0, w.endline - 1);
                ec = min((size_t)max(0, w.endcol - 1), t.LineText(eline).size());
            } else {
                auto len = t.NameLengthAt(t.linestarts[(size_t)min(line, t.Lines() - 1)] + sc);
                ec = min(sc + max<size_t>(len, 1), ltext.size());
                if (ec < sc) ec = sc;
            }
        } else {
            auto first = ltext.find_first_not_of(" \t");
            sc = first == string_view::npos ? 0 : first;
            ec = ltext.size();
        }
        j.Key("range");
        j.BeginObject();
        j.Key("start");
        j.BeginObject();
        j.Member("line", (int64_t)line);
        j.Member("character", (int64_t)t.ColumnAt(line, sc));
        j.EndObject();
        j.Key("end");
        j.BeginObject();
        j.Member("line", (int64_t)eline);
        j.Member("character", (int64_t)t.ColumnAt(eline, ec));
        j.EndObject();
        j.EndObject();
    }

    static PublishedDiagnostic RenderDiagnostic(const Diagnostic &d, const Analysis &an, int fileidx) {
        auto &files = an.files;
        JsonOut j;
        j.BeginObject();
        DiagLoc where = d.where;
        if (where.fileidx != fileidx) where = DiagLoc { fileidx, 1, 0, 0, 0 };
        WriteRangeOf(j, where, files[(size_t)fileidx].text);
        j.Member("severity", (int64_t)(d.warning ? 2 : 1));
        j.Member("source", "goose");
        // The related lines at no known place stay part of the message.
        auto message = d.message;
        for (auto &r : d.related)
            if (r.where.fileidx < 0 || r.where.fileidx >= (int)files.size() || r.where.line <= 0)
                Append(message, "\n", r.message);
        j.Member("message", message);
        PublishedDiagnostic p;
        p.keylen = j.s.size();
        auto any = false;
        for (auto &r : d.related) {
            if (r.where.fileidx < 0 || r.where.fileidx >= (int)files.size() || r.where.line <= 0) continue;
            if (!any) {
                j.Key("relatedInformation");
                j.BeginArray();
                any = true;
            }
            j.BeginObject();
            j.Key("location");
            j.BeginObject();
            j.Member("uri", files[(size_t)r.where.fileidx].uri);
            WriteRangeOf(j, r.where, files[(size_t)r.where.fileidx].text);
            j.EndObject();
            j.Member("message", r.message);
            j.EndObject();
        }
        if (any) j.EndArray();
        j.EndObject();
        p.json = std::move(j.s);
        return p;
    }

    // A diagnostic in a file outside the source index. File-wide errors
    // have no line to underline; the protocol still requires a range.
    PublishedDiagnostic RenderUnindexed(const Diagnostic &d, bool overlay = false) {
        JsonOut j;
        j.BeginObject();
        if (!d.externalfile.empty() && d.where.line > 0) {
            string disk;
            auto text = overlay ? TextOf(d.externalfile) : nullptr;
            if (!text) { LoadSource(d.externalfile, disk); text = &disk; }
            TextIndex index;
            // ReadProject strips a BOM before lexing. If the client included
            // it in its buffer, account for it in first-line LSP positions.
            string_view parsed = *text;
            bool bom = overlay && parsed.starts_with("\xEF\xBB\xBF");
            index.Index(parsed.substr(bom ? 3 : 0));
            if (bom) index.firstprefix = ProtocolCol(parsed, 3);
            WriteRangeOf(j, d.where, index);
        } else {
            j.Key("range");
            j.Raw("{\"start\":{\"line\":0,\"character\":0},\"end\":{\"line\":0,\"character\":0}}");
        }
        j.Member("severity", (int64_t)(d.warning ? 2 : 1));
        j.Member("source", "goose");
        j.Member("message", d.message);
        j.EndObject();
        return { j.s, j.s.size() };
    }

    // A file's diagnostics, as every root reaching it last gave them: what
    // they report alike once, and an empty list, so the editor drops the
    // ones before, where they give none or no root reaches the file.
    void PublishDiagnostics(const string &uri) {
        // A shared file gets a single replacement once all previous
        // contributors have settled or dropped it. Never relabel another
        // root's old errors with the first root's new version.
        vector<const FileDiagnostics *> reports;
        for (auto &r : roots) {
            auto it = r->published.find(uri);
            if (it == r->published.end()) continue;
            if (r->dirty) return;
            reports.push_back(&it->second);
        }
        JsonOut j;
        j.BeginObject();
        j.Member("jsonrpc", "2.0");
        j.Member("method", "textDocument/publishDiagnostics");
        j.Key("params");
        j.BeginObject();
        j.Member("uri", uri);
        if (versionSupport && !reports.empty()) {
            auto &stamp = reports.front()->stamp;
            if (stamp.version && all_of(reports.begin(), reports.end(), [&](auto report) {
                    return report->stamp.revision == stamp.revision;
                }))
                j.Member("version", *stamp.version);
        }
        j.Key("diagnostics");
        j.BeginArray();
        set<string_view> seen;
        for (auto report : reports)
            for (auto &d : report->items)
                if (seen.insert(d.Key()).second) j.Raw(d.json);
        j.EndArray();
        j.EndObject();
        j.EndObject();
        rpc.Send(j.s);
    }

    // The attempt's diagnostics replace those of the root's last attempt,
    // and every file either of them reached is published again.
    // Diagnostics, like locations, go under the URI the server spells for
    // a file (UriOfPath), whatever spelling the editor opened it by. A
    // diagnostic at no place in the program (a file that cannot be opened)
    // is reported at the root file's first line.
    set<string> UpdateDiagnostics(Root &r, const Analysis &an, const map<string, DocumentStamp> &overlays) {
        auto &ast = *an.ast;
        map<int, vector<const Diagnostic *>> perfile;
        vector<const Diagnostic *> nowhere;
        map<string, FileDiagnostics> published;
        // A corrected manifest has no AST source. Keep its empty report
        // tied to the buffer that cleared its previous errors.
        if (r.UsesProjectLock()) {
            auto &manifest = r.project ? r.path : r.testmanifest;
            if (auto it = overlays.find(PathKey(manifest)); it != overlays.end())
                published[UriOfPath(manifest)].stamp = it->second;
        }
        for (auto &d : an.diags) {
            if (!d.externalfile.empty()) {
                auto &report = published[UriOfPath(d.externalfile)];
                report.items.push_back(RenderUnindexed(d, report.stamp.revision != 0));
            } else if (d.where.fileidx >= 0 && d.where.fileidx < (int)ast.sources.size() && d.where.line > 0)
                perfile[d.where.fileidx].push_back(&d);
            else nowhere.push_back(&d);
        }
        for (auto &[key, stamp] : overlays) {
            auto i = an.FileOf(key);
            if (i >= 0) published[an.files[(size_t)i].uri].stamp = stamp;
        }
        for (size_t i = 0; i < ast.sources.size(); i++) {
            auto &diags = published[an.files[i].uri].items;
            for (auto d : perfile[(int)i]) diags.push_back(RenderDiagnostic(*d, an, (int)i));
            if (i == 0) for (auto d : nowhere) diags.push_back(RenderDiagnostic(*d, an, 0));
        }
        if (ast.sources.empty() && !nowhere.empty()) {
            auto &diags = published[UriOfPath(r.path)].items;
            for (auto d : nowhere) diags.push_back(RenderUnindexed(*d));
        }
        set<string> affected;
        for (auto &[uri, diags] : r.published) affected.insert(uri);
        for (auto &[uri, diags] : published) affected.insert(uri);
        swap(r.published, published);
        return affected;
    }
};

}  // namespace goose
