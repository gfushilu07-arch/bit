// Source-level observations for one verified build. Adapters decode native
// records into data. Nothing here sends expressions or commands to a debugger.
#pragma once
#include "debug_declarations.h"
#include "debug_report.h"

namespace goose {

inline void WriteDebugDeclarations(JsonOut &out, const vector<DebugFunctionInfo> &functions) {
    out.Key("declarations"); out.BeginArray();
    for (const auto &fn : functions) {
        out.BeginObject();
        out.Member("c", fn.c);
        out.Member("name", fn.name);
        out.Member("file", fn.file);
        out.Member("line", fn.line);
        out.Member("end", fn.end);
        out.Key("locals"); out.BeginArray();
        for (const auto &v : fn.locals) {
            out.BeginObject();
            out.Member("ordinal", v.ordinal);
            out.Member("name", v.name);
            out.Member("c", v.c);
            out.Member("type", v.type);
            out.Member("line", v.line);
            out.Member("col", v.col);
            out.Member("end", v.end);
            out.Member("init_line", v.init_line);
            out.Member("init_col", v.init_col);
            out.Member("param", v.param);
            out.Member("straight", v.straight);
            out.Member("loop", v.loop);
            out.Member("folded", v.folded);
            out.EndObject();
        }
        out.EndArray();
        out.EndObject();
    }
    out.EndArray();
}

// The adapter supplies an independent invocation witness, never a protocol
// frame number or an address shown by the debugger. Leave it empty if unknown.
struct DebugNativeValue {
    enum Status { Scalar, Unavailable, OptimizedOut, Redacted };
    string c, type, text;
    Status status = Unavailable;
};

struct DebugPause {
    string build, run, thread, invocation, function_c;
    uint64_t sequence = 0;
    // The first mapped frame may be a caller suspended inside a runtime
    // function. A truncated tail is independent of proof of the native top.
    bool native_top = false, complete_stack = false;
    vector<DebugFrame> frames;
    vector<DebugNativeValue> locals;
};

struct DebugValues {
    string_view build;
    const vector<DebugFunctionInfo> &functions;
    const vector<string> &watch;
private:
    const DebugFunctionInfo *Function(const DebugPause &pause) const {
        if (build.empty() || pause.build != build || !pause.native_top ||
            pause.frames.empty() || pause.function_c.empty()) return nullptr;
        const auto &frame = pause.frames.front();
        const DebugFunctionInfo *found = nullptr;
        for (const auto &fn : functions) {
            if (fn.c != pause.function_c) continue;
            if (found || fn.file != frame.path || fn.name != frame.function || fn.line <= 0 ||
                frame.line < fn.line || frame.line > fn.end) return nullptr;
            found = &fn;
        }
        return found;
    }

    DebugVariable Project(const DebugPause &pause, const DebugFunctionInfo *fn, const string &name) const {
        DebugVariable v { name, {}, {}, "unknown", "missing_mapping", {} };
        if (!fn) return v;
        int line = pause.frames.front().line;
        const DebugLocalInfo *local = nullptr;
        bool declared = false;
        for (const auto &d : fn->locals) {
            if (d.name != name) continue;
            declared = true;
            if (d.line <= 0 || d.end < d.line || d.end > fn->end) return v;
            if (line < d.line || line > d.end) continue;
            // A line alone cannot select one of two branches. Include
            // declarations with no C storage before attempting a lookup.
            if (local) {
                v.reason = "ambiguous_binding";
                return v;
            }
            local = &d;
        }
        if (!local) {
            if (declared) v.state = v.reason = "out_of_scope";
            return v;
        }
        const auto &d = *local;
        if (d.col <= 0 || d.ordinal <= 0 || d.line < fn->line) return v;
        if (count_if(fn->locals.begin(), fn->locals.end(), [&](const auto &item) {
            return item.ordinal == d.ordinal || (!d.c.empty() && item.c == d.c);
        }) != 1) {
            v.reason = "ambiguous_binding";
            return v;
        }
        // Within this build the function ordinal includes file and
        // specialization. The local ordinal includes unmaterialized shadows.
        v.binding = cat("b", build, "_f", fn - functions.data(), "_v", d.ordinal);
        if (d.type.empty()) {
            if (d.loop || d.init_line == 0) v.reason = "unproven_init";
            return v;
        }
        v.type = d.type;
        if (!debug_detail::Variable(v)) {
            v.type.clear();
            v.reason = "unsupported_type";
            return v;
        }
        if (!d.param && d.line == line) {
            v.reason = "declaration_line";
            return v;
        }
        // Folding removes storage even while a multi-line initializer is
        // still being evaluated. It cannot prove that initialization ended.
        if (!d.param && (d.init_line < d.line || d.init_col <= 0 || line <= d.init_line)) {
            v.reason = "unproven_init";
            return v;
        }
        if (d.folded) {
            v.state = v.reason = "optimized_out";
            return v;
        }
        // The compiler proves domination only for value arguments and
        // simple declarations directly in the function's outer block.
        if (!d.straight || d.loop || d.init_line != d.line || d.init_col <= d.col) {
            v.reason = "unproven_init";
            return v;
        }
        if (d.c.empty()) return v;
        v.reason = "unavailable";
        const DebugNativeValue *native = nullptr;
        for (const auto &n : pause.locals) {
            if (n.c != d.c) continue;
            if (native) return v;
            native = &n;
        }
        if (!native) return v;
        if (native->status == DebugNativeValue::Redacted) {
            v.state = "redacted";
            v.reason = "policy";
        } else if (native->type != v.type) {
            return v;
        } else if (native->status == DebugNativeValue::OptimizedOut) {
            v.state = v.reason = "optimized_out";
        } else if (native->status == DebugNativeValue::Scalar && native->text.size() <= 20) {
            auto candidate = v;
            candidate.state = "known";
            candidate.reason.clear();
            candidate.value = native->text;
            if (debug_detail::Variable(candidate)) return candidate;
        }
        return v;
    }

public:
    vector<DebugVariable> Read(const DebugPause &pause) const {
        vector<DebugVariable> values;
        auto fn = Function(pause);
        for (const auto &name : watch) values.push_back(Project(pause, fn, name));
        return values;
    }

    vector<DebugChange> Compare(const DebugPause &a, const DebugPause &b) const {
        auto fn = Function(a);
        if (!fn || fn != Function(b) || a.run.empty() || a.run != b.run ||
            a.thread.empty() || a.thread != b.thread || a.invocation.empty() || a.invocation != b.invocation ||
            !a.sequence || b.sequence <= a.sequence || b.sequence - a.sequence != 1 ||
            !a.complete_stack || !b.complete_stack || a.frames.size() > DebugFrameLimit ||
            a.frames.front().line == b.frames.front().line ||
            !equal(a.frames.begin() + 1, a.frames.end(), b.frames.begin() + 1, b.frames.end())) return {};
        if (debug_detail::Recursive(a.frames)) return {};

        vector<DebugChange> changes;
        auto before = Read(a), after = Read(b);
        for (size_t i = 0; i < before.size(); ++i) {
            auto &old = before[i], &now = after[i];
            if (!now.value || old.binding != now.binding || old.type != now.type) continue;
            if (old.value && old.value != now.value) changes.push_back({ now.binding, "changed" });
            else if (!old.value && old.reason == "declaration_line" &&
                     b.frames.front().line - a.frames.front().line == 1)
                changes.push_back({ now.binding, "first_readable" });
        }
        return changes;
    }
};

}  // namespace goose
