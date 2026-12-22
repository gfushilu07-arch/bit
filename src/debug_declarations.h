// Owned copies only. The compiler's AST has been released by the time
// a debugger can read a stopped frame.
#pragma once

namespace goose {

struct DebugLocalInfo {
    string name, c, type;
    int line = 0, col = 0, end = 0, init_line = 0, init_col = 0, ordinal = 0;
    bool param = false, straight = false, loop = false, folded = false;
};

struct DebugFunctionInfo {
    string c, name, file;
    int line = 0, end = 0;
    vector<DebugLocalInfo> locals;
};

}  // namespace goose
