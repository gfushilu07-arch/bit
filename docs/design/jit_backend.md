# The in-process C backend (JIT mode)

<details>
<summary>Table of contents</summary>

- [What it is](#what-it-is)
- [How it is built](#how-it-is-built)
- [Testing](#testing)
- [Threads](#threads)
- [Native package lifetime](#native-package-lifetime)
- [Follow-up work](#follow-up-work)

</details>

This note describes how the TinyCC backend works and its remaining
limitations.

## What it is

The compiler's normal output is C, written to a file for another compiler to
build. The compiler also embeds TinyCC. Without `-o`, it compiles that same C
into its own process and calls the program's `main` there. No file is written
and no C toolchain has to be installed.

    goose 01_tour.goose            # compiled and run in one process
    goose -o tour.c 01_tour.goose  # the C file, as before
    goose --jit prog.goose         # the same, asked for explicitly

A program whose only C is a shared library bound by name (an
`extern "SDL2" { ... }` block, spec §7.10) needs no toolchain either: the
runtime opens the library when the program starts, under this backend as in
a built program. Only a package or program with C of its own to compile
needs one.

Both backends use the same generated functions. JIT and default `-o` output
declare most of the runtime extern, keeping the inline helpers in the
generated unit. AOT links the runtime object produced by `--emit-runtime`
(`docs/implementation.md` §7); JIT binds those functions to the runtime built
into Goose. `--standalone` still writes the whole runtime into an AOT unit.
`-D` writes a define into the generated C source. `--` passes the remaining
arguments to the program.

The program shares the process: its exit status becomes the compiler's, its
output goes to the same streams, and the compiler's own progress lines move
to stderr so that stdout carries only the program's output. It does not
share the compiler's stack: the compile runs on a thread of its own with a
64 MB stack, and so does TinyCC's compile of the C, whose parser recurses as
deep as the C nests; the program runs on the main thread. On Windows and
macOS the compiler is linked to
reserve 64 MB for the main thread's stack, as much as the compile gets,
whereas an executable built from the same C starts with 1 MB on Windows and
8 MB on macOS. On Linux both raise the soft RLIMIT_STACK to that same
64 MB at process start, when the hard limit allows it and the limit is not
already higher.

## How it is built

TinyCC's sources are vendored under `third_party/tinycc`, whose `README.md`
records the upstream commit; every build of the compiler includes them.
TinyCC has a configure script and a makefile, and CMake can use neither of
them on all three platforms, so `cmake/libtcc.cmake` produces what they would
have produced:

* a `config.h` with the version and paths within the bundled directory;
* the library itself, as the single translation unit TinyCC's `ONE_SOURCE`
  build uses;
* the `tcc` driver, which is used here only to build the next item, because
  parts of the support library are written in TinyCC assembly, which only
  TinyCC can assemble;
* `libtcc1.a`, the compiler support routines every TinyCC-compiled program
  links against, built by that driver from TinyCC's own per-target object
  list, leaving out the pieces that only a standalone executable or DLL
  needs.

These, TinyCC's runtime headers and, on Windows, its import definitions are
staged into one directory. Packagers can set `GOOSE_TCC_LIB_PATH` in CMake
to their installation directory. `GOOSE_TCCLIB` overrides it at run time,
and a `tcclib` directory beside the compiler binary takes precedence over
the configured path. Ordinary JIT programs use only the bundled `tccdefs.h` and
`libtcc1.a`; their small C declaration surface is embedded. Explicitly
included C can use the additional staged headers.

`RunJit` disables default include and library paths, registers the host
runtime's symbols, explicitly loads the bundled support archive, relocates
the generated unit, and calls its entry point through the hosted runtime.
System headers, SDKs, and the platform's dynamic-loading interfaces are
resolved when Goose itself is built. Runtime startup supplies the program's
arguments and resource root; teardown releases its regions and restores the
host's fault handlers.

## Testing

`test/run_tests.py` and `samples/run_samples.py` run every program a second
time, through this backend, and compare its output against the same expected
output. The benchmark harness also measures every Goose row through this
backend and reports those results in a table of their own. See
`docs/testing.md`.

TinyCC provides a third C implementation for testing the generated code. It can
expose accidental dependencies on another compiler or C library. The first run
found two runtime bugs. The wall clock used C11's `timespec_get`, which
TinyCC's Windows C library does not have and which glibc hides from a
compiler that announces C99. And floats printed as `1e+016` under the older
Microsoft C runtime that TinyCC links against, whereas C99 asks for two
exponent digits. Both bugs made a Goose value's text representation depend on
the backend, contrary to the language's requirements.

## Threads

Sunbit uses the native runtime already linked into `bit` for in-process
workers. The CLI runs the same §11.2 program with
`bit run` and `bit build`, including contained aborts, worker-local globals
and process exit with workers still alive.

1. Expose the generated code's stack block, stack count, globals pointer and
   export-entry state through one host function returning native thread-local
   storage. Keep fault handling, alternate stacks and the executor's TLS in
   their existing native implementations. Leave the single-thread code path
   and the AOT TLS representation intact.
2. Store a threaded JIT program's typed long-distance return channels in the
   current globals instance. Initialize workers with zeroed channels and copy
   only the language globals selected by the existing spawn analysis.
3. On normal completion with joined workers, release queues, stack storage
   and runtime thread records before unloading the generated code. An explicit
   process exit, an uncontained abort in a threaded program, or a main return
   with live workers ends the CLI process with the guest's status. Both JIT
   and native executables flush stdout and stderr on exit with live workers.
   A worker blocked in `read_line` can hold the stdin lock indefinitely. A
   global stdio flush can acquire that lock, as in [glibc 2.39](https://github.com/bminor/glibc/blob/glibc-2.39/libio/genops.c#L680-L710).
   Native libraries using other buffered streams should flush them before
   ending a process that still has workers.
   With `--diagnostics json`, the driver prepares its diagnostic array before
   starting workers. The thread ending the process writes that array once
   after the guest output. When the run returns, the driver writes it as usual.
4. Compare both optimization levels against native execution. Exercise real
   queues, snapshots, nested workers, contained failures, fatal worker exits,
   a worker left blocked at main return, and a project with no external C
   compiler available.

The vendored [TinyCC 0fb54300 loader](https://github.com/TinyCC/tinycc/blob/0fb54300b56512754221d80adda85ddb9815bceb/tccrun.c#L388-L389)
rejects nonempty TLS sections in memory. [LLVM compiler-rt 20.1.8](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/compiler-rt/lib/builtins/emutls.c)
implements per-thread access behind an ordinary function call for arbitrary
variables. Sunbit controls the generated fields and their lifetimes, so one
fixed host context and the existing globals block suffice. No general TLS
loader or new dependency is required.

To exercise this path, run `bit run samples/23_mandelbrot_threads.goose`.
The sample compares its parallel result with a serial render. The
[return-channel regression](../../test/threads/thread_return_channels.goose)
forces two workers to overlap while returning from the same function, and
the [main-exit regression](../../test/threads/thread_main_leaves_worker.goose)
leaves one worker waiting on an empty queue. The [project CLI test](../../test/project_test_cli.py)
runs the same thread program through `bit test --jit` with an empty tool
search path and a missing C compiler. The [baseline suite](../testing.md)
also races the main thread and eight workers calling `exit(7)`.

On 2026-12-08, nine thread fixtures were compared with their native builds
at `-O0` and `-O2` on Windows x64 (MSVC), Linux x64 (Ubuntu under WSL),
macOS arm64, and macOS x64 (Rosetta, with both binaries verified as x86_64).
All 18 comparisons per target agreed on output and exit status. Debug runs
also checked a worker's fatal diagnostic and a successful nonlocal return.
The pure Sunbit JIT runs used an unavailable `GOOSE_CC` and an empty tool
search path. On each target the project CLI checks passed, and all 20 JIT
and 20 native concurrent exits returned 7. The full macOS arm64 baseline
passed 6,856 checks in 19 groups, including 1,173 TinyCC runs. The
threaded Mandelbrot and worker-snapshot samples both ran in JIT mode.

## Native package lifetime

[SUNB-17](https://multica.ai/sunbit/issues/01a25588-f651-7e43-9ffa-4dd0083d5fff) · 2026-12-13 · audited from `e3ec7be8`.

**Keep initialization and release explicit for resources the application depends on.**
Use `bit build` if C compiled into the generated translation unit needs a
constructor. Finish essential work before calling `exit`. A normal return
after joining workers gives the program a chance to perform cleanup.

### Which code owns each hook

| Package input | Native executable | `bit run` and the `bit test --jit` worker |
| --- | --- | --- |
| `extern "name"` and `dylibs_*` | [Runtime library loading](../../src/runtime/runtime_os.h#L764) resolves symbols during startup | The same runtime operation uses the system loader. |
| `c_sources` of an ordinary path package | [Native build](../../src/native.h#L451) links the package objects into the executable. | The system C compiler builds a shared library. [LoadSharedSymbols](../../src/process.cpp#L306) loads it before [CompileJit](../../src/main.cpp#L2519) and retains it for the process lifetime. |
| `c_headers` and `--include` | The system compiler handles the header as part of the program's C. | [CompileJit and RunJit](../../src/jit.h#L108) relocate the TinyCC image and call the generated entry directly. This path does not run the header's initialization and finalization arrays. |

The [SQLite query](../../examples/dbtables/main.goose) and [batch binding](../../examples/blobput/sqlite/sqlite.goose)
finalize statements and close their connections. The [TLS client](../../examples/tlsecho/tls_client.goose)
defers `tls::close` until its executor has drained. The [Mbed TLS 4.1.2 adapter](../../examples/tlsecho/tls/backend/client.c)
releases process-wide PSA state when its last session closes.
These applications use explicit library bindings. Among the tracked sidecars,
`pkg_own_c`, `pkg_float_abi` and `cmath2` compile separate sources, `cmk` uses a
CMake target, and `export_callback` and `export_from_worker` use headers.
None of these bindings requires a user-provided startup or exit hook.
This inventory concerns the checked-in bindings, not the internals of system libraries.

### What the package observed

The [probe](../../test/package_lifecycle.py) builds a locked path package with
a [source file](../../test/runtime/fixtures/package_lifecycle.c) and a
[header](../../test/runtime/fixtures/package_lifecycle.h). The test entry emits
`test-main` and the application emits `main`. At that point the separately
compiled module registers `first` then `second` using its own C runtime. A queue
handshake confirms the worker has called the package before main can finish.
The live worker waits for a second message that never arrives.

| End of program | Guest status | Native callbacks | JIT on macOS and Linux | JIT on Windows with MSVC |
| --- | --- | --- | --- | --- |
| Return, no worker | 0 | Both | Source | Source |
| `exit(7)`, no worker | 7 | None | Source | Source |
| Join worker and return | 0 | Both | Source | Source |
| Join worker and call `exit(7)` | 7 | None | None | Source |
| Return with a live worker | 0 | None | None | Source |

Every native run recorded the two initializers before the entry. Every JIT run
recorded only `source-init` before the entry. “Source” means `second first source-end`.
“Both” also includes `header-end`. The tests require the two callbacks in reverse
registration order, and compare each initializer and finalizer once within its
phase. They allow the linker to order independent translation units.
`bit test --jit --json` reports guest status 7 in `exit_code` and exits with 1
for the failed suite. The table records observations for this probe. Code
that must be portable cannot depend on these callbacks for cleanup.

* Apple Clang and GCC use constructor and destructor attributes. MSVC C uses
  a [CRT initialization section](https://learn.microsoft.com/en-us/cpp/c-runtime-library/crt-initialization?view=msvc-170)
  and registers the corresponding end marker with `atexit`. Windows package
  DLLs can still run their [own callbacks on detach](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/atexit?view=msvc-170)
  when the main executable skips its exit handlers.
* On [non-threaded JIT exit](../../src/jit_runtime.c#L66), control returns to
  the host. A program compiled with thread operations takes the process-exit
  path on explicit exit even when the worker was joined. On a normal return,
  [generated main](../../src/codegen_emit.h#L1247) checks for live workers.
  With live workers the process terminates before the driver can release
  code still in use. The [native exit path](../../src/runtime/runtime_impl.h#L644)
  also uses immediate process termination for explicit exit.
* [TinyCC 0fb54300](../../third_party/tinycc/tccrun.c#L215) provides a
  [separate launcher](../../third_party/tinycc/lib/runmain.c) that processes
  initializers, finalizers and exit registrations. Sunbit uses its own entry.
  Do not register a pointer into relocated code with the host's `atexit`.
  Normal return can release that code before host teardown. The probe places
  its registrations in the separate module. It makes no claim about repeated
  guest execution inside a single process.

[LLVM ORC 20.1.8](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/llvm/include/llvm/ExecutionEngine/Orc/LLJIT.h#L171-L192)
and [Hames' 2025 overview](https://llvm.org/devmtg/2025-10/slides/technical_talks/hames.pdf#page=21)
separate linking from initialization and teardown. [MaskRay's ELF examples](https://maskray.me/blog/init-ctors-init-array)
illustrate why callback order needs testing, and [Luci, USENIX ATC 2023](https://www.usenix.org/system/files/atc23-heinloth.pdf#page=12)
discusses function pointers retained across changes to a library.
The current applications need no additional loader or callback registry.
Any future support for guest callbacks must bind them to one invocation,
cover partial initialization failures, and keep code live through the last
worker and callback.

### Reproduce the comparison

From the root of a checkout with a working C compiler, run the matrix or
create an example in a fresh directory. The commands below use a POSIX shell.

```sh
bit="$PWD/build/bit"
python3 test/package_lifecycle.py --exe "$bit"
example="$(mktemp -d)/example"
python3 test/package_lifecycle.py --exe "$bit" --example "$example"
(
  cd "$example" &&
  "$bit" build --locked --offline -o demo &&
  ./demo &&
  "$bit" run --locked --offline &&
  "$bit" test --jit --locked --offline
)
```

Each case runs twice per backend and optimization level, with the same cache
and lock, a fresh process and a 120-second command timeout. The native program
runs first. On macOS arm64 the local driver passed. The existing
`snapshot-039c79b` binaries passed on macOS x64 (Rosetta), Windows x64
(MSVC 19.44) and Ubuntu 22.04 x64 (WSL, GCC 11.4). This gives 240 executions
across the four targets at `-O0` and `-O2`. An additional Clang 18.1.8 Linux
host build passed the matrix and the [host sanitizer checks](../testing.md#checking-threaded-jit-host-cleanup).
The [pure-thread regression](../../test/project_test_cli.py) still runs with an
empty tool search path and a missing C compiler.

The timeout covers the test worker as well as its parent. A delayed file
write by a child reproduced the problem with a parent-only timeout. Compare
[CPython 3.13.7](https://github.com/python/cpython/blob/v3.13.7/Lib/subprocess.py)
with [LLVM lit 20.1.8](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/llvm/utils/lit/lit/util.py#L370-L379).
The probe reuses the [release test runner](../../test/release_project.py#L44)
to stop the process group on POSIX or the [process tree on Windows](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/taskkill).
It checks the lock immediately after building, verifies the complete format 1
test report, and checks the results of queue sends and worker joins.

## Follow-up work

Remaining limitations and possible improvements, roughly ordered by their
impact on the project.

### Included C

The [package lifetime comparison](#native-package-lifetime) documents the
current limits on hooks in included C. The staged standard-header aliases expose only the C
declarations used by Goose, so arbitrary C depending on additional libc
functions or SDK headers needs an explicit interface.

### Native math

The embedded JIT binds math functions from the host C runtime, including
`log2` on Windows. `test/stdlib/stdlib_math.goose` allows small rounding
differences in transcendental results across platforms and runs on both
native and JIT backends without a `no-jit` marker.

### The sanitizer profile

On Linux, `SUNBIT_SANITIZE_HOST` builds both the C++ driver and
`src/jit_runtime.c` with ASan and UBSan. TinyCC still emits uninstrumented
machine code. Its calls into the hosted runtime exercise instrumented C and
the sanitizer's allocator. Checks on individual loads and stores in guest
code require the existing native sanitizer profile.

The [host test](../../test/jit_host_sanitize.py) uses a test-only `atexit`
callback to distinguish a normal return after all joins from immediate exit
with a live worker, even when both return status zero. LeakSanitizer can check
unreachable allocations at normal exit. On Linux the threaded `_Exit` path skips
exit handlers, so its tests cover output, status and bounded termination. They
make no claim about leak detection at that boundary. See the [Linux build
commands](../testing.md#checking-threaded-jit-host-cleanup) and
[SUNB-6](https://multica.ai/sunbit/issues/01a25588-be76-7555-903f-08e19d4aeb60).

The checks follow [LLVM 18.1.8's Linux leak checker](https://github.com/llvm/llvm-project/blob/llvmorg-18.1.8/compiler-rt/lib/lsan/lsan_common_linux.cpp)
and the [vendored TinyCC loader](https://github.com/TinyCC/tinycc/blob/0fb54300b56512754221d80adda85ddb9815bceb/tccrun.c).
Only the host target needs extra compiler flags. The test adds no dependency to a shipped toolchain.

On Ubuntu 22.04 x86-64 (WSL), Clang 18.1.8 passed three consecutive host
runs. Two joined workers returned 22 and 14. Of 300 contained workers, 200
returned and 100 reported an abort. Four producers delivered 800 messages
with a sum of 79,600 and left four more queued at shutdown. The corresponding
native executables produced the same output and exit codes. In a separate
run the complete native sanitizer profile passed with its normal no-GPU skips.

### Backtraces and bounds checking

`config.h` turns off TinyCC's bounds checking, because the support objects
behind it need the full Windows SDK headers, which TinyCC does not ship. A
crash inside generated code therefore takes the compiler process down with
no symbolic stack, except under `goose run -g`. There `config.h` turns
TinyCC's backtraces on, and `src/jit.h` asks for a line table (`-bt64
-g1dwarf`), which the C's `#line` directives make a table of Goose lines. A
crash reaches TinyCC's signal handler, or on Windows its vectored exception
handler (behind the runtime's own, which passes on the faults that are not
its data stacks'), which walks the frame pointers and hands each frame to
`JitFrame`; an abort walks the same way from the runtime (`gs_jit_trace`).
On Windows, where MSVC keeps no frame pointers, the abort's walk starts in
the program's innermost frame instead, to which the runtime's frames are
unwound by their unwind data (`RtlVirtualUnwind`). Both print the frames
with a `.goose` line, innermost first:

```
goose runtime error: index 3 out of bounds (length 3) (deep.goose:5)
  at leaf (deep.goose:5)
  at middle (deep.goose:9)
  at outer (deep.goose:16)
  at main (deep.goose:23)
```

A crash exits 255 (TinyCC's `rt_exit`) where it would have died by the
signal, or on Windows with the exception's status, and TinyCC's handlers
stay installed in the compiler after the run. On Windows only the system's
error statuses are taken for a crash: an exception raised to be handled,
such as a C++ throw in a package's library, goes on to its handler. A
native stack overflow is still the runtime's: its message, status 1 and no
frames. The walk stops after 64 frames (`-bt64`), so a deep recursion shows
its innermost 64. A fault inside a leaf C function of the host's, such as
`memcpy`, loses the innermost Goose frame: its return address is in a
register, not in a frame record. On Windows, where the host's C keeps no
frame pointers, a fault in any of it can lose the frames after it.

### Compilation is not cached

Every JIT run recompiles the generated program and inline runtime helpers.
The rest of the runtime is already compiled into Goose. TinyCC has no
serialized form for an in-memory result, so caching would require
substantial work.
