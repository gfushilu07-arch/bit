#include "includes.h"
#include "utils.h"
#include "lexer.h"
#include "json.h"
#include "process.h"
#include "debug_mi.h"
#include "debug_mi_parser.h"
#ifdef __linux__
#include <csignal>
#endif

namespace goose {

vector<string> GdbMiCommand() {
#ifdef __linux__
    auto path = FindOnPath("gdb");
    if (path.starts_with('/') && debug_detail::Text(path)) return { path };
#endif
    return {};
}

namespace {
using Failure = DebugSession::Failure;

void Require(bool ok, const char *outcome = "protocol_error") {
    if (!ok) throw Failure { outcome };
}

const Json &Field(const Json &object, const char *name, Json::Kind kind = Json::OBJECT) {
    auto item = object.Get(name);
    Require(item && item->kind == kind);
    return *item;
}

int Number(string_view value, int minimum = 1, int base = 10) {
    int n;
    auto [end, error] = from_chars(value.data(), value.data() + value.size(), n, base);
    Require(error == errc{} && end == value.data() + value.size() && n >= minimum && value.front() != '-');
    return n;
}

int ExitCode(const Json &fields) {
    // GDB 12 uses printf's %#o for inferior status. Do not apply that
    // convention to decimal thread IDs, source lines or request tokens.
    auto text = Field(fields, "exit-code", Json::STRING).str;
    int code = Number(text, 0, text.starts_with('0') ? 8 : 10);
    Require(code <= 255);
    return code;
}

// Only the target's signal name is machine-readable. Never infer a
// signal from a translated message or the debugger's own exit code.
optional<int> ExitSignal(const string &name) {
#ifdef __linux__
    static const map<string, int> signals {
        {"SIGHUP", SIGHUP}, {"SIGINT", SIGINT}, {"SIGQUIT", SIGQUIT}, {"SIGILL", SIGILL},
        {"SIGTRAP", SIGTRAP}, {"SIGABRT", SIGABRT}, {"SIGBUS", SIGBUS}, {"SIGFPE", SIGFPE},
        {"SIGKILL", SIGKILL}, {"SIGUSR1", SIGUSR1}, {"SIGSEGV", SIGSEGV}, {"SIGUSR2", SIGUSR2},
        {"SIGPIPE", SIGPIPE}, {"SIGALRM", SIGALRM}, {"SIGTERM", SIGTERM}, {"SIGXCPU", SIGXCPU},
        {"SIGXFSZ", SIGXFSZ}, {"SIGVTALRM", SIGVTALRM}, {"SIGPROF", SIGPROF}, {"SIGSYS", SIGSYS},
        {"SIGIO", SIGIO}, {"SIGPWR", SIGPWR}
    };
    auto it = signals.find(name);
    if (it != signals.end()) return it->second;
#else
    // Non-Linux hosts replay the Linux SIGKILL fixture only.
    if (name == "SIGKILL") return 9;
#endif
    return {};
}

uint64_t Address(const Json &frame) {
    auto text = frame.Str("addr");
    if (!text.starts_with("0x")) return 0;
    uint64_t n;
    auto [end, error] = from_chars(text.data() + 2, text.data() + text.size(), n, 16);
    return error == errc{} && end == text.data() + text.size() && n != UINT64_MAX ? n : 0;
}

struct Snapshot {
    DebugPause pause;
    vector<string> callers;
    uint64_t pc = 0;

    bool Has(const string &c) const {
        const DebugNativeValue *value = nullptr;
        for (auto &v : pause.locals) {
            if (v.c != c) continue;
            if (value || v.status != DebugNativeValue::Scalar) return false;
            value = &v;
        }
        return value && debug_detail::Variable({ c, "storage", value->type, "known", {}, value->text });
    }
};

class Adapter {
    const DebugTarget &target;
    DebugReport &report;
    const DebugRequest &request;
    DebugSession session;
    int seq = 0, pid = 0, tid = 0, breakpoint = 0;
    uint64_t bp_address = 0;
    string group, bp_function, pending;
    set<int> threads;
    bool group_exited = false;
    bool started = false, launching = false, running = false, resumed = false;
    bool thread_ended = false, ambiguous = false;
    optional<int> group_status;
    optional<Json> stop;
    Snapshot first;

    optional<DebugLocation> Location(const Json &frame) const {
        if (!frame.Get("line") || frame.Get("from")) return {};
        return target.Location(frame.Str("fullname"), Number(frame.Str("line")));
    }

    void Resolve(const Json &bp) {
        auto location = Location(bp);
        if (location) report.resolved = location;
        auto &groups = bp.Arr("thread-groups");
        auto address = Address(bp);
        auto function = bp.Str("func");
        if (stop) Require(bp_address == address && bp_function == function, "breakpoint_unresolved");
        bp_address = address;
        bp_function = function;
        Require(location && *location == request.location && bp.Str("enabled") == "y" &&
                bp.Str("type") == "breakpoint" && bp_address && !bp.Get("pending") &&
                groups.size() == 1 && groups.front().str == group, "breakpoint_unresolved");
    }

