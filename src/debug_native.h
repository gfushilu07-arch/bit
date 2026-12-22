// Only the build owner authorizes a launch. Both native adapters use its
// verified source spellings, declarations, deadline and generation checks.
#pragma once
#include "debug_values.h"

namespace goose {

struct DebugTarget {
    DebugReport &report;
    const vector<DebugFunctionInfo> &functions;
    string program, source, cwd, directory;
    map<string, string> sources;  // Absolute path -> project or @dependency spelling.
    ProcessDeadline deadline;
    const atomic<bool> &cancel;
    function<void()> verify;

    optional<DebugLocation> Location(const string &path, int line) const {
        auto found = sources.find(path);
        if (found == sources.end() || line < 1) return {};
        return DebugLocation { found->second, line };
    }

    const DebugFunctionInfo *MapFrame(const string &symbol, const optional<DebugLocation> &location) const {
        if (!location) return nullptr;
        const DebugFunctionInfo *result = nullptr;
        for (auto &fn : functions) {
            if (fn.c != symbol) continue;
            if (result || fn.file != location->path || location->line < fn.line || location->line > fn.end)
                return nullptr;
            result = &fn;
        }
        return result;
    }

    void Record(const DebugPause &pause) const {
        verify();
        DebugValues values { report.build_id, functions, report.request->watch };
        report.stops.push_back({ pause.thread, pause.sequence == 1 ? "breakpoint" : "step",
                                 pause.frames, values.Read(pause) });
    }

    // The adapter must separately prove native caller and thread continuity.
    // Restrict comparisons to a single straight initializer in the same body.
    void Compare(DebugPause &first, DebugPause &next, const DebugFunctionInfo &fn,
                 const function<bool(const string &)> &has_storage) const {
        int line = first.frames.front().line;
        if (next.frames.front().line - line != 1) return;
        for (auto &d : fn.locals) {
            if (d.line == line && d.init_line == line && d.straight && !d.param && !d.loop && !d.folded &&
                !d.c.empty() && has_storage(d.c)) {
                first.invocation = next.invocation = "straight";
                DebugValues values { report.build_id, functions, report.request->watch };
                report.changes = values.Compare(first, next);
                return;
            }
        }
    }
};

inline DebugNativeValue DebugScalar(const DebugLocalInfo &decl, const string &type, string text) {
    DebugNativeValue value { decl.c, decl.type, {}, DebugNativeValue::Unavailable };
    if (decl.type.empty()) return value;
    if (decl.type == "bool") {
        if (type != "uint8_t" || (text != "0" && text != "1")) return value;
        text = text == "1" ? "true" : "false";
    } else {
        auto native = cat(decl.type[0] == 'u' ? "uint" : "int", decl.type.substr(1), "_t");
        if (type != native && type != cat("gs_", decl.type)) return value;
    }
    if (text.size() <= 20) {
        value.text = std::move(text);
        value.status = DebugNativeValue::Scalar;
    }
    return value;
}

}  // namespace goose
