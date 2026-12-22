#include "includes.h"
#include "utils.h"
#include "lexer.h"
#include "json.h"
#include "process.h"
#include "debug_dap.h"

namespace goose {

vector<string> AppleDapCommand() {
#ifdef __APPLE__
    auto lookup = RunQuietProcess({ "/usr/bin/xcrun", "--find", "lldb-dap" });
    auto path = lookup.output;
    if (path.ends_with('\n')) path.pop_back();
    if (lookup.code || !path.starts_with('/') || !debug_detail::Text(path)) return {};
    auto version = RunQuietProcess({ path, "--version" });
    if (!version.code && version.output.find("LLVM version 21.") != string::npos &&
        version.output.find("liblldb: lldb-") != string::npos) return { path };
#endif
    return {};
}

namespace {

using Failure = DebugSession::Failure;

void Require(bool ok, const char *outcome = "protocol_error") {
    if (!ok) throw Failure { outcome };
}

void CheckString(string_view s) {
    while (!s.empty()) {
        auto c = Utf8CharAt(s.data(), s.data() + s.size());
        Require(!c.empty());
        s.remove_prefix(c.size());
    }
}

// The general JSON reader also serves LSP, where lone UTF-16 code units
// have meaning. DAP has no such convention or duplicate-key precedence.
void CheckJson(const Json &v) {
    if (v.kind == Json::STRING) CheckString(v.str);
    set<string_view> keys;
    for (auto &[k, value] : v.obj) {
        CheckString(k);
        Require(keys.insert(k).second);
        CheckJson(value);
    }
    for (auto &value : v.arr) CheckJson(value);
}

const Json &Field(const Json &o, const char *name, Json::Kind kind) {
    auto v = o.Get(name);
    Require(v && v->kind == kind);
    return *v;
}

bool Flag(const Json &o, const char *name) {
    auto p = o.Get(name);
    return p && p->kind == Json::BOOL && p->b;
}

int64_t Number(const Json &v, int min_value = 0, int64_t max_value = 9007199254740991LL) {
    Require(v.integer_token && v.num >= min_value && v.num <= double(max_value));
    return int64_t(v.num);
}

int64_t Id(const Json &o, const char *key) {
    return Number(Field(o, key, Json::NUMBER));
}

const pair<string, string> settings[] = {
    { "target.load-cwd-lldbinit", "false" },
    { "target.load-script-from-symbol-file", "false" },
    { "target.prefer-dynamic-value", "no-dynamic-values" }
};

// LLDB displays byte typedefs as C character literals. Decode only a
// single byte, never a general expression or a debugger summary.
optional<int> Character(string_view s) {
    if (s.size() < 3 || s.front() != '\'' || s.back() != '\'') return {};
    s = s.substr(1, s.size() - 2);
    if (s.size() == 1 && s[0] >= 32 && s[0] < 127) return int(s[0]);
    if (s.size() == 2 && s[0] == '\\') {
        constexpr string_view codes = "0abtnvfre\\'\"";
        constexpr char values[] = "\0\a\b\t\n\v\f\r\x1b\\'\"";
        auto index = codes.find(s[1]);
        if (index != codes.npos) return values[index];
    }
    if (s.size() == 4 && s.starts_with("\\x")) {
        unsigned byte;
        auto [end, error] = from_chars(s.data() + 2, s.data() + 4, byte, 16);
        if (error == errc{} && end == s.data() + 4) return int(byte);
    }
    return {};
}

uint64_t Address(string_view value) {
    if (!value.starts_with("0x")) return 0;
    uint64_t n;
    auto [end, error] = from_chars(value.data() + 2, value.data() + value.size(), n, 16);
    return error == errc{} && end == value.data() + value.size() && n != UINT64_MAX ? n : 0;
}

struct Snapshot {
    DebugPause pause;
    // Private continuity checks. Never include an address or a native name
    // in the source report. A recycled frame number is not a witness.
    vector<string> callers;
    map<string, uint64_t> slots;
    string module;
    uint64_t pc = 0;
};

class Adapter {
    const DapTarget &target;
    DebugReport &report;
    const DebugRequest &request;
    DebugSession session;
    int seq = 0, pid = 0;
    string pending, program_module;
    bool configuring = false, ambiguous_process = false, thread_ended = false;
    bool invalid_tail = false, installing = false;
    vector<Json> early_changes;
    bool started = false, launching = false, launched = false, initialized = false;
    bool running = false, continued = false, terminated = false, closing = false;
    set<string> confirmed;
    optional<Json> stop;
    optional<int64_t> breakpoint;
    bool verified = false;
    int64_t thread = 0;
    Snapshot first;

