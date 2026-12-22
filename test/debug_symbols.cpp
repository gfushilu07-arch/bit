// Exercise the same byte-level check as DebugArtifacts::Publish, before
// hashing the outputs. No program or debugger is launched by this fixture.
#include "../src/includes.h"
#include "../src/debug_symbols.h"
#include <fstream>

static std::string Read(const char *name) {
    std::ifstream input(name, std::ios::binary);
    return std::string(std::istreambuf_iterator<char>(input), {});
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    auto exe = Read("image"), symbols = Read("symbols");
    auto path = std::filesystem::absolute("test-program.pdb").generic_string();
    return goose::DebugSymbolsMatch(exe, symbols, argv[1], path) ? 0 : 1;
}
