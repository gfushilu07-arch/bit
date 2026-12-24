// Share the exact --emit-runtime implementation with the compiler. This
// helper is only run when we are building for the current host.
#include "includes.h"
#include "utils.h"
#include "runtime_inline.h"
#include "runtime_source.h"

int main(int argc, char **argv) {
    if (argc != 2) return 1;
    auto source = goose::RuntimeObjectSource();
    auto f = fopen(argv[1], "wb");
    if (!f) return 1;
    auto n = fwrite(source.data(), 1, source.size(), f);
    return fclose(f) || n != source.size();
}