    optional<DebugLocation> Location(const Json &frame) const {
        auto source = frame.Get("source");
        auto line = frame.Get("line");
        if (!source || !line) return {};
        // A virtual source may use the same display path as a local file.
        if (auto ref = source->Get("sourceReference"); ref && Number(*ref)) return {};
        auto path = target.sources.find(source->Str("path"));
        if (path == target.sources.end() || !line->integer_token || line->num < 1 || line->num > INT32_MAX)
            return {};
        return DebugLocation { path->second, int(line->num) };
    }

    void Resolve(const Json &bp) {
        auto location = Location(bp);
        if (location) report.resolved = location;
        Require(location && *location == request.location, "breakpoint_unresolved");
        verified = Flag(bp, "verified");
    }

    void Changed(const Json &body) {
        auto &bp = Field(body, "breakpoint", Json::OBJECT);
        if (!breakpoint || Id(bp, "id") != *breakpoint) return;
        Require(body.Str("reason") == "changed", "breakpoint_unresolved");
        if (bp.Get("source")) Resolve(bp);
        else {
            if (bp.Get("line")) {
                auto line = int(Number(*bp.Get("line"), 1, INT32_MAX));
                report.resolved = DebugLocation { request.location.path, line };
                Require(line == request.location.line, "breakpoint_unresolved");
            }
            verified = Flag(bp, "verified");
        }
    }

    void Event(const Json &m) {
        auto kind = Field(m, "event", Json::STRING).str;
        auto body = m.Get("body");
        if (kind == "output") {
            if (!launching && body && body->Str("category") == "console") {
                auto line = body->Str("output");
                for (auto &[key, value] : settings) {
                    if (!line.starts_with(key + " ")) continue;
                    Require(line == cat(key, " (enum) = ", value, "\n"), "unsupported_backend");
                    confirmed.insert(key);
                }
            }
        } else if (kind == "initialized") {
            Require(launching && !initialized);
            initialized = true;
        } else if (kind == "process") {
            ambiguous_process = true;
            Require(launching && !pid && body && body->Str("name") == target.program &&
                    body->Str("startMethod") == "launch" && Flag(*body, "isLocalProcess"));
            pid = int(Number(Field(*body, "systemProcessId", Json::NUMBER), 2, INT32_MAX));
            ambiguous_process = false;
        } else if (kind == "module" && body) {
            auto module = body->Get("module");
            if (module && module->Str("path") == target.program) {
                auto id = module->Str("id");
                Require(!id.empty() && (program_module.empty() || program_module == id));
                program_module = id;
            }
        } else if (kind == "thread" && thread && body && Id(*body, "threadId") == thread) {
            // An OS identifier can outlive the thread we actually observed.
            if (body->Str("reason") == "exited" || body->Str("reason") == "started")
                thread_ended = true;
        } else if (kind == "breakpoint" && (installing || breakpoint)) {
            Require(body != nullptr);
            if (installing) {
                Require(early_changes.size() < 8);
                early_changes.push_back(*body);
            } else Changed(*body);
        } else if (kind == "stopped") {
            Require(pid && running && !stop && !terminated);
            stop = Field(m, "body", Json::OBJECT);
            running = false;
        } else if (kind == "continued") {
            Require(running && !continued && !terminated && body && (!thread || Id(*body, "threadId") == thread));
            continued = true;
        } else if (kind == "invalidated") {
            throw Failure { "protocol_error" };
        } else if (kind == "exited") {
            Require(pid && running && !stop && body);
            int code = int(Number(Field(*body, "exitCode", Json::NUMBER), INT32_MIN, INT32_MAX));
            report.program = { "exited", code };
            running = false;
        } else if (kind == "terminated") {
            Require(!terminated && !stop);
            terminated = true;
        }
        // Module, log and progress events are never queued as stop evidence.
    }

