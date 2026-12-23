# The bit lang command line

<details>
<summary>Table of contents</summary>

- [1. Commands](#1-commands)
  - [bit debug](#bit-debug)
- [2. Running a program](#2-running-a-program)
- [3. Building an executable](#3-building-an-executable)
- [4. Checking a program](#4-checking-a-program)
  - [bit dev](#bit-dev)
- [5. Options for run, build and check](#5-options-for-run-build-and-check)
- [6. What goose prints](#6-what-goose-prints)
- [7. Packages](#7-packages)
- [8. Writing the C yourself](#8-writing-the-c-yourself)
- [9. Formatting](#9-formatting)
- [10. The language server](#10-the-language-server)
- [11. toolchain, version, help and completion](#11-toolchain-version-help-and-completion)
- [12. Environment and files](#12-environment-and-files)
- [13. Exit status](#13-exit-status)
- [14. Options for working on the compiler](#14-options-for-working-on-the-compiler)

</details>

Use `bit` to check, run and compile programs, manage packages, format
source files and start the language server. Run `bit help` or
`bit help <command>`. The full distribution also ships `goose` for
compatibility. For shared commands shown with `goose` below, substitute
`bit`. Project commands use `bit`. See [packages.md](packages.md).

## 1. Commands

`bit test` runs application tests. Use
`bit test --timeout-ms 5000 --json=2` for a five-second limit per file
and a report that distinguishes timeouts from ordinary failures.
See [testing an application](packages.md#testing-an-application).

```
goose <command> file.goose [options] [-- program args...]
goose file.goose [options] [-- program args...]
```

| Command | What it does |
|---|---|
| `goose run file.goose` | Compile the program and run it in this process ([§2](#2-running-a-program)). `goose file.goose` is the same. |
| `goose build file.goose` | Build an executable, or with `--shared` a shared library, using a C compiler on this machine ([§3](#3-building-an-executable)). |
| `goose check file.goose` | Parse and typecheck the program, and write and run nothing ([§4](#4-checking-a-program)). |
| `goose fetch file.goose` | Fetch the packages the program declares ([§7](#7-packages)). |
| `goose format file.goose\|dir...` | Rewrite files in the standard layout ([§9](#9-formatting)). |
| `goose toolchain` | Report the C compiler, cmake and git found, and `GOOSE_HOME` ([§11](#11-toolchain-version-help-and-completion)). |
| `goose version` | Print the compiler's version and its runtime's. |
| `goose lsp` | Serve an editor over the Language Server Protocol ([§10](#10-the-language-server)). |
| `goose completion <shell>` | Print a completion script for bash, zsh, fish or PowerShell. |
| `goose help [command]` | Print the help, on everything or on one command. |

The command comes first. A first argument that is not a command is read as
an option or a file, so `goose file.goose` runs the program. A first word
with no dot or slash in it, which is neither a command nor an existing
file, is taken as a mistyped command: `goose biuld x.goose` suggests
`build` and does nothing.

Options may come before or after the file, in any order. Each command takes
one program, its *root file*: the file that holds `main` and declares the
program's packages. Everything after `--` belongs to the program being run.
`--help` or `-h` anywhere before a `--` prints the help on the command given,
and `goose --version` is `goose version`.

### bit debug

Use `bit debug --help` or `bit help debug` for the command summary.
Only `bit` accepts this command.

```text
bit debug --json=1 --test tests/NAME_test.goose --break PATH:LINE --watch NAME[,NAME...]
          [--project FILE] [--next 0|1] [--timeout-ms N] [--locked] [--offline]
```

Run in a trusted application project or select its manifest with
`--project path/to/bit.project`. The command uses a fresh native
`-g -O0` build, with locked and offline dependency resolution even when
the two flags are omitted. Test code can still access host resources.
Use Apple LLDB DAP on macOS or GDB MI2 on Linux. The driver selects
one backend and never retries with another. A manifest path containing
`..` must still point to the same project directory and manifest after
normalization. Redirecting it during a session invalidates the snapshot.

| Option | Meaning |
| --- | --- |
| `--test` | One exact discovered test path relative to the manifest directory. |
| `--break` | One source file from this build and a positive line number, split at the final colon. Use a project-relative path or `@alias/file.goose:3` for a direct path dependency. Use forward slashes and omit `.` and `..` components. |
| `--watch` | 1 to 16 distinct source identifiers, comma-separated without spaces. Only verified integer and boolean values in the top frame are returned. |
| `--next` | 0 for the first exact hit only (default), 1 to also step over a source line. |
| `--timeout-ms` | 1 to 2147483647 milliseconds, default 10000, shared by preparation, build, debugger and execution. Cleanup has up to 2000 additional milliseconds. |

Supply each option at most once. The command takes no program arguments
or debugger commands. See [Inspect a failing test](debugger.md#inspect-a-failing-test)
for an example and platform requirements.

`--json=1` is required. A missing or unsupported format gives a brief
diagnostic on stderr and leaves stdout empty. With format 1, read one
[JSON report](design/sunbit-debug-v1.schema.json) from stdout, including
on request errors. Stderr stays empty. Check both the report and the
command status. Drain both streams while the command runs. After cleanup,
the driver allows one additional second for final output. A stalled
write exits 1 and may leave no report or a partial one. Reject missing
or malformed output. Reports are limited
to 16384 bytes including the newline. Check `truncated` and `omitted`
before relying on the absence of a frame, variable or change.

| Status | Meaning |
| ---: | --- |
| 0 | `observed` with all requested stops, natural program exit and confirmed cleanup. The test itself may have failed. |
| 1 | Missed or unresolved breakpoint, build or execution failure, interruption, timeout, stale inputs or other failure. Unconfirmed cleanup or a failed report write also gives 1. |
| 2 | Invalid request, unsupported source path or unavailable backend, including Windows. |

Read `program.exit_code` only for `program.state` equal to `exited`.
A program can exit with 124 normally. A deadline expiry has
`outcome` equal to `timeout`, even when `observation` is already
`complete`. If `cleanup` is `unconfirmed`, check for surviving processes
before another run.

## 2. Running a program

```bash
goose hello.goose
goose run hello.goose -- input.txt --verbose
```

`goose run` compiles the program to C, compiles that C in memory with the
TinyCC compiler built into `goose`, and runs it in the compiler's own
process. Pure bit lang programs, including workers and queues, use the bundled
runtime without invoking a system C compiler. A package that needs to
compile separate C sources uses the system toolchain and the build cache.

The arguments after `--` are the program's. The `os` module gives them to
the program, with argument 0 being the root file's path as it was given:

<!-- check-only -->
```goose
import os;

fn main() {
    let a = args();                      // a[0] is the program
    guard a.len > 1 else { print("usage: hello file..."); exit(2); }
    for i in 1..a.len { print(i, ": ", a[i]); }
}
```

`goose run` exits with the program's exit code: 0 when `main` returns,
the code given to `exit(code)`, and 1 when the program fails a check or
calls `abort` (`goose runtime error: ...` on stderr). A program that does
not compile also exits with 1, after its errors.

A source run supports workers, queues and contained aborts. For example,
`bit run samples/23_mandelbrot_threads.goose` runs the worker pool in the
compiler process. Each worker gets its own data stacks and globals snapshot.

Other backend differences:
* TinyCC does not optimize, so a run is for trying things out, and
  timing is done on a build.
* An `extern fn` that binds a C library function resolves in a run only
  for the C99 `<math.h>` functions, in both widths (all but
  `nexttoward`). Any other is not found when the run links; it needs a
  build, the program's own C, or an `extern "lib" { ... }` block naming
  the library ([reference.md](reference.md#24-calling-c-and-being-called-from-c)).
* A run keeps its data relative to the root file: `resource_dir()`
  returns the root file's directory, where a built program's is the
  executable's ([stdlib.md](stdlib.md#os)). Relative paths are relative to
  the working directory either way.

A program whose packages have C of their own still runs this way. Packages
compiled into `goose` (`goose toolchain` lists them) need nothing more. The
C of any other package, and the program's own C named in its sidecar
([packages.md](packages.md#3-a-program-with-c-of-its-own)), is built into
a shared library with a C compiler on the machine, once, and loaded into
the run. `--cc` picks that compiler as it does for a build, and `-v` prints
the commands that build it.

Use `bit build` for initialization hooks in `c_headers` or `--include`.
The JIT calls the generated entry directly. Release resources explicitly
before calling `exit` or leaving workers active. See the
[native and JIT callback comparison](design/jit_backend.md#native-package-lifetime).

`goose run` takes the options in [§5](#5-options-for-run-build-and-check).
It takes no `-o`: the flag form `goose -o out.c` writes C instead
([§8](#8-writing-the-c-yourself)).

## 3. Building an executable

```bash
goose build hello.goose && ./hello
goose build -o out/hello hello.goose     # the executable elsewhere
bit build --profile dev-fast hello.goose # quick native edit and rebuild
bit build --profile small hello.goose    # reduce native delivery size
goose build --debug hello.goose          # checked, with debug information
goose build -g hello.goose               # checked, for stepping it in a debugger
goose build --dry-run hello.goose        # print the commands and run none
goose build --shared hello.goose         # libhello.so/.dylib, or hello.dll
```

`goose build` writes the program's C, compiles it with a C compiler on the
machine, and links it with the runtime and the native parts of the packages
the program uses. The executable goes beside the root file, named after it
(`hello`, or `hello.exe` on Windows), unless `-o` or the sidecar's
`output = "name";` names it. The build prints `built <executable>` when it
is done.

The C compiler is the first of these that names one:

1. `--cc name|path`
2. the `GOOSE_CC` environment variable
3. `cc = "clang";` in `GOOSE_HOME/config` (`~/.goose/config`)
4. the first compiler found on the machine.

A name is one of `msvc` (or `cl`), `clang-cl`, `clang`, `gcc` and `cc`, and
a path names the compiler's executable. Without a request, Windows looks for
`cl` on `PATH` (as in a Developer Command Prompt), then `clang-cl` and
`clang` in Visual Studio's LLVM or on `PATH`, then MSVC through Visual
Studio's `vcvars64.bat`, then `gcc` and `cc` on `PATH`. Other systems look
for `cc`, `gcc` and `clang` on `PATH`. `goose toolchain` shows which one a
build would use, and why. Setting up Visual Studio's environment takes a
second or two, so `goose` keeps the result in `GOOSE_HOME/toolchain` and
`goose toolchain --refresh` sets it up again.

By default, the C compiler uses `/O2` or `-O2` at every language inlining
level. For native edit cycles, try `bit build --profile dev-fast` in a
project or pass the source file explicitly. The `goose build` compatibility
entry accepts the same option. Use `--dry-run` to inspect the actual commands.

Only the final invocation compiling the generated C switches to `/Od` or
`-O0`. This includes headers compiled into that file. Separately compiled
runtime and package objects and the program's own C sources retain their
ordinary flags and can be reused. The profile keeps the usual runtime checks
and inlining policy. An explicit `-O0`, `-O1` or `-O2` still selects the
language inlining level, in either order with the profile.

With `dev-fast` the executable may be larger and slower, and very small
programs may take longer to build. Omit it for distribution.

To reduce the bytes you ship, try `bit build --profile small`. The linker
discards unused code and data. Explicit `export fn` wrappers remain link
roots even when the program never calls them. A program that loads a
library at runtime still needs that library. The driver leaves symbol
stripping to the packager. Check size and speed on your application.
[Delivery measurements](../bench/app_size/README.md) show a small saving
and longer cold builds for the Windows examples.

An export's C name must be free of macro definitions when its wrapper
or host declaration is compiled. A conflicting `-D` or included header
used to silently rename some exports. Remove the conflicting macro or
declare the intended C name explicitly with `export "api_name" fn`.
This diagnostic comes from the C preprocessor during a build or JIT run.

| Host | Generated program and runtime | Final link |
|---|---|---|
| macOS | Ordinary `-O2` | `-Wl,-dead_strip` |
| Linux | `-Os -ffunction-sections -fdata-sections` | `-Wl,--gc-sections` |
| Windows | `/O1 /Gy /Gw` | `/link /OPT:REF` |

On Windows use `--cc msvc` or `--cc clang-cl` with `small`. The driver
rejects GCC-style Windows toolchains for this profile. Separately built
package objects and the application's own C files keep their usual flags.

Both profiles apply to one executable build with either driver. Choose
one and specify it once. They preserve ordinary checks and the selected
inlining level. Neither accepts `--debug`, `-g`, `--debug-info`, `--shared`,
`--standalone` or `--jit`. They leave the manifest, lock, JIT and default
build settings unchanged. Omit `--profile` with an older compiler.

Use separate `-o` destinations to keep both executables.
Builds of one entry using the same intermediate directory wait for each
other until linking finishes. The inspection options `--tokens`, `--parse`,
`--dump`, `--dump-docs` and `--check` stop before linking, even when a
previous build left generated C in the cache. Use `--dump-file` to write
a parse dump and continue building.

Additional build options beyond [§5](#5-options-for-run-build-and-check)
are listed below.

| Option | What it does |
|---|---|
| `-o exe` | Where the executable goes. Its directory is made if needed. |
| `--profile dev-fast` | Disable host C optimization for the generated program during this executable build. |
| `--profile small` | Optimize for delivery size and discard unused code at link time. |
| `--debug` | Turn on the overflow, range and tag checks (`GS_DEBUG=1`), and build the C without optimization and with debug information (`/Od /Zi`, or `-O0 -g`), for a debugger. |
| `-g`, `--debug-info` | Enable `--debug` and step through `.goose` source. Emit `#line` directives and a `<stem>.debug.json` map of names, types and scopes beside the C. The default inlining level becomes `-O0`. An explicit `-O1` or `-O2` can remove frames even though the C compiler still runs without optimization. See [Debugging](debugger.md). |
| `--cc name\|path` | The C compiler, as above. |
| `--standalone` | Compile the runtime into the program, rather than linking the runtime object built once per C compiler. |
| `--shared` | Build a self-contained shared library (`lib<stem>.so`, `lib<stem>.dylib` or `<stem>.dll`) instead of an executable. The library has no C `main`; `goose_init`, `goose_exit` and the program's `export fn` symbols are its host API ([reference §24](reference.md#24-calling-c-and-being-called-from-c)). This implies `--standalone`; `--header out.h` ([§8](#8-writing-the-c-yourself)) writes the host's header too. On macOS the library's install name is `@rpath/` and its file name, so a host linked with `-Wl,-rpath,@executable_path` finds it beside itself. |
| `-v` | Print each command the build runs, and what it prints. |
| `--dry-run` | Print the commands the build would run, with their paths, and run none of them. A Makefile or CMake project can take them from here. |

Everything a build makes along the way goes under `GOOSE_HOME`. The program's
C, objects and logs go in `build/prog/<name>-<hash>/`, one directory per
root file. With `-g`, the generated C and source map sit together at the top of
that directory. The two profiles write C under `dev-fast/generated/` and
`small/generated/` and keep link logs and MSVC intermediates separate.
Other native builds write C under `generated/`. The runtime object is
cached under `build/runtime/` per compiler and configuration. The fast
profile reuses the ordinary release runtime. The small profile does so on
macOS and has a separate runtime and lock on Linux and Windows.
When a compile or link fails, the error shows the command
and what it printed, and says where the log is.

## 4. Checking a program

```bash
goose check hello.goose
```

`goose check` parses and typechecks the program and everything it imports,
including the lifetime and bounds checks the compiler makes, and writes and
runs nothing. It prints nothing when the program is correct, and its errors
and exit code 1 when it is not. It takes the options in
[§5](#5-options-for-run-build-and-check). `--diagnostics json` gives an
editor or another tool the errors as data ([§6](#6-what-goose-prints)), and
with `--stacks` a check also reports the program's data stacks.

### bit dev

```sh
bit dev
bit dev --project hello/bit.project -- "first argument" "第二个参数"
bit dev --test
bit dev --test tests/logic_test.goose
bit dev --project hello/bit.project --test tests/parse_test.goose tests/print_test.goose
bit dev --check
bit dev --check --project examples/logq/bit.project --locked --offline
bit dev --check --vendored=local-export
```

bit lang checks the saved application immediately, then checks again after
edits. A missing project or a failed check keeps the watcher alive.
The default manifest is `bit.project` in the current directory. Use
`--project FILE` to select another manifest.

| Command | After a successful check |
| --- | --- |
| `bit dev` | Start `bit run` in the directory containing the manifest. Pass program arguments after `--`. |
| `bit dev --test [TEST_FILE ...]` | Check the selected test roots first, then run them together with `bit test` and its default JIT backend. Omit paths to watch and run the entire suite. |
| `bit dev --check` | Report the result without starting an application or test. |

Use the first two modes only in a trusted project. Both run code on startup
and after saves, with standard input closed. They stop the previous process
tree **before** checking the next version. A server is offline during that
interval and stays offline if compilation fails. An exit, crash or failed
test waits for an edit. There is no retry timer. The test and check modes
are mutually exclusive and take no program arguments.

After `--test`, list one or more `tests/NAME_test.goose` paths relative to
the manifest. [Test discovery](packages.md#testing-an-application) uses
the same rules as `bit test`. Duplicate paths run once in filename order.
A missing selection pauses the whole run until the file reappears.
Editing, adding or deleting an unrelated test does not trigger a run.
Imports of the application and selected tests still count, even when
an imported module is itself an unselected test. Directory errors such
as a literal backslash in a Unix test filename still fail discovery.

Both `--locked` and `--offline` are always in effect. The watcher never
writes the lock or fetches packages. Run `bit lock` explicitly to adopt
dependency changes. For a missing checkout run `bit fetch`, then restart
the watcher or edit a tracked file. A change to `bit cache dir` takes
effect on the next check. It does not trigger a restart on its own.
With `--vendored`, each check verifies
the export in `vendor` beside the manifest. `--vendored=DIR` selects another
directory, with relative paths resolved from the manifest.

The watcher compares file contents, including the manifest, lock, entry,
imported local modules, reached path packages and their `.build` files.
It also watches files read by `embed_file`, `embed_shader` and GLSL
`#include`, including missing files. A shader can be embedded inline.
Missing import candidates stay on the list. A check rebuilds the list,
so replacing a dependency drops its old files. Polling runs at roughly
25 ms intervals with a 20 ms quiet period after a change. Multiple saves
can produce one result. A save during a check can produce two results,
with the last one reflecting the new contents.

Run and test modes also track local C sources and headers explicitly listed
in a loaded `.build` file. They do not discover transitive C includes or
CMake inputs. Only test mode enumerates `tests/*_test.goose`. Build outputs,
editor backups, unrelated projects, the standard library and package caches
are outside the watch set. For exports it tracks the root, `FORMAT` and the presence of
`src` and `objects`, including replacement by symlinks. Restart after
replacing the contents of an export in place.

In check mode, standard output reports `bit dev: checking` followed by
`bit dev: ok` or `bit dev: failed`. Diagnostics go to standard error.
Ctrl-C requests cancellation of the current check. Use `bit check` for
a one-shot exit status in CI.

In run and test modes, standard output belongs to the child. Standard
error carries diagnostics and `bit dev:` messages. After `checking`,
`failed` means the check or launch failed. `running` and `testing` announce
an invocation. A server may still be compiling or binding its port.
`exited N` reports the command's exit status, or 128 plus the signal
number on POSIX.

Press Ctrl-C to stop watching. bit lang terminates the managed process
group or Windows job, writes [scan and CPU totals](../bench/edit_build/watch/README.md)
to standard error and exits with status 0. Forced termination can lose
buffered output. Full or closed pipes can drop supervisor messages.
A nested `process::run_managed` or `bit test --timeout-ms` keeps its own
deadline. On POSIX a guard stops the nested group if its caller exits
during a restart or interrupt. This cleanup is asynchronous. Windows uses
nested jobs. See the [cleanup limits](design/sunbit-dev.md#嵌套受管进程)
for detached programs and older executables.

## 5. Options for run, build and check

These options have the same meaning for `goose run`, `goose build`,
`goose check` and the flag form `goose -o out.c`.

| Option | What it does |
|---|---|
| `-O0`, `-O1`, `-O2` | How much the Goose compiler inlines: nothing, a little, or the most (the default; `-O0` with `-g`). Constant folding and propagation run at every level. For host C optimization see [§3](#3-building-an-executable). |
| `--debug` | Turn on the overflow checks, the range checks of `as` casts and the tag checks (`GS_DEBUG=1`). Each failure names its source line, and an overflow or a cast names the values involved. A build also gets debug information ([§3](#3-building-an-executable)). |
| `-g`, `--debug-info` | `--debug`, and a program built for a debugger ([§3](#3-building-an-executable)). Under `goose run`, a failure or a crash also prints the Goose functions that led to it, innermost first, each with its line; a crash then exits with 255. |
| `-D NAME[=VALUE]` | Define a C macro in the generated program, as `-DNAME[=VALUE]` does too. The define is written into the C itself, so a run and a build see the same source. The value is 1 when none is given. |
| `--stack-reserve size` | The address space reserved for each data stack, from 64K up to 256T with a `K`, `M`, `G` or `T` suffix. The default is 2G. The address space is committed as it is used, so a large reservation costs nothing until it is used. |
| `--stacks` | Report how many data stacks the program and each of its workers use, what that adds up to, and the cap it puts on `hardware_threads()`. |
| `--bce-lines` | Report, for each source line, how many bounds checks the compiler removed and how many it kept. |
| `--no-bce` | Keep every bounds check. The program's `checkfree` functions are then not verified, and the compiler warns about that. |
| `--specs` | Print every specialization of each function, after optimization, as source. |
| `--stats` | Print a few lines about what the compile did: the declarations parsed, the specializations and optimizations, the bounds checks removed, and the files written. |
| `--color auto\|always\|never` | Whether errors and warnings are in color ([§6](#6-what-goose-prints)). |
| `--diagnostics text\|json` | Print errors and warnings as text on stderr (the default), or as JSON on stdout ([§6](#6-what-goose-prints)). |
| `--offline` | Fetch nothing: a package that is not fetched yet is an error at its import ([§7](#7-packages)). |
| `--update` | Fetch the packages declared at a tag or branch again ([§7](#7-packages)). |
| `--stdlib dir` | Where the standard library is ([§12](#12-environment-and-files)). |
| `--cc name\|path` | The C compiler for anything that needs one ([§3](#3-building-an-executable)). |
| `-v` | Print each command that builds C, and what it prints. |

The `-D` macros that the runtime reads, which configure a program:

| Macro | Default | What it sets |
|---|---|---|
| `GS_DEBUG` | 0 | 1 is what `--debug` sets: the overflow, range and tag checks. |
| `GS_STACK_STATS` | 0 | 1 makes each thread program report its data stack use on stderr as it ends. |
| `GS_STACK_RESERVE` | 2 GB | The address space reserved per data stack, which `--stack-reserve` sets. |
| `GS_THREAD_STACK` | 8 MB | The native stack each worker thread reserves, where the system's default is less (512 KB on macOS, 1 MB on Windows). |
| `GS_STACK_GAP` | 1 MB | The unmapped gap after each data stack, which makes runaway growth abort. |
| `GS_STACK_BUDGET` | 32 TB | The address space all thread programs together are meant to take; `hardware_threads()` is capped at what it has room for. |
| `GS_MAX_STACKS` | 1024 | The most data stacks one thread program may use. A program that needs more fails to compile. |
| `GS_SIMD` | 2 | The highest CPU level for `simd` functions' versions under clang on x86-64: 0 or 1 lowers it. |

A program that runs out of a data stack ends with a message that names
`--stack-reserve`. `--stacks` and `-DGS_STACK_STATS=1` show how many stacks
a program uses, and the [implementation
notes](implementation.md#7-the-runtime) explain how they are reserved.

## 6. What goose prints

A run prints only what the program prints. A check that succeeds prints
nothing, and a build prints only the `built` line. Errors and warnings go to
stderr, each with the line of source it is about and, where the compiler
knows the column, a `^~~~` under the code it is about:

```
x.goose:5: warning: redundant `as i64`: an i32 converts to i64 implicitly here
    xs.push(((r as i64) << 32) | (c as i64));
                                  ^~~~~~~~
```

`--stats` adds a few lines about the compile, on stdout, or on stderr for a
run, whose stdout is the program's.

Errors and warnings are in color on a terminal. `--color never`, or a
non-empty `NO_COLOR`, turns color off. `--color always`, or a
`CLICOLOR_FORCE` other than 0, turns it on wherever the output goes.

Work that takes a while, such as fetching a package, building a package's C
or compiling the runtime, prints one line on stderr as it starts. On a
terminal, a live line below it shows what is running, for how long, and the
last line the tool printed, and it is erased when the work is done. When
stderr goes anywhere else (a file, a pipe, a CI log, an agent running the
command), or `TERM` is `dumb`, there is no live line, only the one-line
notes. `GOOSE_PROGRESS=plain` or `GOOSE_PROGRESS=live` overrides that
choice, and `-v` and `--dry-run` always use plain output.

`--diagnostics json` prints the errors and warnings on stdout as a JSON
array, after anything a run's program printed. What `goose` itself would
have printed on stdout, the `--stats` lines and a build's `built` line,
goes to stderr instead. The exit code stays what it would be:

```json
[
  {"severity": "error", "message": "expected a value of type i32, got const u8[:]",
   "file": "bad.goose", "line": 1, "col": 26, "endLine": 1, "endCol": 29,
   "related": [{"message": "in fn main() instantiated from bad.goose:1",
                "file": "bad.goose", "line": 1, "col": 1}],
   "text": "bad.goose:1: error: expected a value of type i32, got const u8[:]\n..."}
]
```

Each object has a `severity` (`error` or `warning`) and a `message`. Where
the place is known, it also has the `file` as the compiler names it, a
1-based `line` and byte `col`, and `endLine` and `endCol` one past the last
byte. `related` holds the lines that follow the message, in the same form,
and `text` holds the whole message as the terminal would have shown it.
For a rejected store of a borrowed view, entries in `related` can point to
the borrowed storage declaration, the longer-lived destination declaration
and the closing brace of the source's scope. The language server publishes
these locations as `relatedInformation`.
An error that is not about the program, such as a missing C compiler, has a
message and text only.

<a id="project-diagnostics-in-sunbit"></a>

### Project diagnostics in bit lang

`bit check --locked --offline --diagnostics json` checks the saved project.
`bit lsp` also checks unsaved source and manifest text, using the saved lock.
For the same project state the two commands identify the same file. CLI
columns count UTF-8 bytes starting at one. LSP positions start at zero and
count UTF-16 code units by default, or UTF-8 bytes when negotiated.

| What went wrong | Where to look and how to recover |
| --- | --- |
| A regular function declares `r: const file::Reader&` | The parameter diagnostic explains ownership transfer. If the function will consume the reader, declare `r: linear file::Reader`, call it with `take r`, and close or transfer the reader in that function. If the caller must retain it, perform the supported read there and pass the bytes. |
| A handle was moved twice | The error marks the second use. CLI `related` and LSP `relatedInformation` locate the first move and where the handle was acquired. |
| Production code imports a test-only package | The diagnostic marks the import. Keep the import in the test, or change the dependency declaration and regenerate the lock if it belongs in production. |
| The project identity or resolved graph differs from the saved lock | The file-wide diagnostic identifies `bit.lock`. Check the intended changes, then run `bit lock`. A failure while resolving a specific source import can still point directly to that import. |
| The lock is missing, or its contents are malformed | A missing lock is reported on `bit.project`. Run `bit lock` to create it. A malformed lock is reported on the saved `bit.lock` itself. Restore a valid lock before retrying. |

An unknown manifest key is underlined at its name, even when its value starts
on another line. The compiler skips an initial UTF-8 BOM. If the editor sends
that character as part of the manifest, LSP ranges account for it.

When the error applies to a whole file, the CLI includes `file` and omits
line and column. LSP requires a range, so it uses an empty range at the start
of that document. To reproduce both interfaces against the bytecount project,
run `python3 test/project_lsp.py --exe build/bit` from the repository root.
[Multica SUNB-9](https://multica.ai/sunbit/issues/01a25588-cd25-797d-8267-17b350562e72)

## 7. Packages

A program that imports a package that has not been fetched yet fetches it
with git into `GOOSE_HOME/pkg` the first time it is run, built or checked,
and builds the package's C there once per C compiler.
[packages.md](packages.md) describes how a program declares its packages.

```bash
goose fetch app.goose               # fetch what app.goose declares, and compile nothing
goose fetch --update app.goose      # fetch packages at a tag or a branch again
goose run --offline app.goose       # fetch nothing; a package not fetched is an error
```

`goose fetch` makes a later session work without a network. A package
pinned to a commit is never fetched again. One pinned to a tag or a branch
is fetched again only with `--update`, which every command that compiles
also takes. The language server never fetches anything.

When a tool that is needed is missing, the error names it: git to fetch,
cmake for a package built with CMake, and a C compiler for any C code. A
program that has no C of its own and uses no package with C needs none of
them. Deleting `GOOSE_HOME` loses nothing that a build cannot recreate
([packages.md](packages.md#5-the-cache) shows what is in it).

### bit init

```text
bit init [DIRECTORY]
bit init --with-tests [DIRECTORY]
bit init --lib [--name NAME] [DIRECTORY]
```

The bit lang driver creates a project in the current directory by default.
A new directory needs an existing parent. The plain application contains
`main.goose`, `bit.project` and `bit.lock`. Only libraries accept `--name`.
The library already includes a test, so `--lib` and `--with-tests` are
mutually exclusive.

```sh
bit init --with-tests hello
cd hello
bit format --check .
bit check
bit run
bit test --locked --offline
```

Expect `42` and one passing test. The [tested application](packages.md#start-an-application-with-a-test)
adds `logic.goose` and `tests/logic_test.goose`. It refuses existing target
files and the corresponding native sidecars `main.build`, `logic.build`
and `tests/logic_test.build`. An existing `tests` must be a directory,
with no symlink at that path. Unrelated files are preserved. Use
`bit test tests/logic_test.goose` to run just the generated test.
If a symlink followed by `..` would change the directory selected by
`--project`, use the resolved path instead.

### bit doc

In a bit lang source build, `bit doc` reads the declarations reachable from
the project entry. A symbol is optional. For example, start in an empty
directory with the source build on your PATH.

```sh
bit init --lib calc
bit doc --project calc/bit.project calc::answer
bit doc --std file close
bit doc --std file read_into --json
```

The first query shows `fn calc::answer() -> i64` and a complete client.
The second selects both overloads of `file::close`, one taking a linear
reader and the other a linear writer. A Python client can check the
report version and read the example without parsing terminal output.

```python
import json
import subprocess

report = json.loads(subprocess.check_output([
    "bit", "doc", "--project", "calc/bit.project", "calc::answer", "--json"
]))
if report["format"] != 1:
    raise ValueError("unsupported interface report")
for item in report["items"]:
    print(item["signature"])
    for example in item["examples"]:
        print(example, end="")
```

To try the client, follow [Create and consume a library](packages.md#create-and-consume-a-library).
From that client, `bit doc --package calc answer` queries the dependency.
In a project with an exported Git dependency, add `--vendored` or
`--vendored=DIR` to read its verified sources instead of the Git cache.

| Selection | Scope and source paths |
| --- | --- |
| `bit doc [SYMBOL]` | The current project, relative to the directory of `bit.project`. Use `--project FILE` to select another manifest. |
| `bit doc --package NAME [SYMBOL]` | One reachable dependency in the application lock, relative to its package directory. |
| `bit doc --std MODULE [SYMBOL]` | One standard module such as `file`, relative to the standard library. Match the filename's case exactly on every platform. No project is needed. |

Project queries always use `--locked --offline`. They verify the application
graph like `bit check`, without writing the manifest or lock. Test-only
packages, unimported files and packages imported by the selected package
do not appear in its results. Run `bit fetch --locked` separately to fill
a missing cache. A bad selection, missing source, invalid graph or parse
error exits with status 1 and a diagnostic on stderr, with no partial report.

Use a leaf name to see all namespaces and overloads. Use `ns::name` for
one namespace or `::name` for the global namespace. A type includes its
visible fields and variants. Use `Pair.a` or `Color.Gray.value` to narrow
the result. The report shows source declarations, before specialization
or return type inference. Run `bit check` and `bit test` to validate code.
Private runtime drivers and opaque resource fields are omitted. A C export
is an extra property of a function. Ordinary bit lang declarations do not
need `export` to appear here.

For `--std`, only the reviewed public names in the compiler's standard
library catalog appear. For example, `bit doc --std json read_string`
shows the public reader, while `decode_string` and `slice_pool_internal`
are implementation details. Query `slice_pool` for the public pool API.
An internal module or hidden name fails with status 1 and no report.
This filter affects documentation only. Project and dependency queries
continue to show source declarations, including helpers with those names.

**JSON format 1** has `format`, `scope` (`project`, `package` or `std`),
`package` and `items`. Items are sorted by relative `file`, then by the
identifier's one-based `line` and UTF-8 byte `column`. Each includes `kind`,
qualified `name`, `signature`, `doc` (empty when undocumented) and `examples`.
Write consecutive `//` lines above a declaration. Complete, unindented
triple-backtick blocks tagged `sunbit` or `goose` in the Markdown are
also returned as source strings. The closing backtick fence may be longer.
Examples shown inside another fenced block are skipped. Queries never
execute snippets.

Functions, structs and enums carry `generics` with a name and any declared
bound. Function `params` include `name`, `type` (null if untyped), `var` and
`optional`. Signatures elide default expressions as `...` like LSP hover.
`returns` is the list of declared return types, or null when there is no
explicit return annotation. `c_export` and `c_import` give the external
symbol where applicable. The existing `--dump-docs` output is unchanged.

## 8. Writing the C yourself

`goose build` covers most needs, and `goose build --dry-run` shows the
commands it runs. To build the C in a build system of your own, or to link
a Goose program into a C or C++ host, give the compiler an output file
instead of a command:

```bash
goose -o tour.c tour.goose                    # the program's C
goose --emit-runtime goose_runtime.c          # the runtime's C
cc -O2 -c goose_runtime.c                     # once, with the programs' compiler and flags
cc -O2 tour.c goose_runtime.o -o tour -lm -pthread
```

On Windows the last two are `cl /O2 /c goose_runtime.c` and
`cl /O2 tour.c goose_runtime.obj`. On Linux, add `-ldl` before glibc 2.34.

`-o out.c` writes the program's C and runs nothing; `--jit` also runs the
program in-process as `goose run` would. The C holds the program and the part
of the runtime that is inlined into it. The rest of the runtime (the OS
layer, the reservation of data stacks, threads and printing) is the C that
`--emit-runtime` writes, which is compiled once and linked with every
program. It takes no `-D` of its own, since a program hands the runtime its
configuration as it starts. Build it with the same C compiler and flags as
the programs. A program from another version of the compiler fails to link
against it (`goose version` prints the runtime's hash, which must match).

| Option | What it does |
|---|---|
| `-o out.c` | Write the program's C, and do not run it. |
| `--standalone` | Write C that holds the whole runtime, and builds on its own: `cc -O2 tour.c -o tour -lm -pthread`. |
| `--header out.h` | Also write a header for a C host, declaring the program's `export fn`s, of which there must be one at least. The C then has no `main`: the host calls `goose_init(argc, argv)` once, which runs the program's `main`, and then calls the exported functions; `goose_exit()` ends the program, after which `goose_init` may start it again. |
| `--include header.h` | Have the generated C include this header, for small shims written against the generated types (spec §7.10). May be repeated. |
| `--jit` | Also run the program in this process. |
| `--emit-runtime out.c` | Write the runtime's C. |
| `--<package>-link msvc\|cc` | Print the path of the response file that links the native part of a package compiled into `goose`, for the `msvc` or `cc` style of command line. |

The [tutorial](tutorial.md#19-calling-goose-from-c) and the
[reference](reference.md#export-fn) show a C host. All the options in
[§5](#5-options-for-run-build-and-check) apply too, `-O` and `-D` among
them.

A program that uses `audio`, `gfx`, `physics` or `ui` also links that
package's native part. When the package is compiled into `goose`, its
response file is part of the compiler's installation:

```bash
cc -O2 cube.c goose_runtime.o -o cube @$(goose --gfx-link cc) -lm -pthread
```

A `ui` program puts the `ui` response file before the `gfx` one it draws
through. For packages that are not compiled in, and for a program's own C,
`goose build --dry-run` prints the commands that build each native part and
the response file it makes.

## 9. Formatting

```bash
goose format src/                  # rewrite every .goose file under src/
goose format --check .             # list the files that are not formatted
goose format < in.goose > out.goose
```

`goose format` rewrites each file in place in the standard layout: the
indentation, the spaces between tokens, blank lines and trailing commas.
Line breaks stay where they are. A directory stands for the `.goose` files
under it, except those in directories whose names start with a dot and in
build trees (directories holding a `CMakeCache.txt`). With no file, or `-`,
it formats standard input to standard output. A file that does not parse is
left as it is, and its errors are printed.

`--check` writes nothing and lists the files that are not formatted. The
exit status is 0 when every file is formatted (or now is), 1 when `--check`
found one that is not, and 2 when a file does not parse or cannot be read or
written, or an option is wrong. [editors.md](editors.md#formatting) shows how
to format on save.

## 10. The language server

```bash
goose lsp
```

`goose lsp` serves an editor over the Language Server Protocol on stdin
and stdout: diagnostics as files change, hover, go to definition,
references and rename, symbols, semantic highlighting, signature help,
completion, inlay hints, folding, code lenses and formatting. It analyzes
the programs whose root files the editor names in its
`initializationOptions` (`entryFiles`), and every open file that none of
them imports. It never fetches a package: one that is not fetched yet is an
error at its import, which `goose fetch` resolves.

| Option | What it does |
|---|---|
| `--stdio` | Serve on stdin and stdout, as it does anyway. Clients pass it. |
| `--stdlib dir` | Where the standard library is. |
| `--probe` | Print the protocol version (`goose lsp 3.17`) and exit. |

The editor can override the startup directory with the `stdlib` field of
`initializationOptions` or later via `workspace/didChangeConfiguration`
(`settings.sunbit.stdlib` for `bit lsp`, `settings.goose.stdlib` for Goose).
An empty string restores the startup selection. Omitting the field keeps
the current selection.

The [VS Code extension](../vscode/README.md) starts the server itself;
[editors.md](editors.md) has the configuration for Neovim, Helix and
Emacs, and the [design notes](design/language_server.md) the details.

## 11. toolchain, version, help and completion

The optional [bitup launcher](toolchains.md) adds `bit toolchain install`,
`list`, `use`, `pin`, `show`, `update`, `rollback`, `forget-rollback`,
`unpin` and `uninstall` when its directory comes first on PATH.
The nearest `bit-toolchain` selects the SDK for a project. `bit.lock`
tracks its dependencies. The launcher forwards `bit toolchain --json`
and ordinary compiler commands to the selected SDK.

`goose toolchain` reports the C compiler a build would use (its name,
version, path, the style of its command line and how it was found), its C++
driver, cmake, git, the packages compiled into `goose`, and `GOOSE_HOME`.
It exits with 1 when there is no C compiler. It takes `--cc` to look for a
particular compiler, `--json` for a report as JSON, and `--refresh` to set
up Visual Studio's environment again rather than take the one kept from
last time.

`goose version`, or `goose --version`, prints the compiler's version and
its runtime's: a hash of the runtime's text, which the runtime that
`--emit-runtime` writes must match.

`goose help` lists the commands and the common options; `goose help
<command>` (or `goose <command> --help`) the options of one. `goose help c`
covers writing the C yourself, and `goose help internals` the options in
[§14](#14-options-for-working-on-the-compiler). `goose help --man` prints
all of it as a man page, which a release ships as `man/goose.1`.

`goose completion bash` (or `zsh`, `fish`, `powershell`) prints a script
that completes the commands, their options and `.goose` files. To have it in
every shell:

```bash
goose completion bash > ~/.local/share/bash-completion/completions/goose
goose completion zsh > "${fpath[1]}/_goose"
goose completion fish > ~/.config/fish/completions/goose.fish
goose completion powershell >> $PROFILE
```

or, for the shell at hand, `source <(goose completion bash)`.

## 12. Environment and files

| Variable | What it does |
|---|---|
| `GOOSE_HOME` | Where fetched packages, build intermediates and settings go. The default is `~/.goose` (`%USERPROFILE%\.goose` on Windows). |
| `GOOSE_CC` | The C compiler, where `--cc` is not given. |
| `GOOSE_STDLIB` | The standard library's directory, where `--stdlib` is not given. |
| `GOOSE_PROGRESS` | `plain` or `live`: how progress shows on stderr. |
| `NO_COLOR` | Set and not empty: no color, unless `--color` says otherwise. |
| `CLICOLOR_FORCE` | Set to anything but 0: color, even when stderr is not a terminal. |
| `GOOSE_TCCLIB` | Where TinyCC's headers and support library are, for a compiler moved away from both its installation and its build tree. |

The compiler selects one standard library per invocation. An explicit
`--stdlib` directory takes priority over a nonempty `GOOSE_STDLIB`. If
the selected library lacks a module, the compiler reports the missing
import. To customize a library, start with the complete matching version
and apply your changes there.

Without either setting, the compiler looks for the standard
library in a `stdlib` directory beside its executable, then in the parent
directories up to three levels above it, which finds a release's and a
source tree's, then in the directory it was built to use (the `stdlib`
of its source tree, wherever the build directory is, or where a package
installs it, CMake's `GOOSE_STDLIB_PATH`), and last in `./stdlib`. The
first directory containing a regular file named `std.goose` wins. This choice does not change
the precedence of local files or declared packages.

`GOOSE_HOME/config` holds settings that apply to every build. It is written
like a sidecar, and its one setting is the C compiler:

<!-- fragment -->
```goose
// ~/.goose/config
cc = "clang";
```

A program's *sidecar*, `foo.build` beside `foo.goose`, names the program's
own C, the libraries it links and the executable's name
([packages.md](packages.md#3-a-program-with-c-of-its-own)). The cache under
`GOOSE_HOME` is described in [packages.md](packages.md#5-the-cache).

## 13. Exit status

| Command | Exit status |
|---|---|
| `run` | The program's: 0 when `main` returns, the code it passes to `exit`, and 1 when it aborts. 1 when it does not compile. |
| `build`, `check`, `fetch`, `-o` | 0 on success, 1 on an error in the program, a failed C compile or a failed fetch. |
| `format` | 0 when every file is formatted, 1 when `--check` found one that is not, 2 on a file that does not parse or a wrong option. |
| `toolchain` | 1 when there is no C compiler. |
| [`bit debug`](#bit-debug) | 0 for a complete observation with confirmed exit and cleanup, 2 for an invalid or unsupported request, 1 for other failures. |
| Other `goose` commands | 1 on a wrong option, a mistyped command, or a missing file. |

## 14. Options for working on the compiler

These look into what the compiler does, and serve its test suite
([testing.md](testing.md)). `goose help internals` lists them.

| Option | What it does |
|---|---|
| `--tokens` | Print the file's tokens. |
| `--parse` | Stop after parsing. |
| `--check` | Stop after typechecking, as `goose check` does. |
| `--dump` | Print the parsed program back as source. |
| `--dump-docs` | Print the documentation comments of the program's declarations, fields and variants. |
| `--dump-file out` | Write that dump to a file, and go on. |
| `--roundtrip` | Check that the dump parses and dumps back to itself. |
| `--multi-test file...` | Compile each file as a run of its own would, and end what each printed with a line on stdout and stderr: `==== goose --multi-test: exit <code> <file>`. A `%` in `-o` stands for each file's name. |
| `--bce-test` | Verify the `// bce:elide` and `// bce:keep` annotations in the source. |
| `--unsafe-no-rf-check` | Leave out the checks after calls that a `return ... from` can pass through. This is unsound, and is only for measuring what they cost. |
| `--no-copy-elision` | Copy every argument and result of a fixed struct over 256 bytes, where the generated C would otherwise share the caller's storage. A program prints the same either way; the test suite compares the two. |
| `--gen-runtime-header` | Regenerate `src/runtime_inline.h` from `src/runtime/` (`GOOSE_RUNTIME` names that directory if it is not found). |
| `--compile-shader file` | Print what a shader compiles to, without a program around it; `--shader-source msl` or `hlsl` prints that source as well. |

`goose format --verify file.goose|dir...` formats each file in memory and
writes nothing. It checks the result as a format does, and that formatting
it again changes nothing, and it skips a file that does not parse. Setting
`GOOSE_ROUNDS` in the environment makes the typechecker trace what keeps a
recursive cycle's rounds going.
