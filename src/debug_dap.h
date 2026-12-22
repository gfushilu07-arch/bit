// LLDB DAP adapter. The build owner retains the launch authority and
// revalidates it before execution, at each stop and before publication.
#pragma once
#include "debug_values.h"

namespace goose {

struct DapTarget {
    DebugReport &report;
    const vector<DebugFunctionInfo> &functions;
    string program, source, cwd, directory;
    map<string, string> sources;  // Absolute path -> project or @dependency spelling.
    ProcessDeadline deadline;
    const atomic<bool> &cancel;
    function<void()> verify;
};

vector<string> AppleDapCommand();
void RunDebugDap(const vector<string> &command, const DapTarget &target);

}  // namespace goose
