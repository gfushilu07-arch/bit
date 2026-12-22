// Internal artifact handoff test. Never launches the program.
#pragma once

namespace goose {

static int ArtifactProbeByte(const DebugArtifacts &artifacts);

inline void ProbeDebugArtifacts(const DebugArtifacts &artifacts) {
    auto send = [&](const char *stage, bool ready = false) {
        JsonOut out;
        out.BeginObject();
        out.Member("stage", stage);
        out.Member("id", artifacts.id);
        if (ready) {
            out.Member("directory", artifacts.directory);
            out.Member("source", artifacts.source);
        }
        out.EndObject();
        if (puts(out.s.c_str()) == EOF || fflush(stdout)) throw DebugArtifacts::Failure { "protocol_error" };
    };
    send("ready", true);
    for (auto stage : { "launch", "stop", "report" }) {
        for (auto expected : cat(stage, "\n")) {
            auto byte = ArtifactProbeByte(artifacts);
            if (byte == EOF) throw DebugArtifacts::Failure { "cancelled" };
            if (byte != expected) throw DebugArtifacts::Failure { "protocol_error" };
        }
        artifacts.Verify();
        send(stage);
    }
}

}  // namespace goose
