# bit lang for Visual Studio Code

An extension for [bit lang](https://bit.mbu.ltd/). With
a compiler that has `bit lsp`, the compiler itself is the language server:
the extension starts it, and the server analyzes your programs as you type.
With an older compiler, the extension checks saved files with `bit check`
instead.
Other editors can use the same server: [bit lang in other editors](../docs/editors.md)
has the configuration for Neovim, Helix and Emacs.

## Features

- With the language server:
  - errors and warnings as you type, over every file of the program (the
    workspace project, configured entry file, or open file);
  - hover with declarations, types, instantiations and documentation
    comments;
  - go to definition (including across imports and on `import` lines);
  - find all references and rename across the program's files;
  - the outline and Go to Symbol in the file and the workspace;
  - semantic highlighting of names that resolve to a function, type,
    parameter, field or variant;
  - signature help while typing a call's arguments;
  - inlay hints for the types of `let`s and `var`s and the parameter names
    at calls;
  - folding of bodies and comment runs;
  - expand selection by syntax;
  - code lenses: above each generic function, the number of its
    instantiations, which a click lists, and **Run** above `main`, which
    runs that file with the JIT.

  **bit lang: Restart Language Server** restarts the server;
  `sunbit.useLanguageServer` turns it off.

- Syntax highlighting for `.goose` files, including nested block comments,
  escaped strings and characters, raw `"""` strings across lines, decimal/hex
  floats, namespaces and builtins.
- Highlighting for `goose` fenced code blocks in Markdown (``` or `~~~`), in the
  editor and in the Markdown preview.
- Bracket matching, auto-closing, indentation, comment toggling, folding and
  snippets (`main`, `fn`, `struct`, `enum`, `for`, `guard`, `match`, and more).
- Without the language server: compiler checks on open/save, error and
  warning underlines, and Problems entries. Use **F8 / Shift+F8** to jump
  between problems. A compiler with `bit check --diagnostics json` reports
  the source range of each error and warning, which is what gets underlined,
  and instantiation chains appear as related locations in Problems at the
  calls that made them. With an older compiler the extension reads the text
  output instead: lexer errors use the compiler's caret, type errors highlight
  the source line, and instantiation chains link to the calling line.
  While a bit lang file is open, a status bar item shows the last check: **bit lang**
  with a check mark, **bit lang: N errors** (opens Problems), or **bit lang: Check
  Failed** when the check failed without a source location (compiler not found,
  timeout, or an unlocated message). A failure also adds a warning in Problems
  on the checked file with no text underlined, and clicking the item opens the
  bit lang output with the full compiler output. With the language server the
  item counts the errors it reports. **Run** next to it runs the file with
  the JIT.
- **bit lang: Check Program**, **bit lang: Run with JIT**, **bit lang: Build
  Executable** (`bit build`: an executable beside the source, linked with
  the packages the program uses), **bit lang: Generate C**, and
  **bit lang: Show Compiler Output** in the Command Palette. The editor's play
  button and **Run** status-bar button run the program in a task terminal,
  with stdin and clickable errors.
- **Ctrl+Shift+B**, **F5**, and **Ctrl+F5** run with JIT while editing bit lang
  (**Cmd+Shift+B** for build on macOS). **bit lang: Run with JIT** is also available
  in VS Code's Run configuration picker.
- Without the language server, a lexical scan provides top-level
  declarations in Outline, breadcrumbs and Go to Symbol (**Ctrl+Shift+O**).
  Imports are also clickable, and are resolved root-relative,
  importing-file-relative (`import .foo;`), or in the standard library, as
  the compiler resolves them.
- Check, Run, Build and Generate C tasks, plus the `$sunbit` problem matcher for
  custom tasks with absolute paths or paths relative to the workspace folder.

The language server also completes names in scope and members after a `.`,
finds references and calls, renames, shows inlay hints, folds, and formats:
**Format Document** (Shift+Alt+F) lays the file out as `bit format` does,
and `"editor.formatOnSave": true` does it on every save. It does not provide
debugging (`docs/design/language_server.md` has the plan). A
function body that no instantiation reaches has no types: hover says so, and
member completion there offers every field and function.

## Install the prebuilt extension

Version 0.1.3 updates the repository links for the move to **bit**.
Versions since 0.1.2 display **bit lang**. Earlier packages display **Sunbit**.
The extension ID, settings and command IDs remain unchanged.

The repository includes [sunbit-language.vsix](sunbit-language.vsix). Download it
and select **Extensions: Install from VSIX...** in VS Code, or install from a
checkout with:

```sh
code --install-extension vscode/sunbit-language.vsix
```

No Python, Node.js, or npm is needed to install the prebuilt extension. Compiler
checks and running programs still require the bit lang compiler (see below).

## Migrate from the Goose extension

The bit lang package ID is `sunbit.sunbit-language`. Existing `.goose` files,
language-specific settings under `[goose]`, and Goose Markdown fences work
as before. Fences can also use `sunbit`. Custom themes that match the root
TextMate scope can change `source.goose` to `source.sunbit`.

| Existing configuration | bit lang configuration |
| --- | --- |
| `goose.compilerPath`, `goose.entryFile` and other `goose.*` settings | The corresponding `sunbit.*` keys. An explicitly configured new key wins, including false, an empty string or an empty list. Unmigrated keys are read from the old configuration. |
| `"type": "goose"` in tasks.json or launch.json | `"type": "sunbit"` |
| `"$goose"` in a task's problemMatcher | `"$sunbit"` |
| `goose.run` and other command IDs in keybindings | `sunbit.run` and the corresponding `sunbit.*` command IDs |

When both extensions are enabled in a window, Goose owns automatic language
services and the default shortcuts. Explicit **bit lang** commands and tasks
remain available. To select bit lang as the language server, choose **Disable
(Workspace)** for `aardappel.goose-language` in Extensions and reload the
window. Other workspaces can keep using Goose.

## Build or develop

To rebuild the VSIX, install Python 3 and Node.js with npm (Node.js 22+
recommended), then run from the repository root:

```sh
python vscode/build_vsix.py
```

The script works from any working directory. It installs the locked npm
dependencies, runs the extension tests, bundles the extension and the language
client library into `dist/extension.js` with esbuild, and writes
`vscode/sunbit-language.vsix`. Use `--skip-install` to reuse existing
`node_modules`. The VSIX file is tracked in Git. Commit the rebuilt file with
extension updates so people can install without building locally. The
extension version still comes from `package.json`.

Open this `vscode/` directory in VS Code and press **F5** to launch an Extension
Development Host with the parent bit lang repository open; the launch runs the
bundler first (`npm run bundle`, after an `npm install`).
Packaging is local; the package is not published to the Marketplace.
The extension is under the repository's [Apache License 2.0](../LICENSE); the
build copies that file into this directory, where `vsce` looks for it, so it
ships inside the package.

## Compiler setup

Build bit lang separately. By default the extension looks in the workspace folder
for `bit`, `build/Release/bit`, `build/Debug/bit`, and `build/bit` (with
`.exe` on Windows), then uses `bit` on PATH. For another location, set
`sunbit.compilerPath` to the executable, without shell quotes or arguments.

A workspace with `bit.project` uses the project entry. For an older folder
with imported modules, set `sunbit.entryFile` to check and run the whole
program while editing any of its modules. For example:

```json
{
  "sunbit.compilerPath": "${workspaceFolder}/build/Release/bit.exe",
  "sunbit.entryFile": "samples/01_tour.goose",
  "sunbit.checkOnSave": true,
  "sunbit.checkTimeout": 15000,
  "sunbit.runArguments": []
}
```

Paths are relative to the containing workspace folder, or the source directory
when no folder is open. Settings can be configured per folder in a multi-root
workspace. `sunbit.stdlibPath` supplies `--stdlib`; leave it empty to use bit lang's
usual lookup, including `GOOSE_STDLIB` and directories near the executable.

The language server is started once per window. It uses the compiler and
standard library of the first workspace folder (or of the open file, if
there is no folder). With `bit`, each workspace folder with a root
`bit.project` uses that project and its lock. Other folders can select a
program with `sunbit.entryFile`. A bit lang file that no entry file imports is analyzed on its own, as
`bit check` would analyze it. The extension asks the compiler whether it
provides a language server (`bit lsp --probe`) at activation and whenever
the bit lang settings, the folders or the workspace's trust change, and
otherwise falls back to the checks described below. The server's output is
in the bit lang output channel. The server does not fetch packages: an
unfetched package is an error at its import, which **bit lang: Check Program**
(with the language server, this runs `bit check` in a terminal) or
`bit fetch` resolves.

Without the language server, checks use `bit check --diagnostics json` and never run the program or
generate C. A compiler that rejects the flag is checked with plain `bit check`
from then on, until it is rebuilt, and its text output is parsed instead; the
bit lang output channel shows the compiler's text either way. Checks run on
saved files, wait while any open bit lang file in the same folder has unsaved
changes, and keep the last result, marked stale, until the next check completes.
Changing bit lang settings or workspace folders, or closing the files that use an
entry file, clears its results instead.
Explicit commands save edited bit lang files, manifests and locks in the same folder first. The compiler
currently stops at the first error and typechecks instantiated functions; the
extension preserves those limitations. Configuring the entry file is particularly
useful for libraries.

**Run with JIT** uses `bit run --project <manifest> --locked` in a project.
Standalone files use `--jit`. Both need a compiler built with TinyCC.
**Generate C** writes a `.c` file alongside the entry file, replacing an existing
file of that name. Compiler execution is disabled in untrusted workspaces;
highlighting, snippets and the outline remain available.

## Tasks

JIT Run is the extension's build task. **Ctrl+Shift+B** runs it directly while
editing a bit lang file; Check, Build Executable and Generate C remain explicit
commands under **Tasks: Run Task** and in the Command Palette. The editor and status-bar play
buttons use the same JIT command. Check-on-save still only checks the program.

The bit lang shortcuts take precedence while a bit lang editor has focus. To use
your existing VS Code build/debug shortcuts instead, set
`"sunbit.useRunKeybindings": false`. Existing `tasks.json` group/default choices
are preserved. Buttons contributed by other extensions, such as CMake Tools,
still control their own build systems; use the **Run** button for bit lang.

**Tasks: Run Task** offers checks, builds and JIT runs for each workspace project,
including when a dependency module is open or the editor has closed. For an
external source such as a shared package cache, select its consuming folder’s
task in **Tasks: Run Task**. Generate C
uses a source file.

For a trusted workspace folder with a `bit.project`, choose **Tasks: Run Test
Task** and select **bit lang: Run Project Tests**. It runs `bit test` against
that folder's lock. The default backend is JIT. To run one test with the
system C compiler, use the following task in `.vscode/tasks.json` with a
compiler that supports test file arguments.

```json
{
  "version": "2.0.0",
  "tasks": [{
    "type": "sunbit",
    "label": "Test the parser",
    "action": "test",
    "backend": "native",
    "file": "tests/parser_test.goose"
  }]
}
```

Omit `file` to run the suite. Use `${file}` to run the active test from the
task's workspace folder.

For a persistent task, add this to your project's `.vscode/tasks.json`:

```json
{
  "version": "2.0.0",
  "tasks": [
    {
      "type": "sunbit",
      "label": "Run bit lang with JIT",
      "action": "run",
      "file": "main.goose",
      "group": { "kind": "build", "isDefault": true },
      "problemMatcher": "$sunbit"
    },
    {
      "type": "sunbit",
      "label": "Generate C",
      "action": "generateC",
      "file": "main.goose",
      "output": "main.c"
    }
  ]
}
```

With `bit`, omitting `file` selects the task folder’s `bit.project` and existing
`bit.lock`. A missing or stale lock produces the usual CLI error. Outside a
project the default is `sunbit.entryFile` or the active bit lang document. An
explicit `file` on a check, run or build task selects standalone mode and supports `${file}` and `${workspaceFolder}`. `output` defaults to the entry file with a
`.c` suffix. Tasks use process arguments directly, including paths with spaces.
Use VS Code's task save behavior to save edited files before running custom tasks.

## Run configurations

Select **bit lang: Run with JIT** in the Run and Debug configuration picker to use
VS Code's native Run controls. This launches the same terminal task with the
selected folder’s project, configured entry or active bit lang file. An optional `.vscode/launch.json`
configuration can choose a specific program:

```json
{
  "version": "0.2.0",
  "configurations": [{
    "type": "sunbit",
    "request": "launch",
    "name": "bit lang: Run with JIT",
    "program": "${workspaceFolder}/main.goose",
    "noDebug": true
  }]
}
```

The JIT configuration runs in a task terminal. Stop
an executing program with **Tasks: Terminate Task** or its terminal's trash
button. Program arguments still come from `sunbit.runArguments`.

For native source breakpoints, install the LLVM **LLDB DAP** extension and
point its `lldb-dap.executable-path` setting at the LLVM adapter if needed.
Set a breakpoint in a dependency and choose **bit lang: Debug Program with LLDB**
from the Command Palette. The extension runs `bit build -g` with the same
project and lock, then launches the resulting executable with that folder as
its working directory and `sunbit.runArguments` as its arguments. Each
session uses its own temporary executable, removed when the session ends.
You can also choose **bit lang: Debug Program with LLDB** in the Run and Debug
picker. A folder-scoped launch uses that project even while viewing a shared
source outside the workspace. In `launch.json` use `"type": "sunbit"`,
`"request": "launch"`, and `"mode": "native"`; add `"program"` to select a
standalone source.
[Native debugging guide](https://github.com/gfushilu07-arch/bit/blob/main/docs/debugger.md)

## Verification

`npm test` covers the TextMate/Oniguruma grammar, declaration and import
scanning, and parsing of JSON and text diagnostics, including Windows paths and
UTF-8 byte columns. It also checks fallback from `--diagnostics json` to text,
task arguments, cancellation, and handling of stale results. Language-server
tests cover probing and setup, then use the real protocol to check diagnostics
after text changes and a hover response.

Compiler integration tests run when a bit lang build exists in the parent
repository. Set `GOOSE_TEST_COMPILER` to test another executable. A missing
compiler is reported as a skip. So are JSON tests with a compiler that lacks the
flag, and server tests with one that lacks the verb.

For the editor integration suite, create an empty directory
`build/goose-extension-fixture` in the parent repository, then select **Test bit lang
Extension** in this directory's Run and Debug menu. This suite writes fixtures
and settings only in that disposable directory. With the language server off,
it exercises activation, real compiler diagnostics, related error locations,
imports, outline, tasks, the edit/save lifecycle, and real JIT execution
through commands, build tasks, and Run configurations. Then, where the
compiler has a language server, it checks a hover answered by the server and
the server's code lenses: a generic function's instantiations, and **Run**
running the file it is in rather than the entry file. Build the compiler with
TinyCC first.

To test the installed package, supply the VS Code application executable and
its CLI, the native LLDB adapter and the LLVM extension directory containing
`package.json`. The runner uses temporary profiles and extension directories.
The archived Goose VSIX below exercises both choices of language server with
the two packages installed. Omit `--legacy-vsix` to test bit lang alone.

```sh
python3 vscode/build_vsix.py
git show ce76d09b:vscode/goose-language.vsix > "$TMPDIR/goose-compat.vsix"
python3 vscode/test/run_project_host.py --editor "$CODE_EXE" --code-cli "$CODE_CLI" \
  --bit "$BIT_EXE" --lldb-dap "$LLDB_DAP" --lldb-extension "$LLDB_EXTENSION" \
  --legacy-vsix "$TMPDIR/goose-compat.vsix"
```

The implementation uses VS Code's [TextMate grammar support](https://code.visualstudio.com/api/language-extensions/syntax-highlight-guide),
[task provider API](https://code.visualstudio.com/api/extension-guides/task-provider),
and [workspace trust API](https://code.visualstudio.com/api/extension-guides/workspace-trust).