    // Apple may emit an exit caused by disconnect after acknowledging
    // the request. It can never replace or duplicate a natural exit.
    void Tail(const Json &m) {
        if (report.program.state != "exited") return;
        auto kind = Field(m, "event", Json::STRING).str;
        if (m.Str("type") != "event" || kind == "process" || kind == "continued" || kind == "stopped" ||
            kind == "exited") invalid_tail = true;
    }

    // One outstanding request. Events may precede its reply. An event can
    // complete only the current run, never a future step or continue.
    Json Receive(const string &command) {
        for (;;) {
            Json m;
            try { m = ParseJson(session.Receive()); }
            catch (const CompileError &) { throw Failure { "protocol_error" }; }
            CheckJson(m);
            Id(m, "seq");  // LLDB sends 0 here. request_seq identifies the request.
            if (m.Str("type") == "event") {
                if (!closing) Event(m);
                else Tail(m);
                if (command.empty()) return {};
                continue;
            }
            Require(!command.empty() && m.Str("type") == "response");
            auto id = Id(m, "request_seq");
            if (closing && id + 1 == seq && !pending.empty() && m.Str("command") == pending) {
                pending.clear();
                continue;
            }
            Require(id == seq && m.Str("command") == command);
            pending.clear();
            if (!Field(m, "success", Json::BOOL).b) {
                if (command == "launch") throw Failure { "launch_failed" };
                if (command == "initialize") throw Failure { "unsupported_backend" };
                if (command == "setBreakpoints" && report.stops.empty()) throw Failure { "breakpoint_unresolved" };
                throw Failure { "protocol_error" };
            }
            auto body = m.Get("body");
            return body ? *body : Json{};
        }
    }

    Json Send(const string &command, const function<void(JsonOut &)> &args = {}) {
        JsonOut out;
        out.BeginObject();
        out.Member("seq", ++seq);
        out.Member("type", "request");
        out.Member("command", command);
        out.Key("arguments"); out.BeginObject();
        if (args) args(out);
        out.EndObject(); out.EndObject();
        pending = command;
        session.Send(out.s);
        return Receive(command);
    }

    void Launch(vector<string> command) {
        command.insert(command.end(), { "--repl-mode", "variable" });
        for (auto &[key, value] : settings) {
            command.insert(command.end(), { "--pre-init-command", cat("!settings set ", key, " ", value),
                                            "--pre-init-command", cat("!settings show ", key) });
        }
        session.Start(command, target.directory);
        started = true;
        auto caps = Send("initialize", [](JsonOut &out) {
            out.Member("adapterID", "lldb");
            out.Member("clientID", "sunbit");
            out.Member("$__lldb_sourceInitFile", false);
            out.Member("linesStartAt1", true);
            out.Member("columnsStartAt1", true);
            out.Member("pathFormat", "path");
            out.Member("supportsVariableType", true);
        });
        Require(confirmed.size() == size(settings) && Flag(caps, "supportTerminateDebuggee") &&
                Flag(caps, "supportsConfigurationDoneRequest"), "unsupported_backend");
        target.verify();
        launching = true;
        report.program.state = "unknown";
        Send("launch", [&](JsonOut &out) {
            out.Member("program", target.program);
            out.Member("cwd", target.cwd);
            out.Member("disableSTDIO", true);
            out.Member("disableASLR", false);
            out.Member("stopOnEntry", false);
            out.Member("runInTerminal", false);
            out.Member("detachOnError", false);
            out.Member("enableAutoVariableSummaries", false);
            out.Member("enableSyntheticChildDebugging", false);
            out.Member("console", "internalConsole");
            out.Member("shellExpandArguments", false);
        });
        launched = true;
        while (!initialized && !terminated) Receive("");
        Require(!terminated);
    }

