# Debugging Sunbit programs

Run `bit build -g` in the project directory, then open the executable in
LLDB on macOS or GDB on Linux. With MSVC on Windows, keep the linked PDB
beside the executable. The `goose` compatibility command accepts the same
build flags in the examples below.

| Goal | Build option | Default inlining | Generated C |
| --- | --- | --- | --- |
| Ordinary executable | none | `-O2` | optimized |
| Quick native edits | `--profile dev-fast` | `-O2` | unoptimized, ordinary checks |
| Locate a failing runtime check | `--debug` | `-O2` | unoptimized, extra checks and C symbols |
| Set a breakpoint in a `.goose` file | `-g` or `--debug-info` | `-O0` | as for `--debug`, plus source lines and a map |

Use `-g` alone for the most predictable stepping. An explicit `-O1` or
`-O2` can inline calls, in either order with `-g`. Plain `-O0` controls
inlining only. The fast profile rejects debug options. The [native
checks](testing.md#verify-native-source-debugging) exercise these modes.
The [AI debugging proposal](design/sunbit-ai-debugging.md) describes a
future `bit debug` command.

## 1. What `-g` does

`-g` (or `--debug-info`) is `--debug`, with its overflow, range and tag
checks and C debug information, and in addition:

- **Goose lines.** Every line of a function's C is preceded by a `#line`
  naming the Goose line it came from, with the file's absolute path. The
  debugger's source view, breakpoints, stepping and call stack are in the
  `.goose` files. After each function a `#line` hands the C back to the
  `.c` file, so the runtime and helpers keep their own lines.
- **Stepping.** Declaring C locals at the top of the function reduces
  duplicate breakpoint locations. A debugger can still move a breakpoint
  on a comment to the next executable line. Check the actual stopped
  frame. A column can refer to the generated C.
- **Call frames.** The default `-O0` keeps calls visible for inspecting
  arguments and the caller.
- **Live arrays.** A resizable array's count is written each time it
  changes, rather than cached in a local until the array's extent ends,
  so the debugger reads the array as it is from any frame.
- **A debug map.** Beside the C, `<stem>.debug.json` lists each function
  instance's C name and Goose name, its locals with their Goose types and
  the lines they are in scope, the globals, and the fields and variants of
  the program's structs and enums. The C debug information has none of
  these; Goose support in a debugger reads them from the map. Its format
  is at the top of `src/codegen_debugmap.h`.

A native build keeps the generated C and map together in the program's
cache directory. A later build without `-g` writes its C file under
`generated/` (or `dev-fast/generated/`), preserving that pair.
Another `-g` build of the same entry updates both files before linking.
Even a failed link can leave a new map beside an older executable. After
an edit, rebuild successfully and reopen the new program. A debugger
running an old program may display today's source at yesterday's lines.
Separate `-o` executable names still share the entry's cached C and map.
Explicit C output paths remain caller-selected.

`bit run -g` uses the JIT. It can print a backtrace on a failed check,
an `abort` or a crash, innermost function first, each with its line
([JIT backend](design/jit_backend.md#backtraces-and-bounds-checking)).

## 2. On the command line

The C debug information alone is enough to step the Goose source. Take
`area.goose`:

```goose
fn area(w: i64, h: i64) -> i64 {
    let a = w * h;
    return a;
}

fn main() {
    var total: i64 = 0;
    for i in 0..3 {
        total = total + area(i, 2);
    }
    print(total);
}
```

```
$ bit build -g area.goose
$ lldb ./area
(lldb) b area.goose:2
Breakpoint 1: where = area`area_g + 20 at area.goose:2:31
(lldb) run
* thread #1, stop reason = breakpoint 1.1
    frame #0: area`area_g(w_g=0, h_g=2) at area.goose:2:31
-> 2   	    let a = w * h;
(lldb) bt
  * frame #0: area`area_g(w_g=0, h_g=2) at area.goose:2:31
    frame #1: area`main_g(gs_sp=0) at area.goose:9:14
    frame #2: area`main(argc=1, argv=...) at area.c:1773:5
(lldb) next
-> 3   	    return a;
(lldb) frame variable a_g
(gs_i64) a_g = 0
```

Use `next` to step over a statement, `step` to enter a call and `finish`
to return. In GDB, use `break area.goose:2`, `run`, `bt`, `info args`,
`next` and `info locals`. Inspect `a_g` **after** the assignment. Its
stack slot may already display a number on line 2. Even after `finish`,
the caller may still be on the assignment line. Step past it before
reading the result.

What the debugger shows is still the C's: a Goose name with a suffix
(`area_g`, `a_g`), every C local in the function, and Goose values as
C structs. The goose-debugger repository
([github.com/SorinS/goose-debugger](https://github.com/SorinS/goose-debugger))
has Goose support built on the debug map: a module for LLDB and one for
gdb (formatters for Goose values, and Goose names and scopes), natvis
files for Visual Studio and cdb, and `goose-dap` for editors (§3). With
the LLDB module the session above continues:

```
(lldb) command script import goose_lldb.py
(lldb) goose-bt
* #0: area`area at area.goose:3
  #1: area`main at area.goose:9
(lldb) goose-locals
h: i64 = 2
w: i64 = 0
a: i64 = 0
(lldb) finish
-> 9   	        total = total + area(i, 2);
(lldb) goose-locals
total: i64 = 0
i: i64 = 0
```

`goose-catch` stops on a Goose runtime error (a failed assert, a bounds or
overflow check) at the Goose line that failed, instead of letting the
program exit.

## 3. In an editor

Editors debug through the Debug Adapter Protocol (DAP). LLVM's adapter,
`lldb-dap`, works on a `-g` build as it is, with the C names. `goose-dap`,
from the goose-debugger repository, is an adapter that runs `lldb-dap` and
turns its view into Goose: Goose function names in the call stack, the
Goose locals in scope under their own names, Goose names in watches and
breakpoint conditions, and a stop on a runtime error. Its launch
configuration takes `"build": true` and `"source": "main.goose"` to run
`goose build -g` before each session. It needs Python 3 and an `lldb-dap`
(on macOS the Command Line Tools have one).

**IntelliJ** (IDEA, GoLand, CLion 2026.2): the Goose plugin
([github.com/SorinS/goose-idea](https://github.com/SorinS/goose-idea))
debugs through the IDE's own DAP client. Set the compiler and, if it is
not found, the adapter in Settings | Languages & Frameworks | Goose, set a
breakpoint in the gutter of a `.goose` file, and choose Debug on a Goose
run configuration. The plugin builds with `-g`, starts goose-dap (or
lldb-dap), and the IDE's debugger shows the call stack, variables and
watches; F8 steps over and F7 steps into.

**VS Code** (and VSCodium): install LLVM's *LLDB DAP* extension and set
its `lldb-dap.executable-path` setting to goose-dap's full path (the
extension takes a file, not a command on PATH). A launch configuration,
which builds the program and starts it:

```json
{
    "type": "lldb-dap",
    "request": "launch",
    "name": "Debug area",
    "program": "${workspaceFolder}/area",
    "build": true,
    "source": "${workspaceFolder}/area.goose"
}
```

With the bundled Sunbit language extension and LLVM LLDB DAP installed, set a
breakpoint in a `.goose` file and choose **Sunbit: Debug Program with LLDB**.
The command builds with debug information and the owning workspace's
`bit.project` and `bit.lock`, including when the open file belongs to a local
dependency. The language extension declares breakpoint support for `.goose`.
The JIT launch configuration remains available for terminal runs.
[Editor configuration](../vscode/README.md#run-configurations)

**Neovim** (nvim-dap) is to come.

## 4. Limits

- A debugger evaluates C, not Goose: an expression names C variables
  (`total_g + 1`). goose-dap turns the Goose names in a watch or a
  condition into the C ones; it does not call Goose functions.
- `goose run` (the JIT) cannot be debugged; debug a `goose build -g`
  executable. `goose run -g` prints a backtrace when the program fails.
- Stepping into a call to the runtime (checked arithmetic, a push) steps
  into C; goose-dap tells the debugger to step over them.
