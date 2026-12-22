// GDB/MI2 adapter. No interactive commands or user-selected debugger.
#pragma once
#include "debug_native.h"

namespace goose {

vector<string> GdbMiCommand();
void RunDebugMi(const vector<string> &command, const DebugTarget &target);

}  // namespace goose