    void Breakpoint(bool install) {
        installing = install;
        if (!install) breakpoint.reset();
        auto response = Send("setBreakpoints", [&](JsonOut &out) {
            out.Key("source"); out.BeginObject();
            out.Member("path", target.source);
            out.EndObject();
            out.Key("breakpoints"); out.BeginArray();
            if (install) {
                out.BeginObject();
                out.Member("line", request.location.line);
                out.EndObject();
            }
            out.EndArray();
        });
        auto &points = Field(response, "breakpoints", Json::ARRAY).arr;
        if (!install) {
            Require(points.empty());
            return;
        }
        Require(points.size() == 1 && points.front().Get("id"), "breakpoint_unresolved");
        breakpoint = Id(points.front(), "id");
        Resolve(points.front());
        installing = false;
        for (const auto &body : early_changes) Changed(body);
        early_changes.clear();
    }

    const DebugFunctionInfo *MapFrame(const Json &frame) const {
        auto location = Location(frame);
        if (!location) return nullptr;
        if (program_module.empty() || frame.Str("moduleId") != program_module) return nullptr;
        auto symbol = frame.Str("name");
        const DebugFunctionInfo *result = nullptr;
        for (auto &fn : target.functions) {
            if (fn.c != symbol) continue;
            if (result || fn.file != location->path || location->line < fn.line || location->line > fn.end)
                return nullptr;
            result = &fn;
        }
        return result;
    }

    Json Stack(int64_t tid) {
        auto threads = Send("threads");
        auto &list = Field(threads, "threads", Json::ARRAY).arr;
        Require(count_if(list.begin(), list.end(), [&](const Json &item) { return Id(item, "id") == tid; }) == 1);
        return Send("stackTrace", [&](JsonOut &out) {
            out.Member("threadId", tid);
            out.Member("startFrame", 0);
            out.Member("levels", int(DebugFrameLimit + 1));
        });
    }

    void Frames(Snapshot &snap, const Json &stack) const {
        auto &pause = snap.pause;
        auto &frames = stack.Arr("stackFrames");
        pause.native_top = true;
        pause.complete_stack = stack.Get("totalFrames") && Id(stack, "totalFrames") == int64_t(frames.size())
                               && frames.size() <= DebugFrameLimit;
        bool mapped = true;
        set<int64_t> ids;
        for (const auto &frame : frames) {
            Require(ids.insert(Id(frame, "id")).second);
            auto module = frame.Str("moduleId"), name = frame.Str("name");
            auto pc = frame.Str("instructionPointerReference");
            if (module.empty() || name.empty() || !Address(pc)) pause.complete_stack = false;
            if (&frame == &frames.front()) {
                pause.function_c = name;
                snap.module = module;
                snap.pc = Address(pc);
            } else {
                snap.callers.insert(snap.callers.end(), { module, name, pc });
                if (name == pause.function_c) pause.complete_stack = false;
            }
            // Compiler-generated and runtime frames are useful for checking
            // continuity, but never expose them or skip over an unmapped top.
            auto fn = MapFrame(frame);
            if (!fn) mapped = false;
            if (mapped) pause.frames.push_back({ fn->name, fn->file, Location(frame)->line });
        }
    }

    static DebugNativeValue Scalar(const DebugLocalInfo &decl, const Json &item) {
        DebugNativeValue value { decl.c, decl.type, {}, DebugNativeValue::Unavailable };
        if (Id(item, "variablesReference") || decl.type.empty()) return value;
        auto type = item.Str("type");
        auto text = item.Str("value");
        if (type == "uint8_t" || type == "int8_t") {
            if (auto c = Character(text))
                text = to_string(type == "int8_t" && *c >= 128 ? *c - 256 : *c);
        }
        if (decl.type == "bool") {
            if (type != "uint8_t" || (text != "0" && text != "1")) return value;
            text = text == "1" ? "true" : "false";
        } else {
            auto native = cat(decl.type[0] == 'u' ? "uint" : "int", decl.type.substr(1), "_t");
            if (type != native && type != cat("gs_", decl.type)) return value;
        }
        if (text.size() <= 20) {
            value.text = text;
            value.status = DebugNativeValue::Scalar;
        }
        return value;
    }

