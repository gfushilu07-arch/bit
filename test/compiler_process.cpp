// RunProcess sends no input. A child must see EOF before the parent joins it,
// even when the child first writes more output than a pipe can hold.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "../src/includes.h"
#include "../src/utils.h"
#include "../src/process.h"
#include <filesystem>

// This translation unit exercises the unavailable build. The linked driver
// still uses the actual platform implementation below.
#define SUNBIT_TEST_NO_PROCESS_GROUP
#ifdef _WIN32
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#endif
#include "../src/process_group.h"

using namespace goose;

int main(int argc, char **argv) {
    if (argc == 2) {
#ifndef _WIN32
        if (!strcmp(argv[1], "--raise-term")) {
            raise(SIGTERM);
            return 23;  // Only reachable if the host mask or disposition leaked.
        }
#endif
        // End the child on a deadlock, so the parent can report a failure and
        // reap it. This is a test timeout, not a performance measurement.
        std::thread([] {
            std::this_thread::sleep_for(std::chrono::seconds(10));
            // The output pipe may be full. Exit without writing to it.
            _Exit(124);
        }).detach();
        if (!strcmp(argv[1], "--output-first")) {
            string block(256 * 1024, 'x');
            assert(fwrite(block.data(), 1, block.size(), stdout) == block.size());
            assert(fflush(stdout) == 0);
            assert(fwrite(block.data(), 1, block.size(), stderr) == block.size());
            assert(fflush(stderr) == 0);
        } else {
            assert(!strcmp(argv[1], "--stdin-first"));
        }
        assert(fgetc(stdin) == EOF && !ferror(stdin));
        fputs("eof", stdout);
        return 23;
    }

    assert(gs_group_remaining(42, 1000041, 1) == 1);
    assert(gs_group_remaining(42, 1000042, 1) == 0);
    assert(gs_group_remaining(42, UINT64_MAX, INT64_MAX) > 0);
    gs_group unavailable {};
    char absent[] = "nonexistent-unmanaged-command";
    char *command[] = {absent, nullptr};
#ifdef _WIN32
    assert(gs_group_start(&unavailable, command, "", nullptr, nullptr) == ERROR_NOT_SUPPORTED);
#else
    assert(gs_group_start(&unavailable, command, "", 1, 2) == ENOTSUP);
#endif
    auto exe = std::filesystem::absolute(argv[0]).string();
    auto now = std::chrono::steady_clock::now;
    atomic<bool> cancel {true};
    try {
        WatchProcess::Capture({exe, "--stdin-first"}, cancel);
        assert(false);
    } catch (const Cancelled &) {}
    cancel = false;
    auto expired = RunProcessUntil({exe, "--stdin-first"}, "", stderr, now());
    assert(!expired.started && expired.timed_out);
    auto missing = RunProcessUntil({exe + ".missing"}, "", stderr, now() + std::chrono::seconds(5));
    assert(!missing.started && !missing.timed_out && !missing.output.empty());
#ifndef _WIN32
    sigset_t term, saved, observed;
    sigemptyset(&term);
    sigaddset(&term, SIGTERM);
    auto previous = signal(SIGTERM, SIG_IGN);
    assert(previous != SIG_ERR && !pthread_sigmask(SIG_BLOCK, &term, &saved));
    auto raised = RunProcessUntil({exe, "--raise-term"}, "", stderr, now() + std::chrono::seconds(5));
    assert(raised.started && !raised.timed_out && raised.code == EXIT_FAILURE);
    assert(!pthread_sigmask(SIG_SETMASK, &saved, &observed) && sigismember(&observed, SIGTERM) == 1);
    assert(signal(SIGTERM, previous) == SIG_IGN);
#endif
    for (bool output_first : { false, true }) {
        auto result = RunProcess({ exe, output_first ? "--output-first" : "--stdin-first" },
                                 "", !output_first);
        if (!result.started || result.code != 23) {
            fprintf(stderr, "child did not complete after stdin EOF (started=%d, code=%d): %s\n",
                    result.started, result.code, result.output.c_str());
            return 1;
        }
        auto expected = (output_first ? string(512 * 1024, 'x') : string()) + "eof";
        assert(result.output == expected);
        auto probe = WatchProcess::Capture({exe, output_first ? "--output-first" : "--stdin-first"}, cancel);
        assert(probe.started && probe.code == 23 && probe.output == expected);

        // Direct forwarding must deliver both streams in full without
        // collecting another copy, and keep stdin closed.
        auto sink = tmpfile();
        assert(sink);
        auto managed = RunProcessUntil({exe, output_first ? "--output-first" : "--stdin-first"},
                                       "", sink, now() + std::chrono::seconds(5));
        assert(managed.started && !managed.timed_out && managed.code == 23 && managed.output.empty());
        rewind(sink);
        string bytes(expected.size() + 1, 0);
        bytes.resize(fread(bytes.data(), 1, bytes.size(), sink));
        assert(bytes == expected);
        fclose(sink);
    }
#ifndef _WIN32
    // Starting a watcher with no stdin must leave fd 0 available to its
    // caller. Reopening it must neither stop the guard nor lose the new fd.
    int saved_in = dup(STDIN_FILENO);
    assert(saved_in >= 0 && close(STDIN_FILENO) == 0);
    {
        WatchProcess worker;
        worker.Start({exe, "--stdin-first"}, "");
        assert(fcntl(STDIN_FILENO, F_GETFD) == -1 && errno == EBADF);
        auto sink = tmpfile();
        assert(sink && fileno(sink) == STDIN_FILENO);
        worker.Stop();
        assert(fcntl(STDIN_FILENO, F_GETFD) >= 0);
        auto managed = RunProcessUntil({exe, "--stdin-first"}, "", sink, now() + std::chrono::seconds(5));
        assert(managed.started && !managed.timed_out && managed.code == 23);
        rewind(sink);
        char bytes[4] = {};
        assert(fread(bytes, 1, sizeof bytes, sink) == 3 && !strcmp(bytes, "eof"));
        fclose(sink);
    }
    assert(dup2(saved_in, STDIN_FILENO) == STDIN_FILENO);
    close(saved_in);
    // A control socket must never substitute for a closed output stream.
    int saved_out = dup(STDOUT_FILENO);
    assert(saved_out >= 0 && close(STDOUT_FILENO) == 0);
    bool refused = false;
    try {
        WatchProcess worker;
        worker.Start({exe, "--stdin-first"}, "");
    } catch (const CompileError &) {
        refused = true;
    }
    assert(dup2(saved_out, STDOUT_FILENO) == STDOUT_FILENO);
    close(saved_out);
    assert(refused);
    // Even a failed spawn must leave no running or unreaped guard.
    assert(waitpid(-1, nullptr, WNOHANG) == -1 && errno == ECHILD);
#endif
    puts("process stdin EOF and output capture: passed");
}
