// LLDB DAP adapter. The build owner retains the launch authority and
// revalidates it before execution, at each stop and before publication.
#pragma once
#include "debug_native.h"

namespace goose {

vector<string> AppleDapCommand();
void RunDebugDap(const vector<string> &command, const DebugTarget &target);

}  // namespace goose
