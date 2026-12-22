// Test-only deserializer for recorded frames and the private manifest.
// Production code consumes the compiler's in-memory declarations directly.
#include "../src/includes.h"
#include "../src/utils.h"
#include "../src/lexer.h"
#include "../src/json.h"
#include "../src/debug_values.h"
#include <iostream>

using namespace goose;

static int Number(const Json &v, const char *key) {
    auto p = v.Get(key);
    return p && p->integer_token && p->num >= 0 && p->num <= INT32_MAX ? (int)p->num : 0;
}

static bool Flag(const Json &v, const char *key) {
    auto p = v.Get(key);
    return p && p->kind == Json::BOOL && p->b;
}

static DebugPause Pause(const Json &src) {
    DebugPause p;
    p.build = src.Str("build");
    p.run = src.Str("run");
    p.thread = src.Str("thread");
    p.invocation = src.Str("invocation");
    p.sequence = Number(src, "sequence");
    p.function_c = src.Str("c");
    p.native_top = Flag(src, "top");
    p.complete_stack = Flag(src, "complete");
    for (const auto &frame : src.Arr("frames"))
        p.frames.push_back({frame.Str("function"), frame.Str("path"), Number(frame, "line")});
    for (const auto &v : src.Arr("locals")) {
        using V = DebugNativeValue;
        auto kind = v.Str("kind");
        p.locals.push_back({v.Str("c"), v.Str("type"), v.Str("value"),
            kind == "scalar" ? V::Scalar : kind == "optimized_out" ? V::OptimizedOut :
            kind == "redacted" ? V::Redacted : V::Unavailable});
    }
    return p;
}

int main() {
    string line;
    while (getline(cin, line)) {
        auto data = ParseJson(line);
        vector<DebugFunctionInfo> functions;
        for (const auto &f : data.Arr("declarations")) {
            DebugFunctionInfo fn {f.Str("c"), f.Str("name"), f.Str("file"), Number(f, "line"), Number(f, "end"), {}};
            for (const auto &v : f.Arr("locals"))
                fn.locals.push_back({v.Str("name"), v.Str("c"), v.Str("type"), Number(v, "line"), Number(v, "col"),
                    Number(v, "end"), Number(v, "init_line"), Number(v, "init_col"), Number(v, "ordinal"),
                    Flag(v, "param"), Flag(v, "straight"), Flag(v, "loop"), Flag(v, "folded")});
            functions.push_back(std::move(fn));
        }
        vector<string> watch;
        for (const auto &name : data.Arr("watch")) watch.push_back(name.str);
        string build = data.Str("id");
        DebugValues values {build, functions, watch};
        DebugReport r;
        vector<DebugPause> pauses;
        for (const auto &src : data.Arr("pauses")) {
            auto &p = pauses.emplace_back(Pause(src));
            r.stops.push_back({p.thread, r.stops.empty() ? "breakpoint" : "step", p.frames, values.Read(p)});
        }
        if (pauses.size() == 2) r.changes = values.Compare(pauses[0], pauses[1]);
        // A changed thread is an interruption to an adapter. Test each
        // projection independently without forging a successful wire report.
        if (!Flag(data, "wire")) {
            cout << debug_detail::Encode(r, {});
            continue;
        }
        auto &frame = r.stops.front().frames.front();
        r.request.emplace();
        r.request->test = data.Str("test");
        r.request->location = {frame.path, frame.line};
        r.request->watch = watch;
        r.request->next = (int)r.stops.size() - 1;
        r.build_id = build;
        r.resolved = r.request->location;
        r.adapter = "lldb-dap";
        r.outcome = "observed";
        for (auto &p : pauses) {
            if (p.build != build) {
                r.outcome = "stale_source";
                break;
            }
            if (!p.native_top || p.run.empty() || p.run != pauses.front().run || !p.sequence)
                return 2;
        }
        r.program = {"exited", 1};
        r.cleanup = "confirmed";
        return WriteDebugReport(r);
    }
}
