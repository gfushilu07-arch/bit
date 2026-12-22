// Native debug contract for bit debug --json=1. Included after lexer.h and json.h.
// No process, filesystem discovery or debugger-specific protocol lives here.
#pragma once
#include "project_names.h"

namespace goose {

constexpr size_t DebugByteLimit = 16384, DebugFrameLimit = 8, DebugWatchLimit = 16;

struct DebugLocation {
    string path;
    int line = 0;
    bool operator==(const DebugLocation &) const = default;
};

struct DebugRequest {
    string project, test;
    DebugLocation location;
    vector<string> watch;
    int next = 0, timeout_ms = 10000;
    static constexpr bool locked = true, offline = true;
    inline static const vector<string> flags { "-g", "-O0" };
};

struct DebugProgram {
    string state = "not_started";
    optional<int> status;  // Natural exit code or signal, never the adapter's status.
};

struct DebugVariable {
    string name, binding, type, state, reason;
    optional<string> value;
};

struct DebugFrame {
    string function, path;
    int line = 0;
    bool operator==(const DebugFrame &) const = default;
};

struct DebugStop {
    string thread, reason;
    vector<DebugFrame> frames;
    vector<DebugVariable> variables;
};

struct DebugChange {
    string binding, kind;
};

struct DebugReport {
    bool json = true;
    optional<DebugRequest> request;
    string build_id, adapter;
    optional<DebugLocation> resolved;
    vector<DebugStop> stops;
    vector<DebugChange> changes;  // Supplied only after proving call and binding identity.
    string outcome = "invalid_request", interruption;
    string interruption_thread;
    optional<DebugLocation> actual;
    DebugProgram program;
    string cleanup = "not_needed";
    int64_t elapsed_ms = 0;