    // Only async records can prove execution. A result token acknowledges
    // the command, never a stop. Either can arrive first.
    void Event(mi::Record record) {
        auto &name = record.name;
        auto &f = record.fields;
        if (record.kind == '*') {
            Require(record.token.empty() || record.token == to_string(seq));
            Require(running && !stop && pid > 1);
            if (name == "running") {
                auto thread = f.Str("thread-id");
                Require(!group_exited && (thread == "all" || (tid && Number(thread) == tid)));
                resumed = true;
            } else {
                Require(name == "stopped" && resumed);
                stop = std::move(f);
            }
        } else if (record.kind == '=') {
            if (name == "thread-group-added") {
                Require(group.empty());
                group = f.Str("id");
                Require(!group.empty());
            } else if (name == "thread-group-started") {
                if (!launching || pid || group.empty() || f.Str("id") != group) {
                    ambiguous = true;
                    throw Failure{"protocol_error"};
                }
                pid = Number(f.Str("pid"), 2);
                session.TrackInferior(pid, target.program);
            } else if (name == "thread-group-exited") {
                Require(pid && f.Str("id") == group && !group_exited && running && !stop);
                group_exited = true;
                if (f.Get("exit-code")) group_status = ExitCode(f);
            } else if (name == "thread-created") {
                Require(pid && !group_exited && f.Str("group-id") == group);
                Require(threads.insert(Number(f.Str("id"))).second);
            } else if (name == "thread-exited") {
                auto id = Number(f.Str("id"));
                Require(f.Str("group-id") == group && threads.erase(id) == 1);
                if (id == tid) thread_ended = true;
            } else if (name == "breakpoint-modified") {
                auto &bp = Field(f, "bkpt");
                Require(breakpoint && Number(bp.Str("number")) == breakpoint);
                Resolve(bp); // PIE relocation can legitimately change its address.
            } else if (name == "breakpoint-deleted") {
                Require(!breakpoint);
            }
        }
    }

    Json Command(const string &command, const char *failure = "protocol_error") {
        Require(pending.empty());
        pending = to_string(++seq);
        session.Send(pending + command);
        for (;;) {
            auto record = mi::Parse(session.Receive());
            if (record.kind == '^') {
                Require(record.token == pending);
                pending.clear();
                if (record.name == "error") throw Failure{failure};
                Require(record.name == (running ? "running" : "done"));
                return std::move(record.fields);
            }
            Event(std::move(record));
        }
    }

    void Configure(vector<string> command) {
        command.insert(command.end(), {"--nx", "--nh", "--quiet", "--interpreter=mi2", "-iex", "set auto-load off"});
        session.Start(command, target.directory);
        started = true;
        for (;;) {
            auto record = mi::Parse(session.Receive());
            if (record.kind == '>') break;
            Require(record.kind != '^');
            Event(std::move(record));
        }
        constexpr auto unsupported = "unsupported_backend";
        Require(!group.empty(), unsupported);
        auto off = [&](const string &setting) {
            Require(Command("-gdb-show " + setting, unsupported).Str("value") == "off", unsupported);
        };
        for (auto name : {"local-gdbinit", "python-scripts", "gdb-scripts", "libthread-db"})
            off(cat("auto-load ", name));
        for (auto setting : {"may-call-functions off", "startup-with-shell off", "debuginfod enabled off",
                             "disable-randomization off", "print elements 32", "mi-async on", "confirm off"})
            Command(cat("-gdb-set ", setting), unsupported);
        off("may-call-functions");
        off("startup-with-shell");
        Command("-inferior-tty-set /dev/null", unsupported);
        Require(Command("-inferior-tty-show", unsupported).Str("inferior_tty_terminal") == "/dev/null", unsupported);
        Command("-environment-cd " + mi::Quote(target.cwd), "launch_failed");
        target.verify();
        Command("-file-exec-and-symbols " + mi::Quote(target.program), "launch_failed");
        auto result = Command(cat("-break-insert --source ", mi::Quote(target.source), " --line ",
                                  request.location.line), "breakpoint_unresolved");
        auto &bp = Field(result, "bkpt");
        breakpoint = Number(bp.Str("number"));
        Resolve(bp);
        session.PrepareInferior(target.program);
        target.verify();
    }

    static bool SameFrame(const Json &a, const Json &b) {
        return Address(a) && Address(a) == Address(b) && a.Str("func") == b.Str("func") &&
               a.Str("line") == b.Str("line") && a.Str("fullname") == b.Str("fullname") &&
               !a.Get("from") && !b.Get("from");
    }

