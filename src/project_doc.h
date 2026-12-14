// Read-only interface queries. Work on source declarations before alias
// substitution, specialization or code generation, just like --dump-docs.
#pragma once
#include "stdlib_api.h"

namespace goose {

struct InterfaceDoc {
    struct Item {
        string kind, name, signature, file, doc;
        int line, column;
        const SFunction *fn;
        const vector<GenericParam> *generics;
    };
    vector<Item> items;
    string project, package, module, symbol, vendored;
    bool json = false;

    explicit InterfaceDoc(const vector<string> &args) {
        for (size_t i = 0; i < args.size(); ++i) {
            const auto &arg = args[i];
            if (arg == "--locked" || arg == "--offline" || TakeVendorOption(arg, vendored)) continue;
            if (arg == "--json" && !json) { json = true; continue; }
            if (arg == "--project" || arg == "--package" || arg == "--std") {
                auto &value = arg == "--project" ? project : arg == "--package" ? package : module;
                if (value.empty() && i + 1 < args.size() && !args[i + 1].empty() && args[i + 1][0] != '-') {
                    value = args[++i];
                    continue;
                }
            } else if (symbol.empty() && !arg.empty() && arg.front() != '-') {
                symbol = arg;
                continue;
            }
            throw CompileError { cat("invalid or repeated argument ", arg, " (see bit help doc)") };
        }
        if (!module.empty() && (!project.empty() || !package.empty() || !vendored.empty()))
            throw CompileError { "--std cannot be combined with project, package or vendor selection" };
        if (!module.empty() && !ProjectImportName(module))
            throw CompileError { cat("invalid standard module name: ", module) };
    }

    static bool Visible(const Ast &ast, const SFunction &fn) {
        auto idx = fn.line.fileidx;
        if (fn.name == "main" && idx != 0) return false; // Ignored by ParseFunction.
        if (ast.IsFileModule(idx) && fn.ns == "file") return !fn.isextern && !FileCompletion(fn.name);
        if (ast.IsNetModule(idx) && fn.ns == "net") return PublicNetCall(fn.name);
        if (ast.IsIOModule(idx) && fn.ns == "io") return PublicIOCall(fn.name);
        if (ast.IsChannelModule(idx) && fn.ns == "channel") return PublicChannelCall(fn.name);
        if (ast.IsTaskModule(idx)) return !fn.isextern && PublicTaskCall(fn.name);
        return true;
    }

    // Match a leaf across namespaces, or a qualified name exactly. A
    // parent query also returns its fields, variants and variant fields.
    bool Matches(string_view name) const {
        if (symbol.empty()) return true;
        string_view query = symbol;
        auto ns = name.find("::");
        if (query.starts_with("::")) {
            if (ns != string_view::npos) return false;
            query.remove_prefix(2);
        } else if (query.find("::") == string_view::npos && ns != string_view::npos) {
            name.remove_prefix(ns + 2);
        }
        return name == query || (name.starts_with(query) && name[query.size()] == '.');
    }