    bool Complete() const {
        return request && (request->next == 0 || request->next == 1) &&
               stops.size() == size_t(1 + request->next);
    }
};

namespace debug_detail {

inline bool Text(string_view s) {
    if (s.empty()) return false;
    while (!s.empty()) {
        auto c = Utf8CharAt(s.data(), s.data() + s.size());
        if (c.empty() || (uint8_t)c.front() < 32 || c.front() == 127) return false;
        s.remove_prefix(c.size());
    }
    return true;
}

inline bool Id(string_view s) {
    return !s.empty() && s.size() <= 128 && s.find_first_not_of(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") == string_view::npos;
}

inline bool Path(string_view s) {
    if (!Text(s) || s.find('\\') != s.npos) return false;
    if (s.starts_with('@')) {
        auto slash = s.find('/');
        if (slash == s.npos || !ProjectImportName(string(s.substr(1, slash - 1)))) return false;
        s.remove_prefix(slash + 1);
    }
    if (s.size() >= 2 && isalpha((uint8_t)s[0]) && s[1] == ':') return false;
    for (;;) {
        auto slash = s.find('/');
        auto part = s.substr(0, slash);
        if (part.empty() || part == "." || part == "..") return false;
        if (slash == s.npos) return true;
        s.remove_prefix(slash + 1);
    }
}

inline bool Positive(string_view s, int &value) {
    auto [end, error] = from_chars(s.data(), s.data() + s.size(), value);
    return error == errc{} && end == s.data() + s.size() && value > 0;
}

inline bool Request(const DebugRequest &q) {
    if (!q.test.starts_with("tests/") || !ProjectTestName(string_view(q.test).substr(6)) ||
        !Path(q.test) || !Path(q.location.path) || q.location.line < 1 || q.timeout_ms < 1 ||
        (q.next != 0 && q.next != 1) || q.watch.empty() || q.watch.size() > DebugWatchLimit) return false;
    set<string_view> unique;
    for (auto &name : q.watch)
        if (!ProjectImportName(name) || !unique.insert(name).second) return false;
    return true;
}

}  // namespace debug_detail

// A missing or unsupported format has no agreed wire representation.
// Other invalid requests may emit a minimal error, never untrusted inputs.
inline bool ParseDebugRequest(const vector<string> &args, DebugReport &r) {
    r = {};
    r.json = false;
    for (auto &arg : args) {
        if (arg == "--json=1") r.json = true;
        else if (arg == "--json" || arg.starts_with("--json=")) {
            r.json = false;
            return false;
        }
    }
    if (!r.json) return false;
    DebugRequest q;
    set<string_view> seen;
    for (size_t i = 0; i < args.size(); ++i) {
        auto &key = args[i];
        if (!seen.insert(key).second) return false;
        if (key == "--json=1" || key == "--offline" || key == "--locked") continue;
        if (++i == args.size()) return false;
        string_view v = args[i];
        if (v.empty() || v.starts_with('-')) return false;
        if (key == "--test" || key == "--project" || key == "--break") {
            if (!debug_detail::Text(v)) {
                r.outcome = "unsupported_source_path";
                return false;
            }
            if (key == "--test") q.test = v;
            else if (key == "--project") q.project = v;
            else {
                auto colon = v.rfind(':');
                if (colon == v.npos || !debug_detail::Positive(v.substr(colon + 1), q.location.line))
                    return false;
                q.location.path = v.substr(0, colon);
            }
        } else if (key == "--watch") {
            for (;;) {
                auto comma = v.find(',');
                if (q.watch.size() == DebugWatchLimit) return false;
                q.watch.emplace_back(v.substr(0, comma));
                if (comma == v.npos) break;
                v.remove_prefix(comma + 1);
            }
        } else if (key == "--next") {
            if (v != "0" && v != "1") return false;
            q.next = v == "1";
        } else if (key == "--timeout-ms") {
            if (!debug_detail::Positive(v, q.timeout_ms)) return false;
        } else return false;
    }
    if (!debug_detail::Request(q)) return false;
    r.request = std::move(q);
    return true;
}

namespace debug_detail {

inline bool Variable(const DebugVariable &v) {
    if (!v.binding.empty() && !Id(v.binding)) return false;
    int bits = 0;
    if (!v.type.empty() && v.type != "bool") {
        if ((v.type[0] != 'i' && v.type[0] != 'u') ||
            !Positive(string_view(v.type).substr(1), bits) || to_string(bits) != v.type.substr(1) ||
            (bits != 8 && bits != 16 && bits != 32 && bits != 64)) return false;
    }
    if (v.state != "known") {
        if (v.value) return false;
        if (v.reason == "ambiguous_binding" && !v.binding.empty()) return false;
        if (v.state == "redacted") return v.reason == "policy";
        if (v.state == "out_of_scope" || v.state == "optimized_out") return v.state == v.reason;
        return v.state == "unknown" &&
               (v.reason == "declaration_line" || v.reason == "ambiguous_binding" ||
                v.reason == "unproven_init" || v.reason == "missing_mapping" ||
                v.reason == "unavailable" || v.reason == "unsupported_type");
    }
    if (!v.value || v.type.empty() || v.binding.empty() || !v.reason.empty()) return false;
    auto &s = *v.value;
    if (v.type == "bool") return s == "true" || s == "false";
    auto decimal = [&](auto &n) {
        auto [end, error] = from_chars(s.data(), s.data() + s.size(), n);
        return error == errc{} && end == s.data() + s.size() && to_string(n) == s;
    };
    if (v.type[0] == 'u') {
        uint64_t n;
        return decimal(n) && (bits == 64 || n < (uint64_t(1) << bits));
    }
    int64_t n;
    if (!decimal(n)) return false;
    if (bits == 64) return true;
    auto limit = int64_t(1) << (bits - 1);
    return n >= -limit && n < limit;
}

inline bool Recursive(const vector<DebugFrame> &frames) {
    set<pair<string_view, string_view>> seen;
    for (const auto &f : frames)
        if (!seen.emplace(f.path, f.function).second) return true;
    return false;
}

inline bool Stops(const DebugReport &r) {
    if (r.stops.empty()) return r.changes.empty();
    if (!r.request || !r.resolved || r.build_id.empty() || r.adapter.empty() ||
        r.program.state == "not_started" || r.stops.size() > size_t(1 + r.request->next) ||
        *r.resolved != r.request->location) return false;
    auto &first = r.stops.front();
    map<string, const DebugVariable *> bindings[2];
    for (size_t i = 0; i < r.stops.size(); ++i) {
        auto &s = r.stops[i];
        if (s.frames.empty() || !Id(s.thread) || s.thread != first.thread ||
            s.reason != (i ? "step" : "breakpoint") || s.variables.size() != r.request->watch.size())
            return false;
        for (auto &f : s.frames)
            if (!Text(f.function) || f.function.find_first_of("/\\") != string::npos ||
                !Path(f.path) || f.line < 1) return false;
        for (size_t j = 0; j < s.variables.size(); ++j) {
            auto &v = s.variables[j];
            if (v.name != r.request->watch[j] || !Variable(v)) return false;
            if (!v.binding.empty() && !bindings[i].emplace(v.binding, &v).second) return false;
        }
    }
    auto &top = first.frames.front();
    if (top.path != r.resolved->path || top.line != r.resolved->line) return false;
    if (r.stops.size() == 2) {
        auto &next = r.stops[1].frames.front();
        if (top.path == next.path && top.line == next.line) return false;
    }
    for (auto &[id, v] : bindings[1]) {
        auto it = bindings[0].find(id);
        if (it == bindings[0].end()) continue;
        auto old = it->second;
        auto &next = r.stops[1].frames.front();
        if (top.path != next.path || top.function != next.function) return false;
        if (old->name != v->name || (!old->type.empty() && !v->type.empty() && old->type != v->type))
            return false;
    }
    if (r.changes.empty()) return true;
    if (r.stops.size() != 2) return false;
    // The producer must prove call identity. Reject contradictory evidence
    // before any callers can disappear under the frame or byte limits.
    const auto &frames = r.stops[1].frames;
    if (Recursive(frames) || top.function != frames.front().function || top.path != frames.front().path ||
        !equal(first.frames.begin() + 1, first.frames.end(), frames.begin() + 1, frames.end()))
        return false;
    set<string_view> seen;
    for (auto &c : r.changes) {
        auto before = bindings[0].find(c.binding), after = bindings[1].find(c.binding);
        if (before == bindings[0].end() || after == bindings[1].end() ||
            !seen.insert(c.binding).second || !after->second->value) return false;
        const auto &old = *before->second;
        if (old.type != after->second->type) return false;
        if (old.value) {
            if (c.kind != "changed" || old.value == after->second->value) return false;
        } else if (c.kind != "first_readable" || old.reason != "declaration_line" ||
                   frames.front().line - top.line != 1) return false;
    }
    return true;
}

inline bool Valid(const DebugReport &r) {
    auto &p = r.program;
    bool idle = p.state == "not_started", exited = p.state == "exited";
    if (r.elapsed_ms < 0 || (!r.build_id.empty() && !Id(r.build_id)) ||
        (!r.adapter.empty() && r.adapter != "lldb-dap" && r.adapter != "gdb-mi2") ||
        (r.request && !Request(*r.request)) ||
        (r.resolved && (!Path(r.resolved->path) || r.resolved->line < 1)) ||
        (r.cleanup != "confirmed" && r.cleanup != "unconfirmed" && !(idle && r.cleanup == "not_needed")))
        return false;
    if (p.state == "signaled") {
        if (!p.status || *p.status <= 0) return false;
    } else if (exited != p.status.has_value() ||
               (!idle && !exited && p.state != "unknown" && p.state != "terminated")) return false;
    if (!Stops(r)) return false;
    const auto &outcome = r.outcome;
    if (outcome == "interrupted") {
        auto &why = r.interruption;
        if (idle || (!r.interruption_thread.empty() && !Id(r.interruption_thread)) ||
            (r.actual && (!Path(r.actual->path) || r.actual->line < 1))) return false;
        if (why == "early_exit") return exited && r.stops.size() == 1 && !r.Complete();
        return why == "signal" || why == "other_breakpoint" || why == "thread_changed" ||
               why == "unmapped_frame" || why == "unexpected_stop";
    }
    if (!r.interruption.empty() || !r.interruption_thread.empty() || r.actual) return false;
    if (outcome == "observed") return exited && r.Complete();
    if (outcome == "not_hit")
        return exited && r.stops.empty() && r.request && !r.build_id.empty() && !r.adapter.empty() &&
               r.resolved && *r.resolved == r.request->location;
    if (outcome == "invalid_request" || outcome == "unsupported_source_path" ||
        outcome == "unsupported_backend" || outcome == "build_failed") return idle;
    if (outcome == "launch_failed") return r.stops.empty() && (idle || p.state == "unknown");
    if (outcome == "breakpoint_unresolved" || outcome == "stale_source") return r.stops.empty();
    return outcome == "timeout" || outcome == "cancelled" || outcome == "protocol_error";
}

// Decide once, with all the evidence still present. Missing or contradictory
// observations have no valid wire representation.
inline optional<int> CheckedExitCode(const DebugReport &r) {
    if (!Valid(r)) return nullopt;
    if (r.cleanup == "unconfirmed") return 1;
    if (r.outcome == "invalid_request" || r.outcome == "unsupported_source_path" ||
        r.outcome == "unsupported_backend") return 2;
    return r.outcome == "observed" ? 0 : 1;
}

// Count complete records, never slice JSON or a UTF-8 string. The first
// frame of each requested stop and terminal state have priority.
struct Omitted {
    int64_t frames = 0, variables = 0, changes = 0;

