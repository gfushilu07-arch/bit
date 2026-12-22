// Shared lexical checks. Filesystem discovery stays in ProjectTestsIn.
#pragma once

namespace goose {

// The manifest and a generated library entry must use the same spelling
// that the parser accepts after "import", including keyword exclusions.
inline bool ProjectImportName(const string &name) {
    return !name.empty() && IsIdentStart(name.front()) &&
           std::all_of(name.begin(), name.end(), IsIdentCont) &&
           Lexer("<package>", name.c_str()).tok == T_IDENT;
}

inline bool ProjectTestName(string_view name) {
    return name.ends_with("_test.goose") && name.find_first_of("/\\") == string_view::npos;
}

}  // namespace goose