    void Collect(Ast &ast, int pkg, const string &root) {
        IdentifyHostStructs(ast);
        const auto *api = module.empty() ? nullptr : &StandardDocNames(module);
        struct Source { TextIndex index; string file; };
        map<int, Source> sources;
        for (auto d : ast.topdecls) {
            int idx = d->line.fileidx;
            if (ast.filepkg[idx] != pkg || (!module.empty() && idx != 0)) continue;
            const auto &[path, contents] = ast.sources[idx];
            auto [it, fresh] = sources.try_emplace(idx);
            if (fresh) {
                it->second.index.Index(*contents);
                it->second.file = filesystem::path(path).lexically_relative(root).generic_string();
            }
            const auto &source = it->second;
            auto add = [&](string_view kind, string_view name, string_view leaf,
                           string signature, string_view doc, const vector<GenericParam> *generics = nullptr,
                           const SFunction *fn = nullptr) {
                if ((api && !api->contains(name)) || !Matches(name)) return;
                if (fn) signature = FnHeader(fn);
                // Point at the same identifier token as LSP definition,
                // with the compiler's one-based UTF-8 byte columns.
                auto offset = ast.OffsetOfView(idx, leaf);
                if (offset < 0) return; // Compiler-generated name.
                int line = source.index.LineOf((size_t)offset);
                int col = (int)((size_t)offset - source.index.linestarts[line]);
                items.push_back({string(kind), string(name), std::move(signature), source.file,
                                 DocText(doc), line + 1, col + 1, fn, generics});
            };
            auto fields = [&](string_view owner, const vector<Field> &members) {
                for (auto &f : members) if (!f.ispad) {
                    auto name = cat(owner, ".", f.name);
                    add("field", name, f.name, cat(f.isconst ? "let " : "", name, ": ", TypeText(f.type)), f.doc);
                }
            };
            if (auto fd = Is<FnDecl>(d)) {
                auto f = fd->sf;
                if (Visible(ast, *f))
                    add("fn", f->qname, f->name, {}, f->doc, &f->generics, f);
            } else if (auto sd = Is<StructDecl>(d)) {
                auto st = sd->st;
                add("struct", st->qname, st->name, DeclDetail(st), st->doc, &st->generics);
                if (!st->filehandle && !st->netresource && !st->channelend && !st->taskready &&
                    !st->taskgroup && !st->taskstream && !st->taskjoin) fields(st->qname, st->fields);
            } else if (auto ed = Is<EnumDecl>(d)) {
                auto en = ed->en;
                add("enum", en->qname, en->name, DeclDetail(en), en->doc, &en->generics);
                for (auto &v : en->variants) {
                    auto name = cat(en->qname, ".", v.name);
                    add("variant", name, v.name, VariantHeader(en, &v), v.doc);
                    fields(name, v.fields);
                }
            } else if (auto ad = Is<AliasDecl>(d)) {
                auto al = ad->al;
                add("type", al->qname, al->name, DeclDetail(al), al->doc);
            } else if (auto vd = Is<VarDecl>(d)) {
                auto kind = vd->isconst ? "const" : vd->isvar ? "var" : "let";
                for (auto leaf : vd->names) {
                    auto name = ast.QualifiedName(vd->ns, leaf);
                    auto sig = cat(kind, " ", name);
                    if (vd->type) Append(sig, ": ", TypeText(vd->type));
                    add(kind, name, leaf, std::move(sig), vd->doc);
                }
            }
        }
        if (!symbol.empty() && items.empty())
            throw CompileError { cat("no visible declaration for ", symbol) };
        sort(items.begin(), items.end(), [](const Item &a, const Item &b) {
            return tie(a.file, a.line, a.column) < tie(b.file, b.line, b.column);
        });
    }

    // Preserve the full Markdown, and expose complete Sunbit fences as
    // source strings. Reading an interface never runs a snippet.
    static void Examples(JsonOut &out, const string &doc) {
        out.BeginArray();
        // Track other Markdown fences too. An example in a literal
        // illustration is not a second, independent code block.
        string_view text(doc), fence;
        size_t start = string_view::npos;
        for (size_t pos = 0; pos < text.size();) {
            auto end = text.find('\n', pos);
            auto line = text.substr(pos, end - pos);
            auto next = end == string_view::npos ? text.size() : end + 1;
            auto indent = line.find_first_not_of(' ');
            if (indent <= 3 && (line[indent] == '`' || line[indent] == '~')) {
                line.remove_prefix(indent);
                auto mark = line.substr(0, line.find_first_not_of(line.front()));
                auto info = line.substr(mark.size());
                if (fence.empty() && mark.size() >= 3 &&
                    (mark.front() != '`' || info.find('`') == string_view::npos)) {
                    fence = mark;
                    if (!indent && mark == "```" && (info == "sunbit" || info == "goose")) start = next;
                } else if (!fence.empty() && mark.starts_with(fence) && info.find_first_not_of(" \t") == string_view::npos) {
                    if (start != string_view::npos) out.Str(text.substr(start, pos - start));
                    start = string_view::npos;
                    fence = {};
                }
            }
            pos = next;
        }
        out.EndArray();
    }

    static void Function(JsonOut &out, const SFunction &fn) {
        if (fn.isexport) out.Member("c_export", fn.cname);
        if (fn.isextern) out.Member("c_import", fn.cname);
        out.Key("params");
        out.BeginArray();
        for (auto &p : fn.params) {
            out.BeginObject();
            out.Member("name", p.name);
            out.Key("type");
            if (p.type) out.Str(TypeText(p.type)); else out.Null();
            out.Member("var", p.isvar);
            out.Member("optional", p.defaultval != nullptr);
            out.EndObject();
        }
        out.EndArray();
        out.Key("returns");
        if (!fn.has_rets) out.Null();
        else {
            out.BeginArray();
            for (auto type : fn.rets) out.Str(TypeText(type));
            out.EndArray();
        }
    }