    void DropChanges(DebugReport &r) {
        changes += int64_t(r.changes.size());
        r.changes.clear();
    }
};

inline string Encode(const DebugReport &r, const Omitted &omit) {
    JsonOut out;
    auto location = [&](const auto &f) {
        out.Member("path", f.path);
        out.Member("line", f.line);
    };
    out.BeginObject();
    out.Member("format", 1);
    if (r.request) {
        auto &q = *r.request;
        out.Member("test", q.test);
        out.Member("timeout_ms", q.timeout_ms);
        out.Key("requested"); out.BeginObject();
        location(q.location);
        out.Member("next", q.next);
        out.Key("watch"); out.BeginArray();
        for (auto &name : q.watch) out.Str(name);
        out.EndArray(); out.EndObject();
    }
    if (!r.build_id.empty()) {
        out.Key("build"); out.BeginObject();
        out.Member("id", r.build_id);
        out.Member("mode", "native");
        out.Member("source", r.outcome == "stale_source" ? "stale" : "matched");
        out.Key("flags"); out.BeginArray();
        for (auto &flag : DebugRequest::flags) out.Str(flag);
        out.EndArray(); out.EndObject();
    }
    if (!r.adapter.empty()) out.Member("adapter", r.adapter);
    if (r.resolved) {
        out.Key("resolved"); out.BeginObject(); location(*r.resolved); out.EndObject();
    }
    if (!r.interruption.empty()) {
        out.Key("interruption"); out.BeginObject();
        out.Member("reason", r.interruption);
        if (!r.interruption_thread.empty()) out.Member("thread", r.interruption_thread);
        if (r.actual) {
            out.Key("actual"); out.BeginObject(); location(*r.actual); out.EndObject();
        }
        out.EndObject();
    }
    out.Member("outcome", r.outcome);
    out.Member("observation", r.stops.empty() ? "none" : r.Complete() ? "complete" : "partial");
    out.Key("program"); out.BeginObject();
    out.Member("state", r.program.state);
    if (r.program.status)
        out.Member(r.program.state == "exited" ? "exit_code" : "signal", *r.program.status);
    out.EndObject();
    out.Member("cleanup", r.cleanup);
    out.Member("elapsed_ms", r.elapsed_ms);
    bool truncated = omit.frames || omit.variables || omit.changes || r.outcome == "report_limit";
    out.Member("truncated", truncated);
    if (truncated) {
        out.Key("omitted"); out.BeginObject();
        out.Member("frames", omit.frames);
        out.Member("variables", omit.variables);
        out.Member("changes", omit.changes);
        out.EndObject();
    }
    out.Key("stops"); out.BeginArray();
    int index = 0;
    for (auto &s : r.stops) {
        out.BeginObject();
        out.Member("stop", ++index);
        out.Member("reason", s.reason);
        out.Member("thread", s.thread);
        out.Key("frames"); out.BeginArray();
        for (auto &f : s.frames) {
            out.BeginObject();
            out.Member("function", f.function);
            location(f);
            out.EndObject();
        }
        out.EndArray();
        out.Key("variables"); out.BeginArray();
        for (auto &v : s.variables) {
            out.BeginObject();
            out.Member("name", v.name);
            out.Member("state", v.state);
            if (!v.type.empty()) out.Member("type", v.type);
            if (!v.binding.empty()) out.Member("binding", v.binding);
            if (v.value) out.Member("value", *v.value);
            else out.Member("reason", v.reason);
            out.EndObject();
        }
        out.EndArray(); out.EndObject();
    }
    out.EndArray();
    if (!r.changes.empty()) {
        out.Key("changes"); out.BeginArray();
        for (auto &c : r.changes) {
            out.BeginObject();
            out.Member("binding", c.binding);
            out.Member("kind", c.kind);
            out.Member("from", 1);
            out.Member("to", 2);
            out.EndObject();
        }
        out.EndArray();
    }
    out.EndObject();
    out.s += '\n';
    return std::move(out.s);
}

inline bool Trim(DebugReport &r, Omitted &omit) {
    DebugStop *deepest = nullptr, *widest = nullptr;
    for (auto &stop : r.stops) {
        if (stop.frames.size() > 1 && (!deepest || deepest->frames.size() < stop.frames.size()))
            deepest = &stop;
        if (!stop.variables.empty() && (!widest || widest->variables.size() < stop.variables.size()))
            widest = &stop;
    }
    if (deepest) {
        deepest->frames.pop_back();
        ++omit.frames;
    } else if (r.changes.empty() && widest) {
        widest->variables.pop_back();
        ++omit.variables;
    } else if (r.changes.empty()) {
        omit.frames += int64_t(r.stops.size());
        r.stops.clear();
        r.request.reset();
        r.resolved.reset();
        r.adapter.clear();
        r.build_id.clear();
        r.interruption.clear();
        r.interruption_thread.clear();
        r.actual.reset();
        r.outcome = "report_limit";
        return false;
    }
    // Once any caller is lost, the consumer cannot check call identity.
    omit.DropChanges(r);
    return true;
}

// Validate before reducing the report. A missing or inconsistent observation
// must not turn into a success because the offending field was trimmed.
inline int Prepare(DebugReport &r, string &bytes) {
    if (!r.json) return 2;
    if (r.outcome == "stale_source") {
        r.stops.clear();
        r.changes.clear();
        r.interruption.clear();
        r.interruption_thread.clear();
        r.actual.reset();
        r.resolved.reset();
    }
    auto code = debug_detail::CheckedExitCode(r);
    if (!code) return 1;
    debug_detail::Omitted omit;
    for (auto &s : r.stops) {
        if (s.frames.size() <= DebugFrameLimit) continue;
        omit.frames += int64_t(s.frames.size() - DebugFrameLimit);
        s.frames.resize(DebugFrameLimit);
    }
    if (omit.frames) omit.DropChanges(r);
    bytes = Encode(r, omit);
    while (bytes.size() > DebugByteLimit) {
        bool more = debug_detail::Trim(r, omit);
        bytes = debug_detail::Encode(r, omit);
        if (!more) return 1;  // A fixed-size report_limit replaces the original outcome.
    }
    return *code;
}

}  // namespace debug_detail

// Include the wire budget in the decision even for callers that do not
// write a report. Only a subsequent I/O failure can override this code.
inline int DebugExitCode(const DebugReport &r) {
    auto copy = r;
    string bytes;
    return debug_detail::Prepare(copy, bytes);
}

inline int WriteDebugReport(DebugReport r, FILE *stream = stdout) {
    string bytes;
    auto code = debug_detail::Prepare(r, bytes);
    if (!r.json && (fputs("debug requires --json=1\n", stderr) == EOF || fflush(stderr))) return 1;
    if (bytes.empty()) return code;
    if (bytes.size() > DebugByteLimit || fwrite(bytes.data(), 1, bytes.size(), stream) != bytes.size() ||
        fflush(stream) || ferror(stream)) return 1;
    return code;
}

}  // namespace goose