    void Frames(Snapshot &snap, const Json &top) {
        auto info = Command(cat("-thread-info ", tid));
        auto &items = Field(info, "threads", Json::ARRAY).arr;
        Require(items.size() == 1 && Number(items.front().Str("id")) == tid &&
                items.front().Str("state") == "stopped" && SameFrame(top, Field(items.front(), "frame")));
        auto stack = Command(cat("-stack-list-frames --thread ", tid, " 0 ", DebugFrameLimit));
        auto &frames = Field(stack, "stack", Json::ARRAY).arr;
        Require(!frames.empty() && frames.size() <= DebugFrameLimit + 1 &&
                SameFrame(top, Field(frames.front(), "frame")));
        auto &pause = snap.pause;
        pause.function_c = top.Str("func");
        pause.native_top = true;
        pause.complete_stack = frames.size() <= DebugFrameLimit;
        snap.pc = Address(top);
        bool mapped = true;
        int level = 0;
        for (auto &item : frames) {
            auto &frame = Field(item, "frame");
            Require(Number(frame.Str("level"), 0) == level++);
            auto name = frame.Str("func");
            if (level > 1) {
                if (name.empty() || name == "??" || !Address(frame) || name == pause.function_c || frame.Get("from"))
                    pause.complete_stack = false;
                snap.callers.insert(snap.callers.end(),
                                    { name, frame.Str("addr"), frame.Str("fullname"), frame.Str("line") });
            }
            if (!mapped || pause.frames.size() == DebugFrameLimit) continue;
            auto location = Location(frame);
            auto fn = target.MapFrame(name, location);
            if (fn) pause.frames.push_back({ fn->name, fn->file, location->line });
            else mapped = false;
        }
        Require(!pause.frames.empty());
    }

    void Locals(DebugPause &pause, const DebugFunctionInfo &fn) {
        auto result = Command(cat("-stack-list-variables --thread ", tid, " --frame 0 --simple-values"));
        map<string, const DebugLocalInfo *> watched;
        for (auto &d : fn.locals) {
            if (!d.c.empty() && find(request.watch.begin(), request.watch.end(), d.name) != request.watch.end())
                watched.emplace(d.c, &d);
        }
        for (auto &v : Field(result, "variables", Json::ARRAY).arr) {
            auto decl = watched.find(v.Str("name"));
            if (decl == watched.end()) continue;
            // MI2 omits arg on locals and supplies "1" on parameters.
            // Preserve an invalid record as unavailable so duplicates can
            // never turn a conflicting binding into a readable one.
            if (decl->second->param ? v.Str("arg") != "1" : v.Get("arg") != nullptr) {
                pause.locals.push_back({decl->first, {}, {}, DebugNativeValue::Unavailable});
                continue;
            }
            auto type = v.Str("type"), text = v.Str("value");
            // For signed/unsigned char GDB renders both an integer and
            // a quoted character. Only the typed integer can be exposed.
            auto at = text.find(" '");
            if (at != string::npos && text.ends_with('\'') &&
                (type == "uint8_t" || type == "int8_t" || type == "gs_i8" || type == "gs_u8"))
                text.resize(at);
            pause.locals.push_back(DebugScalar(*decl->second, type, std::move(text)));
        }
    }

    void Pause(const Json &event) {
        auto reason = Field(event, "reason", Json::STRING).str;
        if (reason == "exited-signalled") {
            Require(group_exited && !group_status && !event.Get("exit-code"));
            auto signal = ExitSignal(Field(event, "signal-name", Json::STRING).str);
            if (signal) report.program = { "signaled", signal };
            report.interruption = "signal";
            throw Failure{"interrupted"};
        }
        if (reason == "exited" || reason == "exited-normally") {
            int code = reason == "exited" ? ExitCode(event) : 0;
            Require(group_status == code && (reason == "exited" || !event.Get("exit-code")));
            report.program = { "exited", code };
            return;
        }
        // A stale source invalidates snapshots, never an independently
        // confirmed process exit. The driver checks generation again at publication.
        target.verify();
        Require(!group_exited && session.InferiorAlive() && event.Str("stopped-threads") == "all");
        int thread = Number(event.Str("thread-id"));
        auto id = cat("t", thread);
        auto top = event.Get("frame");
        auto location = top ? Location(*top) : nullopt;
        auto fn = top ? target.MapFrame(top->Str("func"), location) : nullptr;
        auto interrupt = [&](const char *why) {
            report.interruption = why;
            report.interruption_thread = id;
            if (fn) report.actual = location;
            throw Failure { "interrupted" };
        };
        if (tid && (thread != tid || thread_ended)) interrupt("thread_changed");
        Require(threads.contains(thread));
        if (reason == "signal-received") interrupt("signal");
        if (reason == "breakpoint-hit" || event.Get("bkptno")) {
            if (!breakpoint || reason != "breakpoint-hit" || Number(event.Str("bkptno")) != breakpoint)
                interrupt("other_breakpoint");
        }
        if (!tid) {
            if (reason != "breakpoint-hit") interrupt("unexpected_stop");
            Require(fn && location == report.resolved && Address(*top) == bp_address &&
                    (bp_function.empty() || fn->c == bp_function), "breakpoint_unresolved");
            tid = thread;
        } else {
            if (reason != "end-stepping-range" || report.Complete()) interrupt("unexpected_stop");
            if (!fn) interrupt("unmapped_frame");
            if (location == report.resolved || Address(*top) == first.pc) interrupt("unexpected_stop");
        }
        Snapshot snap;
        auto &pause = snap.pause;
        pause.build = pause.run = report.build_id;
        pause.thread = id;
        pause.sequence = report.stops.size() + 1;
        Frames(snap, *top);
        Locals(pause, *fn);
        if (thread_ended) interrupt("thread_changed");
        Require(session.InferiorAlive());
        target.Record(pause);
        if (pause.sequence == 1) first = std::move(snap);
        else if (!first.callers.empty() && first.callers == snap.callers) {
            target.Compare(first.pause, pause, *fn, [&](const string &c) { return first.Has(c) && snap.Has(c); });
        }
    }