    string Render(const string &name) const {
        auto scope = !module.empty() ? "std" : !package.empty() ? "package" : "project";
        if (!json) {
            auto text = cat(scope, " ", name, "\n");
            for (auto &item : items) {
                Append(text, "\n", item.file, ":", item.line, ":", item.column, "  ", item.signature);
                if (item.fn && item.fn->isexport) Append(text, "  [C export ", item.fn->cname, "]");
                if (item.fn && item.fn->isextern) Append(text, "  [C import ", item.fn->cname, "]");
                text += '\n';
                if (!item.doc.empty()) Append(text, item.doc, "\n");
            }
            return text;
        }
        JsonOut out;
        out.BeginObject();
        out.Member("format", 1);
        out.Member("scope", scope);
        out.Member("package", name);
        out.Key("items");
        out.BeginArray();
        for (auto &item : items) {
            out.BeginObject();
            out.Member("kind", item.kind);
            out.Member("name", item.name);
            out.Member("signature", item.signature);
            out.Member("file", item.file);
            out.Member("line", item.line);
            out.Member("column", item.column);
            out.Member("doc", item.doc);
            out.Key("examples");
            Examples(out, item.doc);
            if (item.generics) {
                out.Key("generics");
                out.BeginArray();
                for (auto &g : *item.generics) {
                    out.BeginObject();
                    out.Member("name", g.name);
                    if (g.bound) out.Member("bound", TypeText(g.bound));
                    out.EndObject();
                }
                out.EndArray();
            }
            if (item.fn) Function(out, *item.fn);
            out.EndObject();
        }
        out.EndArray();
        out.EndObject();
        out.s += '\n';
        return std::move(out.s);
    }

    int Run(const string &exe) {
        package_nofetch = true;
        SetEnvVar("GIT_NO_LAZY_FETCH", "1");
        auto dirs = StdlibDirs("", exe);
        auto ast = make_unique<Ast>();
        string name, root;
        int pkg = 0;
        if (!module.empty()) {
            for (auto &dir : dirs) {
                auto path = cat(dir, module, ".goose");
                if (!PathExists(path)) continue;
                // The compiler recognizes host modules by their exact stems.
                // A case-insensitive open of FILE.goose would misclassify file.goose.
                auto filename = module + ".goose";
                bool exact = false;
                for (const auto &entry : filesystem::directory_iterator(dir))
                    if (entry.path().filename() == filename && entry.is_regular_file()) { exact = true; break; }
                if (!exact) continue;
                ParseProgram(*ast, path, dirs, DirOf(exe));
                if (!ast->errors.empty()) return 1;
                root = dir;
                break;
            }
            if (root.empty()) throw CompileError { cat("no standard module ", module) };
            name = module;
        } else {
            auto manifest = ReadProject(project.empty() ? "bit.project" : project);
            ProjectResolution resolution(manifest, ProjectResolution::UseLock);
            resolution.vendor.directory = VendorDirectory(manifest.path, vendored);
            resolution.Read();
            ParseProgram(*ast, manifest.entry, dirs, DirOf(exe), {}, &manifest, &resolution);
            if (!ast->errors.empty()) return 1;
            resolution.VerifyGraph();
            name = manifest.name;
            root = DirOf(manifest.path);
            if (!package.empty()) {
                for (size_t i = 1; i < ast->packages.size(); ++i) {
                    auto &candidate = ast->packages[i];
                    if (!candidate.stdlib && candidate.name == package) pkg = (int)i;
                }
                if (!pkg || !resolution.previous.packages.contains(package))
                    throw CompileError { cat("no package ", package, " in the application lock") };
                name = package;
                root = ast->packages[pkg].root;
            }
        }
        Collect(*ast, pkg, root);
        auto report = Render(name);
        if (fwrite(report.data(), 1, report.size(), stdout) != report.size() || fflush(stdout) != 0 || ferror(stdout))
            throw CompileError { "cannot write interface report" };
        return 0;
    }
};

inline int RunProjectDoc(const string &exe, const vector<string> &args) try {
    InterfaceDoc query(args);
    return RunOnCompilerStack([&] { return query.Run(exe); });
} catch (const CompileError &e) {
    fprintf(stderr, "bit doc: %s\n", e.msg.c_str());
    return 1;
} catch (const filesystem::filesystem_error &e) {
    fprintf(stderr, "bit doc: %s\n", e.what());
    return 1;
}

}  // namespace goose