    void Locals(Snapshot &snap, const DebugFunctionInfo &fn, int64_t frame) {
        auto scopes = Send("scopes", [&](JsonOut &out) { out.Member("frameId", frame); });
        optional<int64_t> ref;
        set<int64_t> ids;
        for (const auto &scope : Field(scopes, "scopes", Json::ARRAY).arr) {
            auto id = Id(scope, "variablesReference");
            Require(!id || ids.insert(id).second);
            if (scope.Str("presentationHint") != "locals" || Flag(scope, "expensive")) continue;
            if (ref) return;
            ref = id;
        }
        if (!ref || !*ref) return;
        auto locals = Send("variables", [&](JsonOut &out) { out.Member("variablesReference", *ref); });
        map<string, const DebugLocalInfo *> selected;
        for (auto &decl : fn.locals)
            if (!decl.c.empty() && find(request.watch.begin(), request.watch.end(), decl.name) != request.watch.end())
                selected.emplace(decl.c, &decl);
        set<uint64_t> slots;
        for (const auto &item : Field(locals, "variables", Json::ARRAY).arr) {
            auto it = selected.find(item.Str("name"));
            if (it == selected.end()) continue;
            snap.pause.locals.push_back(Scalar(*it->second, item));
            auto slot = Address(item.Str("memoryReference"));
            if (!slot || !slots.insert(slot).second || !snap.slots.emplace(it->first, slot).second)
                snap.pause.complete_stack = false;
        }
    }

    void Observe(const Json &stack, const DebugFunctionInfo &fn, const string &tid) {
        Snapshot snap;
        auto &pause = snap.pause;
        pause.build = report.build_id;
        pause.run = report.build_id;
        pause.thread = tid;
        pause.sequence = report.stops.size() + 1;
        Frames(snap, stack);
        Locals(snap, fn, Id(stack.Arr("stackFrames").front(), "id"));
        target.verify();
        DebugValues values { report.build_id, target.functions, request.watch };
        report.stops.push_back({ tid, pause.sequence == 1 ? "breakpoint" : "step", pause.frames, values.Read(pause) });
        if (pause.sequence == 1) {
            first = std::move(snap);
            return;
        }
        // An adjacent next over a compiler-proven straight initializer cannot
        // unwind and re-enter the function. Also check every native caller and
        // the watched storage. Never infer continuity from a frame ID or PC.
        int line = first.pause.frames.front().line;
        if (pause.frames.front().line - line != 1 || first.callers.empty() || first.callers != snap.callers ||
            first.module != snap.module || first.slots.empty() || first.slots != snap.slots) return;
        for (auto &d : fn.locals) {
            if (d.line == line && d.init_line == line && d.straight && !d.param && !d.loop && !d.folded &&
                snap.slots.contains(d.c)) {
                first.pause.invocation = pause.invocation = "straight";
                report.changes = values.Compare(first.pause, pause);
                return;
            }
        }
    }