    void Resume(const string &command) {
        Require(!running && !stop && !group_exited);
        running = true;
        resumed = false;
        Command(command, launching ? "launch_failed" : "protocol_error");
        while (!stop) {
            auto record = mi::Parse(session.Receive());
            Require(record.kind != '^');
            Event(std::move(record));
        }
        running = launching = false;
        Pause(*stop);
        stop.reset();
    }

    void Run(const vector<string> &command) {
        Configure(command);
        launching = true;
        report.program.state = "unknown";
        Resume("-exec-run");
        if (report.stops.empty()) {
            report.outcome = "not_hit";
            return;
        }
        Command(cat("-break-delete ", exchange(breakpoint, 0)));
        if (request.next) {
            Resume(cat("-exec-next --thread ", tid));
            if (!report.Complete()) {
                report.interruption = "early_exit";
                report.outcome = "interrupted";
                return;
            }
        }
        Resume(cat("-exec-continue --thread ", tid));
        Require(report.program.state == "exited");
        report.outcome = "observed";
    }

    void Close() {
        bool ack = false, invalid = false, finished = false;
        bool exited = report.program.state == "exited" || report.program.state == "signaled";
        auto tail = [&](const string &line) {
            auto r = mi::Parse(line);
            if (r.kind == '^') {
                // A stop or relocation can abort the in-flight command.
                // Its one outstanding reply is not a duplicate exit ACK.
                if (!ack && !pending.empty() && r.token == pending && r.name != "exit") {
                    pending.clear();
                    return;
                }
                Require(!ack && r.token == to_string(seq) && r.name == "exit");
                ack = true;
            } else if (r.kind == '=' && r.name == "thread-group-started") {
                if (finished || !launching || pid || r.fields.Str("id") != group) ambiguous = true;
                else {
                    pid = Number(r.fields.Str("pid"), 2);
                    session.TrackInferior(pid, target.program);
                }
            } else if (exited) {
                Require(r.kind != '*' && !(r.kind == '=' && r.name == "thread-group-exited"));
            }
        };
        if (started) {
            try {
                session.BeginCleanup();
                session.SendGdbExit(++seq);
                while (!ack) tail(session.Receive());
            } catch (const Failure &) { invalid = true; }
        }
        bool ok = session.Finish(pid);
        finished = true;
        // A malformed reply must not hide a competing launch queued after it.
        for (auto &line : session.TakeRemaining()) {
            try { tail(line); }
            catch (const Failure &) { invalid = true; }
        }
        if (ambiguous || (launching && !pid && report.outcome != "launch_failed")) ok = false;
        if (ok && pid && !group_exited && report.outcome != "launch_failed")
            report.program.state = "terminated";
        report.cleanup = ok ? "confirmed" : "unconfirmed";
        // Even a signal stop must not hide a repeated or mismatched result.
        if ((session.ProtocolError() || invalid || ambiguous || (exited && !ack)) &&
            report.outcome != "timeout" && report.outcome != "cancelled") {
            report.outcome = "protocol_error";
            report.interruption.clear();
            report.interruption_thread.clear();
            report.actual.reset();
        }
    }

public:
    explicit Adapter(const DebugTarget &t)
        : target(t), report(t.report), request(*report.request), session(t.deadline, t.cancel, true) {}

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

void RunDebugMi(const vector<string> &command, const DebugTarget &target) {
    Adapter(target).Execute(command);
}

}  // namespace goose
