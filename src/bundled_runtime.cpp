// The SDK carries one ordinary -O2 object. Match the system compiler and
// the complete preprocessed runtime (including predefined macros, SDK
// headers, GS_RUNTIME_VERSION and target). A miss is normal on another host.
#include "includes.h"
#include "utils.h"
#include "process.h"
#include "vendor.h"

namespace goose {

#include "bundled_runtime.inc"

string_view BundledRuntime(const vector<string> &command, const string &source, FILE *verbose) {
    if (!*driver_digest || command.front() != "/usr/bin/cc") return {};
    for (auto name : { "CCC_OVERRIDE_OPTIONS", "COMPILER_PATH", "GCC_EXEC_PREFIX",
                       "GCC_COMPARE_DEBUG", "GCC_COMPARE_DEBUG_SECOND", "GCC_SPECS" })
        if (auto value = getenv(name); value && *value) return {};
    string driver;
    if (!LoadFile(command.front(), driver) || ContentDigest(driver) != driver_digest) return {};
    auto probe = command;
    probe.insert(probe.end(), { "-O2", "-E", "-P", "-dD", source });
    if (verbose) fprintf(verbose, "%s\n", CommandLineText(probe).c_str());
    auto r = RunQuietProcess(probe);
    // RunQuietProcess combines stderr with this stream. A new warning or
    // other diagnostic is a miss so the normal build can surface it.
    if (!r.started || r.code || ContentDigest(r.output) != source_digest) return {};
    string_view object((const char *)object_bytes, sizeof(object_bytes));
    return ContentDigest(object) == object_digest ? object : string_view();
}

}  // namespace goose