    void Pause(const Json &body) {
        auto reason = Field(body, "reason", Json::STRING).str;
        auto tid = Id(body, "threadId");
        Require(tid > 0 && Flag(body, "allThreadsStopped"));
        auto id = cat("t", tid);
        auto stack = Stack(tid);
        const auto &frames = Field(stack, "stackFrames", Json::ARRAY).arr;
        auto fn = frames.empty() ? nullptr : MapFrame(frames.front());
        auto location = fn ? Location(frames.front()) : nullopt;
        auto interrupt = [&](const char *why) {
            report.interruption = why;
            report.interruption_thread = id;
            report.actual = location;
            throw Failure { "interrupted" };
        };
        if (reason == "exception" || reason == "signal") interrupt("signal");
        if (thread && (thread != tid || thread_ended)) interrupt("thread_changed");
        if (body.Get("hitBreakpointIds")) Field(body, "hitBreakpointIds", Json::ARRAY);
        const auto &hits = body.Arr("hitBreakpointIds");
        if (reason == "breakpoint" || !hits.empty()) {
            if (!breakpoint || reason != "breakpoint" || hits.size() != 1 || Number(hits.front()) != *breakpoint)
                interrupt("other_breakpoint");
        }
        if (!thread) {
            if (reason != "breakpoint") interrupt("unexpected_stop");
            Require(location && location == report.resolved, "breakpoint_unresolved");
            thread = tid;
        } else {
            if (reason != "step" || report.Complete()) interrupt("unexpected_stop");
            // Apple LLDB reports continued for next. Without it, a queued
            // step from before breakpoint removal is indistinguishable.
            Require(continued);
            if (!fn) interrupt("unmapped_frame");
            auto pc = Address(frames.front().Str("instructionPointerReference"));
            if (location == report.resolved || (pc && first.pc == pc)) interrupt("unexpected_stop");
        }
        Observe(stack, *fn, id);
    }

    void Resume(const string &command) {
        Require(!running && !stop && !terminated);
        running = true;
        continued = false;
        Send(command, [&](JsonOut &out) {
            if (thread) out.Member("threadId", thread);
        });
        while (running && !terminated) Receive("");
        Require(!running);
        if (stop) {
            Require(!terminated);
            target.verify();
            Pause(*stop);
            stop.reset();
        }
    }

    void Run(const vector<string> &command) {
        Launch(command);
        Breakpoint(true);
        configuring = true;
        Resume("configurationDone");
        if (report.stops.empty()) {
            Require(verified, "breakpoint_unresolved");
            report.outcome = "not_hit";
            return;
        }
        Breakpoint(false);
        if (request.next) {
            Resume("next");
            if (!report.Complete()) {
                report.interruption = "early_exit";
                report.outcome = "interrupted";
                return;
            }
        }
        Resume("continue");
        Require(report.program.state == "exited");
        report.outcome = "observed";
    }

    void Close() {
        bool acknowledged = false;
        if (started) {
            try {
                closing = true;
                session.BeginCleanup();
                session.SendDisconnect(++seq);
                Receive("disconnect");
                acknowledged = true;
            } catch (const Failure &) {}
        }
        bool ok = session.Finish(pid);
        try {
            for (const auto &raw : session.TakeRemaining()) {
                if (report.program.state != "exited") break;
                auto event = ParseJson(raw);
                CheckJson(event);
                Tail(event);
            }
        } catch (const CompileError &) {
            invalid_tail = true;
        } catch (const Failure &) {
            invalid_tail = true;
        }
        if ((launching && !acknowledged) || ambiguous_process || (configuring && !pid)) ok = false;
        if (ok && launched && !terminated && report.program.state == "unknown")
            report.program.state = "terminated";
        report.cleanup = ok ? "confirmed" : "unconfirmed";
        if ((session.ProtocolError() || invalid_tail) && report.outcome != "timeout" && report.outcome != "cancelled") {
            report.outcome = "protocol_error";
            report.interruption.clear();
            report.interruption_thread.clear();
            report.actual.reset();
        }
    }

public:
    explicit Adapter(const DapTarget &t)
        : target(t), report(t.report), request(*report.request), session(t.deadline, t.cancel) {}

    void Execute(const vector<string> &command) {
        try {
            Run(command);
        } catch (const Failure &failure) {
            report.outcome = failure.outcome;
        } catch (...) {
            Close();
            throw;
        }
        Close();
    }
};

}  // namespace

void RunDebugDap(const vector<string> &command, const DapTarget &target) {
    Adapter(target).Execute(command);
}

}  // namespace goose
