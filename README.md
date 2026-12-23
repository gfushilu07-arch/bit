# bit

[bit.mbu.ltd](https://bit.mbu.ltd/) · [Language reference](docs/sunbit-spec.md) · [First project](#first-project) · [Packages](docs/packages.md)

**bit lang** (formerly Sunbit) is an independent systems programming
language built on Goose. Rust is our benchmark for systems development.
Our goals are fast edit cycles, small deployments, native performance and
clear rules for memory and resource safety.
[Product goals and comparison method (中文)](docs/design/bit-rust-roadmap.md)

[Install and select a toolchain](docs/toolchains.md) ·
[Build a log filter](docs/trials/logfilter/README.md) ·
[Package an application](docs/app-package.md) ·
[Cross-machine trials](docs/trial-results.md) ·
[bit and Rust measurements](bench/rust_compare/hosted-49df6ca/README.md)

The `bit` command runs the compiler, project tools and language server.
The development preview accepts `.goose` sources. In source builds
based on Goose `052dc6ff`, consuming file and network parameters use `linear`.
For example, declare `r: linear file::Reader` and close it with
`file::close(take r)`. Earlier previews used the `own` qualifier.
[Resource signatures and project migration](docs/sunbit-spec.md#从旧资源签名迁移)

## First project

Use the [`snapshot-49df6ca` download](#try-a-bit-lang-candidate) or a recent
source build for this walkthrough. The previous `snapshot-949caaa` predates
`init --with-tests`, `dev`, `debug` and `build --profile`.

Keep the unpacked toolchain together and add the directory containing
`bit` (`bit.exe` on Windows) to `PATH`. Check that `bit help dev`
accepts a test path. Start in an empty directory outside
the toolchain. This example runs and tests offline with the bundled
TinyCC JIT. Git is unnecessary. Only native debugging and building
require a system C compiler.

```sh
bit init --lib calc
bit test --project calc/bit.project --locked --offline
bit init --with-tests hello
cd hello
bit format --check .
bit test --locked --offline
bit add calc --path ../calc --offline
```

Both tests should report `1 passed, 0 failed`. The new dependency has no
lock entry until you import it. Use the library's answer as an upper
limit for the sum. Replace **hello/logic.goose** with these eight lines,
keeping the blank line so the breakpoint below matches.

```goose
namespace logic;
import calc;
import std;

fn add(a: i64, b: i64) -> i64 {
    let total = a + b;
    return min(total, calc::answer());
}
```

Stay in `hello`. Update `bit.lock` once, then verify the app prints `42`
and [watch one test](docs/command_line.md#bit-dev).

```sh
bit lock --offline
bit check --locked --offline
bit run --locked --offline
bit dev --test tests/logic_test.goose
```

Change `a + b` to `a - b` and save. Wait for the assertion to fail.
Leave the watcher running. In another terminal in `hello`, optionally
[inspect the failure](docs/debugger.md#inspect-a-failing-test) with a
native C compiler and Apple LLDB DAP (LLVM 21) on macOS or GDB MI2 on Linux.
Skip this step on Windows (`unsupported_backend`).

```sh
bit debug --json=1 --test tests/logic_test.goose --break logic.goose:7 --watch a,b,total --locked --offline --timeout-ms 30000
```

The first stop shows `a = 19`, `b = 23`, `total = -4`. The debugger
succeeds when it observes the failure. The test's `program.exit_code` is
`1`. Restore `a + b` and save. When the test passes, press Ctrl-C in the
watcher. Use `bit dev --test` for all tests, `bit dev --check` for checks
only or `bit dev` to restart the app on save.

To check editor support, launch `bit lsp` over stdio from an LSP client
rooted at `hello`. In `logic.goose`, mistype the returned `total` as
`missing_total`, then undo it to clear the diagnostic. Rename `total` to
`a` to see a conflict with the parameter. Rename it to `result` instead,
review the two edits and save.

Build a native executable with Xcode Command Line Tools on macOS, GCC
or Clang on Linux, or MSVC C++ tools and Windows SDK on Windows.
On Windows use `-o answer.exe` and run `.\answer.exe` in PowerShell.

```sh
bit test --locked --offline
bit build --locked --offline -o answer
./answer
```

The executable prints `42` and can run without the source tree or `bit`.
For a [simpler application](docs/packages.md#start-an-application-with-a-test)
use `bit init hello` without `--with-tests`. From the parent directory,
[inspect the library](docs/packages.md#create-and-consume-a-library) with
`bit doc --project calc/bit.project calc::answer`. Try
[`bit doc --std file close --json`](docs/command_line.md#bit-doc)
for a machine-readable list of overloads.

## Build from source and explore examples

Development happens on [`main`](https://github.com/gfushilu07-arch/bit/tree/main).
With Git, Python 3, CMake 3.27 or later and a C++20 toolchain installed, run these
commands in a new directory. On Linux install the OpenSSL development
headers. On Windows use a Visual Studio developer shell and replace
`build/bit` with `build/Release/bit.exe`.

```sh
git clone https://github.com/gfushilu07-arch/bit.git
cd bit
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release --target bit
build/bit version
build/bit check examples/logq/main.goose
build/bit deps --project examples/packidx/bit.project --why packindex
build/bit run examples/logq/main.goose -- --help
build/bit build -o logq examples/logq/main.goose
```

For an existing clone of `gfushilu07-arch/sunbit`, update the remote
with `git remote set-url origin https://github.com/gfushilu07-arch/bit.git`.
You can keep the current directory name and existing project files.

For CI and other tools, add `--json` to `bit deps` to read the
[locked dependency graph](docs/packages.md#inspecting-locked-dependencies)
without Git or a populated cache. Add `--tests` to include test dependencies.
With an existing lock, [`bit vendor --locked`](docs/packages.md#exporting-locked-sources)
exports the sources of application and test dependencies.
Use [`--vendored`](docs/packages.md#using-exported-sources) with `bit check`,
`run`, `build`, `test` or `lsp` to verify and use that export without Git.
Omit the option to keep using the normal package cache.

The [`bit add` and `bit remove`](docs/packages.md#adding-and-removing-dependencies)
commands edit the manifest and resolve its lock without changing source files.
In a trusted project, [`bit upgrade NAME`](docs/packages.md#previewing-one-dependency-update)
tries a new selection in a copy, builds the application and runs both test
backends before offering a preview ID for explicit adoption.

The [SQLite walkthrough](docs/packages.md#try-the-sqlite-git-package)
creates an independent Git library and two applications pinned to the same
commit. It requires the system SQLite library on each target.

With a multi-configuration generator, use the executable in `build/Release/`.
An unpacked toolchain has `bit` and the standard library in the same directory.
Native builds use a system C compiler. `SUNBIT_HOME` selects the user directory
(default `~/.sunbit`). Run `bit cache dir` to
inspect the active cache. Use `bit cache dir --set PATH` to keep packages and
build files on another drive, or set `SUNBIT_CACHE_DIR` for one environment.
The `goose` compatibility command uses `GOOSE_HOME`.
[Moving a cache and reverting offline](docs/packages.md#5-the-cache)
The [logq guide](examples/logq/README.md) includes file and pipeline examples.
[packidx](examples/packidx/README.md) uses a bit lang source package to look up
object offsets in Git pack indexes. The [sumcheck project](examples/sumcheck/README.md)
verifies assets listed in a release’s `SHA256SUMS` from any working directory.
With a previously built verifier that lists `--only` in its help, run
`sumcheck --only ARCHIVE SHA256SUMS` to check just the downloaded archive.
Rebuild the verifier from the current source to check multiple archives with
`sumcheck --jobs 4 SHA256SUMS`. Results follow manifest order.
The [unpacked candidate guide](docs/packages.md#use-an-unpacked-candidate-for-a-new-project)
covers creating a project, running its tests and building the verifier offline.

The [countd service](examples/countd/README.md) shows how to build a standalone loopback TCP server, cancel a stalled request, and keep serving. Its [countctl client](examples/countctl/README.md) sends a binary file and verifies the reply.
The [dbtables client](examples/dbtables/README.md) counts tables in an existing database using the host SQLite library.
Starting with `snapshot-bf7427e`, the toolchain includes a [JSON Lines importer](examples/logstore/README.md)
and a [read-only loopback HTTP service](examples/logstored/README.md).
Both use the same SQLite query package. Keep the bundled compiler, runtime
and standard library together and install the host SQLite library.

The first candidate with the writable loopback server [userd](examples/userd/README.md)
and client [userctl](examples/userctl/README.md) is `snapshot-949caaa`. Use synthetic data
and a new database. Any local client can change records. The server needs
system SQLite and the matching runtime with `io::wait_progress`.
From an unpacked build containing these projects, run
`python3 -I -B test/user_packages.py --exe ./bit` (Windows uses `python` and
`.\bit.exe`). The drill uses local Git repositories, a C compiler and temporary
databases. It checks concurrent edits, lost responses, shutdown and recovery.
See the [toolchain requirements and four-platform results](docs/design/sunbit-0.1-workloads.md#可写服务与独立客户端).

<a id="try-a-sunbit-candidate"></a>

### Try a bit lang candidate

The current source build reports `bit lang 0.1.0`. The verified
`snapshot-949caaa` and older archives retain the Sunbit name, version
banner and project greeting. Existing `.goose` files, `bit.project`,
`bit.lock`, cache settings and `SUNBIT_*` variables continue to work.
Scripts that parse `bit version` should allow both names during migration.
Sign in to GitHub to download the verified candidate [`snapshot-49df6ca`](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716).
From the unpacked directory, run `python3 -I -B test/registry_release.py`
(`python` on Windows) to try the [Git registry drill](docs/packages.md#running-the-packaged-registry-drill)
with temporary keys and local repositories.
Use `bit doc --std path` to explore the bundled standard library offline.
`bit test --json` keeps the format 1 report. For a machine-readable distinction
between a timeout and exit code 124, use `bit test --timeout-ms 5000 --json=2`
with a format 2 reader. The bundled [`projtest`](examples/projtest/README.md)
uses format 1 by default and requests format 2 with `--file-timeout-ms`.
Use [`bit vendor --locked`](docs/packages.md#exporting-locked-sources) to
export the dependencies of a locked project. Copy the project, including
`bit.lock` and `vendor/`, to the receiving machine. Run `bit check --vendored`
and keep `--vendored` on subsequent build and test commands.
[Archive hashes and platform results](docs/design/sunbit-v1-review.md#snapshot-49df6ca-四平台验收)
cover all four targets. To roll back to [`snapshot-949caaa`](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542),
restore its compiler, runtime and standard library together. Keep the original
project sources and lock. The older toolchain runs its original `logstore`
and `logstored` projects. Its original `userd` also reads the database
updated by this candidate.

Projects pinned to source that still uses `own` can use `snapshot-da4dbf1`
with its bundled standard library. Keep a copy of the original lock when migrating
the dependency. [Candidate for legacy resource syntax](https://github.com/gfushilu07-arch/bit/actions/runs/48005915321) · [Resource migration guide](docs/sunbit-spec.md#从旧资源签名迁移)

From the new candidate’s **Artifacts**, download the toolchain for your operating system
and CPU and the separate `SHA256SUMS` artifact. Extract both downloads. Compare
the **inner** toolchain archive's digest with its entry in `SHA256SUMS` using
`shasum -a 256` on macOS, `sha256sum` on Linux or `Get-FileHash` in PowerShell.
Extract the verified archive and open a terminal in its directory.

The full download remains the default. A separate [minimal installation](docs/minimal.md)
can be prepared locally for offline projects using `bit`, the standard library
and TinyCC. Keep the full tree for the examples below, the `goose` entry
point and optional packages. [Preparation and verification](docs/testing.md#verify-a-minimal-installation)

On macOS with Xcode Command Line Tools or Linux with GCC or Clang, rebuild
the example and count errors in two log records.

```sh
./bit version
./bit build --project examples/logq/bit.project --locked --offline -O2 -o rebuilt-logq
printf '%s\n' '{"level":"info"}' '{"level":"error"}' | ./rebuilt-logq --level error --count
```

On Windows with Visual Studio C++ or Clang, run the same check in PowerShell.
For a candidate labeled `windows-x64-mingw`, use an x86_64 LLVM-MinGW
toolchain. If Visual Studio is also installed, set `$env:GOOSE_CC` in
PowerShell to the full path of LLVM-MinGW's `clang.exe` before building.

```powershell
.\bit.exe version
.\bit.exe build --project examples/logq/bit.project --locked --offline -O2 -o rebuilt-logq.exe
'{"level":"info"}', '{"level":"error"}' | .\rebuilt-logq.exe --level error --count
```

The expected output of the pipeline is `1` with exit code zero. To record an
independent acceptance, note the workflow run URL, platform, archive digest,
`bit version` output and observed count.
The rebuilt executable can be copied to another directory and run on its own.
Candidates that include `examples/packidx/` also carry a standalone `packidx`
and the matching source package. To rebuild it, run
`./bit build --project examples/packidx/bit.project --locked --offline -O2 -o rebuilt-packidx`
(on Windows, use `.\bit.exe` and `rebuilt-packidx.exe`).
See the [packidx guide](examples/packidx/README.md) to compare a query with Git.

The source directories `examples/filescan` and `examples/tcp-loopback` can be
copied out of the candidate and built with its `bit`. From the unpacked
directory on macOS or Linux, run

```sh
./bit build --offline -O2 -o filescan examples/filescan/main.goose
./filescan README.md
./bit build --offline -O2 -o loopback examples/tcp-loopback/main.goose
./loopback
```

On Windows use `.\bit.exe`, `filescan.exe` and `loopback.exe`. The first
program copies the file to standard output. The second prints
`received 6 bytes; reply 1` after a loopback exchange. The toolchain includes
the static I/O library and records its upstream version and source SHA-256 in
`tcclib/async/backend.json`.

Candidates containing `examples/filecopy` also ship the `packstat` and
`packwhere` projects. From the unpacked directory, build all three offline
with their included locks. Keep the relative path `../packidx/packindex`
from each index tool to its shared library when moving the example tree.

```sh
for app in filecopy packstat packwhere; do
  ./bit build --project "examples/$app/bit.project" --locked --offline -o "rebuilt-$app"
done
```

```powershell
foreach ($app in 'filecopy', 'packstat', 'packwhere') {
    .\bit.exe build --project "examples/$app/bit.project" --locked --offline -o "rebuilt-$app.exe"
}
```

With Python 3 and Git installed, generate two independent projects from the
same unpacked directory. Choose a new output directory. On Windows use
`python` and `.\bit.exe` in this command.

```sh
python3 scripts/setup_pack_projects.py --registry --exe ./bit --out ../pack-projects
```

Each project locks `packindex 1.0.0` from the generated local Git index.
Their READMEs show how to build offline from their separate caches. Use the
unpacked compiler's full path for `bit` if it is outside your PATH. The
index contains its review workflow and `tools/check_registry.py`.
The source toolchain also supports test-only packages, compatible release ranges and
SSH-signed publication to a public Git index. [Manifest examples and registry operator guide](docs/design/sunbit-host-bundles-and-package-scopes.md)

If you use the separately downloaded `logq-…` on macOS or Linux, give it
execute permission with `chmod +x` after extracting the Actions artifact.

## Upstream Goose documentation

The following text and performance claims describe the upstream
[Goose benchmark suite](bench/results.md). See the
[bit lang comparison plan](docs/design/bit-rust-roadmap.md) for the
workloads and measurements needed to compare current bit and Rust builds.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo/logo_white_fg_trans_bg_mini.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/logo/logo_black_fg_white_bg_mini.png">
  <img alt="The Goose programming language" src="docs/logo/logo_black_fg_white_bg_mini.png">
</picture>

## The Goose Programming Language

A memory-safe systems language with no heap allocator, garbage collector, or
lifetime annotations. In this repository's benchmarks, Goose runs faster than
C++ and Rust while using less memory.

[Tutorial](docs/tutorial.md) · [Reference](docs/reference.md) ·
[Specification](docs/goose_spec.md) · [Command line](docs/command_line.md) ·
[Packages](docs/packages.md) ·
[Samples](samples/README.md) · [Benchmarks](bench/results.md) ·
[Standard library](docs/stdlib.md)

Goose has syntax familiar to C and Rust programmers, but **there is no heap**.
Every dynamic value lives inline on data stacks managed by the compiler.
Growth advances a pointer, and memory is freed when its scope ends. The
language's type and lifetime rules make this memory model safe to use.

[![Discord Chat](https://img.shields.io/badge/chat-discord-blue)](https://discord.gg/397eZdbnsR)
[![Twitter Follow](https://img.shields.io/twitter/follow/wvo.svg?style=social)](https://twitter.com/wvo)

## Why Goose

* **Faster than C++ and than safe Rust, while memory safe.** Over sixteen
  benchmarks Goose runs at 3.3x the speed of idiomatic C++, 1.16x hand-optimized
  C++ and 1.12x the best safe Rust, and uses 1.9x, 1.3x and 1.2x less memory
  ([results](bench/results.md)). These gains
  come from Goose's data layouts and memory model.
* **No allocator, no GC, no reference counting, no destructors.** Memory is a
  handful of data stacks that the compiler assigns statically. Freeing a
  structure with a million elements takes a single store, no matter how
  deeply it is nested.
* **Growth preserves references.** A reference into a growing array stays valid for as
  long as the array does. In the corresponding benchmarks, Goose keeps typed
  references where C++ must call `reserve` and safe Rust uses `u32` indices.
* **Memory safe with zero annotations.** There is no lifetime syntax, there
  are no aliasing or exclusivity rules, and there is no `unsafe`. The compiler
  infers what every reference is rooted at and rejects references that could
  outlive their owners.
* **Nested data stays inline.** A string, an array of strings, a record with
  variable-size fields and an array of those records are each stored as one
  contiguous block that contains no pointers. A example record that takes 160 bytes
  and one allocation in C++ takes 29 bytes and no allocations in Goose.
* **Variable sized Enums.** Variable-mode ADTs store each value at
  the size of its own variant rather than that of the largest variant. On the
  benchmark that exercises this, they use 4x less memory than a Rust `enum`
  and run at 2x its speed.
* **Links narrower than pointers.** A relative reference stores a typed, checked
  link as a 1, 2 or 4-byte offset. Structures built from them are position
  independent, so a data structure can be written to a file as is. Saving
  it is a single write, and loading it is a single read followed by a
  verification pass that rejects malformed or hostile data.
* **Everything is built in place, guaranteed.** A value is constructed at its
  final destination through any depth of calls. `items.push(parse(line))`
  writes the parsed record directly into the array, and returning a growable
  array by value does not copy it.
* **Returns across multiple calls.** `return err from load` returns from a
  function any number of frames up the call stack. It is checked statically,
  and needs no unwinder, no `Result` type and no `?` on every call.
* **Threads with no shared memory.** A worker is compiled as a separate program
  with its own memory, and flat values are passed between threads through
  typed queues with a `memcpy`. Data races, locks, atomics and memory
  orderings do not exist in the language.
* **Generics and higher-order functions with no overhead.** An untyped
  parameter is generic. Function values are compile-time entities, so
  `xs.filter() { it > 0 }` compiles to what the handwrittend loop would looks like and builds its
  result directly in its destination.
* **Compiles to C and can call C.** Goose compiles to one C file, so it runs wherever
  a C compiler does and calls C directly through `extern fn`. The bundled
  TinyCC backend compiles and runs a program in-process, with no build step.

The [tutorial](docs/tutorial.md) walks through all of this by example, the
[reference](docs/reference.md) covers the whole language topic by topic,
the [specification](docs/goose_spec.md) has the exact rules, and the
[benchmarks](bench/results.md) have the numbers, including the cases where
Goose loses.

## Features

This section focuses on what distinguishes Goose. The [tutorial](docs/tutorial.md)
explains these features in more detail, and the [samples](samples/README.md)
show them in thirty-one complete programs.

### One memory model: data stacks freed at scope exit

A program has the native call stack, static data and N data stacks, where the
compiler works out N. A data stack is a large address-space reservation with a
bump pointer, and there is no other memory. At most one resizable value is
live per stack and it is always on top, so growth never moves anything and
never checks a capacity. All of this is proved at compile time; the runtime
tracks only the bump pointers.

```goose
for round in 3 {
    var scratch: u8[>..] = [];                        // grow-only: growth is a pointer bump
    for i in 100000 { scratch.push((i % 256) as! u8); }
    print("round ", round, ": ", scratch.len, " bytes");
}                                                     // the free: one store to the stack top
```

### Memory never moves, so references survive growth

```goose
struct Item { id: i32, weight: f32 }

var items: Item[>..] = [];
let first .= items.push(Item { 1, 0.5 });             // a reference to element 0
for i: i32 in 2..1000001 { items.push(Item { i, 0.0 }); }
first.weight = 99.5;                                  // still valid, a million pushes later
```

`push` returns a reference to the new element, so a program can link elements
while building the array. A `vector<T>` or `Vec<T>` may reallocate and cannot
provide this guarantee. Stable references account for several benchmark gains.

### Safe references, no annotations

Every reference and slice has a static *root*: the variable that bounds its
target's lifetime. A reference must not outlive the variable that owns its
target or access that target through an incompatible type. The compiler infers
roots and specializes functions for them, so no annotations are needed. There
are no aliasing or exclusivity rules. When a lifetime check fails, the error
names the reference's root and its destination:

```goose
fn longest(a: u8[:], b: u8[:]) -> u8[:] { if a.len >= b.len { a } else { b } }

var outer: u8[>..] = [];
var w = outer[..];
{
    var inner: u8[>..] = [];
    format(inner, "inner text");
    w = longest(outer, inner);     // error: storing a reference rooted at inner,
}                                  //        which does not outlive the destination (§9.2)
```

A slice `T[:]` lets a function accept a range from any array kind without
copying its elements. For example, `split` returns slices into its input, and
a dictionary keyed by `u8[:]` stores views of strings rather than copies.

### Nested data stays inline

There is no single array type. Instead there is a family of array types that
differ only in how their size can change. Every member is laid out as
`[metadata][elements...]`, inline and packed, never as a pointer to a separate
block of elements:

| Type | What it is |
|---|---|
| `T[k]` | fixed size, known at compile time |
| `T[]`, `T[varint]` | sized at construction, frozen after; a fixed or variable-width length |
| `T[..k]`, `T[..]` | capacity inline; grows and shrinks within it |
| `T[>..]` | **grow-only**: the most commonly used kind; references into it stay valid |
| `T[>..<]` | **grow-shrink**: stacks, queues, heaps |

Strings are `u8` arrays: `u8[>..]` is a builder, `u8[]` a finished string
stored inline in whatever holds it, `u8[..16]` a small string inside a struct,
`u8[:]` a view. A struct may contain variable-size parts, which are stored
inline in declaration order, so a record is a sequence of bytes with no
indirection in it:

```goose
struct Item  { sku: u8[varint], qty: varint, cents: varint }
struct Order { id: varint, customer: u8[varint], items: Item[varint] }

var book: Order[>..] = [];
book.push(Order { id: 1001, customer: "alice",
                  items: [Item { sku: "SKU-441", qty: 2, cents: 1999 },
                          Item { sku: "SKU-7", qty: 1, cents: 500 }] });
```

That order is **29 bytes and 0 allocations**. As C++ `std::string` +
`std::vector<Item>` it is 160 bytes and 1 allocation, and as Rust `String` +
`Vec<Item>` it is 153 bytes and 4 allocations. An entire order book is a single
array, so reading it streams through the cache. The trade-off is that an array
of variable-size elements is sequential: you can iterate it but not index it
(unless you keep a second array of references into it as an index).

### Enums in two sizes

Algebraic data types are the only form of dynamic polymorphism; there is no
inheritance and there are no vtables. Every ADT can be stored in two ways,
chosen at the point of use. Fixed mode (`Shape`) stores a tag plus room for
the largest payload, so values can be indexed and overwritten. Variable mode
(`Shape..`) gives each value exactly the size of its variant. An array of
such values becomes sequential and a value never changes variant, but in
exchange you may take references *into* a payload:

```goose
enum Shape { Circle { r: f64 }, Rect { w: f64, h: f64 }, Dot }

var packed: Shape..[>..] = [];                 // 9, 17 and 1 bytes, not 17 each
packed.push(Shape.Circle { r: 1.0 });
packed.push(Shape.Rect { w: 2.0, h: 3.0 });
packed.push(Shape.Dot);
for s in packed {
    match s { Rect &r => { r.w += 1.0; }, _ => {} }   // edits the payload in place, inside the array
}
```

*Case functions* provide another way to dispatch on a variant: define one
overload per variant. Calls dispatch on the tag through a jump table, and the
compiler checks that the overloads cover every variant:

```goose
fn area(s: Shape.Circle) -> f64 { 3.14159 * s.r * s.r }
fn area(s: Shape.Rect) -> f64   { s.w * s.h }
fn area(s: Shape.Dot) -> f64    { 0.0 }

for s in packed { print(s, " area ", area(s)); }
```

### Links narrower than pointers

A `T&` is a machine address: it takes eight bytes and never dangles. A
*relative reference* is the same link stored as a narrow offset. A `T&<u32>`
is measured from the field itself to a target in the same array, so the
structure is position independent. A `T&<u32 in pool>` is measured from the
base of a named pool, so other arrays can link into the pool. `T&<u32>?` uses
offset 0 as null. Here is a binary search tree in one grow-only array, with
12-byte nodes:

```goose
struct Node { key: i32, left: Node&<u32>?, right: Node&<u32>? }   // 12 bytes, links included

fn insert(pool: Node[>..]&, key: i32) {
    if pool.len == 0 { pool.push(Node { key: key }); return; }
    var cur .= pool[0];                             // .= binds a reference; = would copy the node
    loop {
        if key == cur.key { return; }
        let next = if key < cur.key { cur.left } else { cur.right };
        if next { cur .= next; continue; }          // narrowed by `if`: next is a Node&
        if key < cur.key { cur.left .= pool.push(Node { key: key }); }
        else             { cur.right .= pool.push(Node { key: key }); }
        return;
    }
}
```

References are transparent (there is no `*` or `->`). `.=` binds or retargets
a reference, and `Node?` is a nullable reference that `if`, `guard` and
`assert` narrow. The insert is one push and one store, and the push cannot
invalidate `cur`. When lifetimes are not nested, the standard library's
[`slot_pool<T>`](docs/stdlib.md#slot_pool) pairs a grow-only `items` array
with a freelist. `alloc_ref` reuses a free slot or
pushes a new one, and `free` returns a slot to the pool. Since a slot's memory
is never actually freed, a stale slot reads a *different value of the correct
type* rather than corrupting memory.

[`slice_pool<T>`](docs/stdlib.md#slice_pool) provides contiguous runs with
allocation, free and resize operations. The language features `reusable` and
`reusable[]` are **deprecated** in favor of these pool types. They remain
available for existing code and the [remaining migration gaps](docs/design/root_structs.md#separate-follow-up-reusable-pools-in-the-stdlib);
removal is a later step.

### Saving and loading data as bytes

```goose
var image: u8[>..] = tree.to_bytes();           // a framed byte image of the whole array
var loaded, ok = from_bytes<Node[>..]>(image);  // verified before it becomes a value
image[image.len - 3] = 200;                     // tamper with a link ...
var bad, bok = from_bytes<Node[>..]>(image);    // ... and it is false and an empty array
```

The tree's links are self-relative, so the tree means the same thing wherever
it is stored. Saving it writes its bytes and loading it reads them back, with
no serializer, no schema and no pointer fixups. `from_bytes` checks the
framing, every tag, every length and every link before the bytes become a
value, so a corrupt or hostile file makes it return `false`, never a wild
reference.

### In-place construction

The copy-free construction guarantee
([spec §4.3](docs/goose_spec.md#43-the-in-place-construction-guarantee)) says a
constructed value is always built at its final location, which is passed down
through calls. A function returning a grow-only array by value writes its
elements directly into the caller's variable, or into a field of the record
being built inside another array, so out-parameters are rarely needed.

```goose
words.push(str("word", i));                    // formatted straight into the new element
let evens = xs.filter() { it % 2 == 0 };       // built straight into `evens`: no temporary
book.push(Order { id: 1001, customer: "alice", items: parse_items("SKU-441:2:1999;SKU-7:1:500") });
```

### Returning errors across calls

```goose
struct User { name: u8[..16], age: i32 }

fn load(text: u8[:]) -> User[>..], u8[] {
    var users: User[>..] = [];
    each_split(text, '\n') { users.push(parse_user(it)); };
    return users, "";
}

fn parse_user(line: u8[:]) -> User {              // returns a User: no Result, no error parameter
    let comma = find(line, ",");
    guard comma >= 0 else { return [], str("expected name,age: ", line) from load; }
    let age, ok = parse_int(line[comma + 1..]);
    guard ok else { return [], str("bad age: ", line) from load; }
    let name = trim(line[..comma]);
    return User { name: name, age: age as i32 };
}
```

`return E from f` returns `E` as the result of the innermost active call of
`f`, however many frames up that call is. Every function in between keeps its
plain signature. The construct is checked statically: every call of
`parse_user` must lie inside a `load` call, so nothing can go uncaught at
runtime. It is implemented as a hidden discriminant checked in each frame
rather than as an unwinder, and the message is built directly where `load`'s
caller wants it. The parsers in the samples use it for every syntax error.

### Generics and function blocks

```goose
fn twice(x) { x + x }                              // an untyped parameter is a generic one

fn each_pair<T, F>(xs: T[:]) {                     // F is a function value: a compile-time entity
    for i in 0..xs.len - 1 { F(xs[i], xs[i + 1]); }
}

fn first_gap(xs: i64[:]) -> i64 {
    each_pair(xs) { a, b => if b - a > 1 { return a; } };   // returns from first_gap, not each_pair
    return -1;
}

let evens = xs.filter() { it % 2 == 0 };
let total = fold(xs, 0) { acc, x => acc + x };
sort(xs) { a, b => a > b };
```

Everything is monomorphized. Type arguments are inferred from argument types;
type parameters that do not appear in those types can be supplied explicitly.
Function values are passed as generic parameters. Every call of a function
value is direct and can be inlined, function values cannot escape, and there
are no closure objects or function pointers, so a higher-order function
compiles to exactly the loop it looks like. A block may `return` from its
lexically enclosing function, and nested functions can use the enclosing
function's locals.

### Threads with no shared memory

```goose
thread_fn worker() {                                // a separate program with its own memory
    loop {
        let job = qget<Job>();                      // blocks on the typed queue for Job
        guard job.n >= 0 else { break; }            // -1 means stop
        qput(Result { n: job.n, digits: count_digits(job.n) });
    }
}

for i in n { ids.push(thread_spawn(worker)); }
```

There is no shared mutable memory. A `thread_fn` and everything it calls is
compiled as its own program with its own data stacks and its own copies of the
globals. Values are passed between threads through typed queues, one per
type, and must be *flat*, with no references at any depth. Passing them is
cheap because a flat Goose value is contiguous: a job or a result can carry
real data, such as pixels, and passing it is a single `memcpy`.

A failed check or `abort` in a worker started with `thread_spawn_contained`
ends only that worker. Its message goes to whoever waits for it, not to
stderr, so a supervisor can log it and start another:

```goose
var why: u8[>..] = [];
while !thread_wait(thread_spawn_contained(serve, attempt), why) {
    log(why);                                       // "assert failed (serve.goose:12)"
    why.clear();
    attempt++;
}
```

The first `thread_wait(id, msg)` for a worker takes the message; a caller
that doesn't ask for it loses it.

### Compiling to and calling C

```goose
extern fn hypot(x: f64, y: f64) -> f64;             // straight from libm
extern fn crc32_bytes(s: const u8[:]) -> u32;       // a slice crosses as { data, len }
extern fn stats_of(xs: i32[:], out: Stats&);        // a struct filled through a pointer
```

An `extern fn` binds a Goose signature to a C symbol. The `math` and `os`
modules use this interface. Only types with supported C representations may
cross the boundary; unsupported signatures are rejected at the declaration.
The compiler emits one C file for the whole program. The bundled TinyCC
backend can compile and run that C inside the Goose compiler's process.

### Where the speed comes from

Much of the speed comes from the memory model: no heap allocation or
per-object teardown, contiguous data, narrow links, and enums sized for the
variant they contain. Every index is bounds-checked, and the compiler removes
checks it can prove unnecessary. An `assert` on a slice length often lets the
compiler remove the remaining checks in a kernel, so that the kernel can be
vectorized. `--bce-lines` reports the checks that remain. `checkfree fn`
rejects a kernel if any bounds check remains in it; index types let graph
edges keep the validation done while the graph was built.
Benchmark measurements use whole-process wall-clock time, including teardown.

| Geometric mean over 16 benchmarks | vs idiomatic C++ | vs hand-optimized C++ | vs best safe Rust |
|---|---:|---:|---:|
| speed, MSVC backend | 3.51x | 1.24x | 1.13x |
| speed, clang backend | 3.54x | 1.26x | 1.19x |
| peak memory | 1.95x less | 1.32x less | 1.25x less |

The [summary](bench/summary.md) explains the gains and losses;
[results.md](bench/results.md) has every measurement, and
[design.md](bench/design.md) explains what the suite tests.

### Limitations

* You have to think about where data lives: who owns it, and how long its
  scope lasts. Usually the owner is the function that builds the data, which
  needs no extra work; when it is not, use a `slot_pool` or `slice_pool`.
* Recursive functions cannot keep growable data across a recursive call.
  Scratch data must end before the call, and data that outlives the call is
  passed in as a pool.
* Arrays of variable-size elements can be iterated but not indexed (unless
  you keep an index of references beside them). A fixed-mode enum cannot be
  pointed into, and a variable-mode one cannot be overwritten. You make this
  choice per container.
* There are no escaping closures, no function pointers and no dynamic
  dispatch beyond ADT tags, and only whole-program compilation is supported.
* A slot that was returned to a pool but is still referenced
  reads whatever its next owner put there. That is a logic bug, but never
  memory corruption.

[Tutorial §18](docs/tutorial.md#18-limitations) is the full list.

## Install a release

Prebuilt compilers for Windows (x64), Linux (x64) and macOS (Apple silicon
and Intel) are on the [releases page](https://github.com/aardappel/goose/releases),
with the graphics, audio, ui and physics packages compiled in. Unpack one
anywhere and put its directory on PATH: the compiler finds the standard
library, TinyCC's runtime and the packages beside itself, and keeps what it
builds under `~/.goose` (`GOOSE_HOME`). The archive also holds these docs, the
samples and the VS Code extension.

Each release also has `SHA256SUMS`, the SHA-256 of every archive. In the
directory an archive was downloaded to, `sha256sum -c --ignore-missing
SHA256SUMS` checks it (on macOS, `shasum -a 256` in place of `sha256sum`); on
Windows, `Get-FileHash` prints the hash to compare with the archive's line.

Running a program in-process (`goose file.goose`) needs nothing else on
Windows. On Linux it needs the C library's headers (`libc6-dev`, or
`glibc-devel`); on macOS, the SDK of the Xcode command line tools
(`xcode-select --install`). `goose build` also needs a C compiler: Visual
Studio 2022 or later, or clang, on Windows; gcc or clang elsewhere. The Linux
compiler needs glibc 2.35 or later (Ubuntu 22.04, Debian 12), and the macOS
compiler needs macOS 13.3 or later. macOS keeps a downloaded archive's files
from running until `xattr -dr com.apple.quarantine` is run on the unpacked
directory.

On macOS, a recent release is also on Homebrew: `brew install goose-lang`.

`mise-en-place` (https://mise.jdx.dev/) can also be used to install Goose. First create file `mise.toml` with contents:

```toml
[tools]
"github:aardappel/goose" = "latest"
```

and run `mise install` to install Goose and its dependencies.

## Build and run

You need CMake 3.27 or later, a C++20 compiler (MSVC, clang or gcc) and Python
3 for the Unicode filename table, tests and sample runners. Linux builds
also need the OpenSSL development package (`libssl-dev` on Ubuntu) for
dependency verification. Windows and macOS use their system digest APIs. TinyCC, which the in-process backend is
built from, is part of the tree. The graphics, audio, ui and physics
modules are packages in repositories of their own
([goose_gfx](https://github.com/aardappel/goose_gfx) and
[goose_physics](https://github.com/aardappel/goose_physics);
`docs/design/packages.md`). `-DGOOSE_BUILTIN_LIBS=all` fetches them with git
at configure time, at the pinned tags, and compiles them into the compiler,
so programs that use them run with nothing else installed. Without that
option the compiler is built on its own, and the first time a program
imports one of these packages, the package is built into `~/.goose`, which
needs git, cmake and a C compiler.

```bash
git clone https://github.com/aardappel/goose
cd goose
cmake -B build -DCMAKE_BUILD_TYPE=Release -DGOOSE_BUILTIN_LIBS=all
cmake --build build --config Release
```

`GOOSE_BUILTIN_LIBS` can also name some of the packages (`physics`, or
`gfx`, which includes `audio` and `ui` too). On
Linux, SDL needs the X11 or Wayland development packages
([`third_party/SDL/docs/README-linux.md`](https://github.com/libsdl-org/SDL/blob/main/docs/README-linux.md));
without them the build leaves the `gfx` module out and says what to install.

The runner scripts prefer `build/Release`, then `build/RelWithDebInfo`, then
`build`, then `build/Debug`. Pass `--exe` to select a specific compiler; use an
explicit Debug executable when testing with compiler assertions enabled.
The compiler is `build/goose` (`build/Release/goose.exe` with the Visual Studio
generator), and it finds the standard library in the source tree it was built
from. On Windows 10 version 1903 and later, its embedded manifest selects a
UTF-8 process code page so compiler paths do not depend on the system locale.
Earlier Windows versions retain their legacy code page. Generated native
executables retain their own process settings.

Run a program directly from source, in-process, with no C compiler and no
build step (`goose run` is the explicit form of the same command):

```bash
build/goose samples/01_tour.goose
```

Or build an executable, which is written beside the source. The compiler
finds a C compiler on the machine (`goose toolchain` shows which one) and
links the generated C with the runtime and any native modules the program
uses, including graphics. Both backends support worker threads and typed
queues. For example, `bit run samples/23_mandelbrot_threads.goose` renders
rows in parallel using the packaged compiler alone.

```bash
build/goose build samples/01_tour.goose && samples/01_tour
build/goose build samples/27_gfx_cube.goose && samples/27_gfx_cube
```

`goose check` only typechecks. `--debug` turns on the overflow, range and
tag checks, each of which names its source line when it fails, and
`--bce-lines` reports the bounds checks that remain on each line. Every
resizable value lives on a data stack of 2 GB of reserved address space,
committed as it is used, and `--stack-reserve 16G` changes that size.
[The command line](docs/command_line.md) describes every command and
option, including how to write the C for a build system or a C host of your
own (`goose -o tour.c tour.goose`).

A program with C of its own lists that C in a sidecar file beside the
source, `foo.build` beside `foo.goose`: `c_sources = ["impl.c"];`. Both
forms build that C, so an `extern fn` can call it either way. A program uses
a library by writing `import name from "source";` in its root file. The
source is a directory (`"./lib"`), or a git repository at a tag or commit
(`"owner/repo@v1"` on GitHub, `"host/owner/repo@ref"`), which is fetched
into `~/.goose` and built there once per C compiler
([packages](docs/packages.md)).

A program using `audio` plays procedural mono/stereo PCM through SDL3 without
opening a graphics window. See the [audio reference](docs/stdlib.md#audio).

The test suite and the samples run on Windows, macOS and Linux:

```bash
python test/run_tests.py
python samples/run_samples.py
```

For editing, the [bit lang VS Code extension](vscode/README.md) gives syntax
highlighting, the compiler's language server (`bit lsp`: errors as you
type, hover, go to definition, completion, rename, symbols) and one-key runs
through the JIT:

```bash
code --install-extension vscode/sunbit-language.vsix
```

Other editors can run `goose lsp` themselves; [editors](docs/editors.md)
has the configuration for Neovim, Helix and Emacs.

## Documentation

* [Documentation index](docs/index.md): the map of everything below, and
  the root of the documentation site built from these files
  ([how](docs/site/README.md)).
* [Tutorial](docs/tutorial.md): the friendly introduction, by example. Read
  this first.
* [Language reference](docs/reference.md): every feature, topic by topic,
  with a compiling example for each. It covers the whole language and is
  written to be read.
* [Language specification](docs/goose_spec.md): the exact rules, when you want
  to know why something did not compile.
* [Samples](samples/README.md): thirty-one complete programs in reading
  order, from a tour of the language to a JSON parser, a threaded Mandelbrot, a
  file tree built from two pools, a spinning cube on the GPU, thousands of
  boxes raining into a heap and a to-do list in windows of widgets.
* [Standard library](docs/stdlib.md): fourteen modules, all written in readable
  Goose under `stdlib/`. They include `gfx` for graphics on SDL3's GPU API ([how
  it is built](https://github.com/aardappel/goose_gfx/blob/main/docs/gfx.md))
  and `physics` for rigid body physics on Box3D ([how it is
  built](https://github.com/aardappel/goose_physics/blob/main/docs/physics.md)).
  The `ui` module provides fonts, [text rendering and game
  HUDs](docs/stdlib.md#text-rendering-and-game-huds). It also provides windows
  and widgets on Nuklear, drawn through gfx ([how it is
  built](https://github.com/aardappel/goose_gfx/blob/main/docs/ui.md)).
* [The command line](docs/command_line.md): every command and option of
  `goose`, from running and building to writing the C yourself, the
  formatter and the language server.
* [Building programs and using packages](docs/packages.md): libraries from
  git repositories or directories, a program's own C, and how to make a
  package of your own.
* [Benchmarks](bench/summary.md): the numbers, with the
  [full results](bench/results.md) and the [design](bench/design.md) behind them.
* [Implementation notes](docs/implementation.md): how the compiler works, pass
  by pass, and [how it is tested](docs/testing.md).

## Status

Goose is new. What exists today is a whole-program compiler of about thirty
thousand lines of C++, the specification, the standard library, the samples,
and a test suite that CI runs on Windows, macOS and Linux with an extra
sanitizer job. These are deliberately out of scope for now: moves for
resizable values, more than one resizable per struct, labeled `break`,
namespace privacy, and more OS/library access. Open items are tracked in the
[specification's Appendix B](docs/goose_spec.md#appendix-b-todo--open-items).

## License

Goose is licensed under the [Apache License, Version 2.0](LICENSE).

## Authors

**Wouter van Oortmerssen**: Language Design, Compiler Design, Coding standards.
[home](https://strlen.com/) page, [twitter](https://x.com/wvo).

**Claude Fable**: Compiler implementation, Benchmarking, Sample & Doc writing.

## History & Use of AI

This repo was produced almost entirely with AI, from a human language design.
I had designed Goose several years ago, and had started to implement it,
but running a game startup (which is built on another programming language of mine,
[Lobster](https://strlen.com/lobster/)) there was no time to finish it.
Which was sad, because I knew Goose could do things other languages can't,
and it should exist.

I had not expected AI to help with this until Fable came out. I thought it
might be capable enough to do a good job.
I made it essentially clone the style and structure of my other recent compiler
(Lobster), which is why if you look at the code, it looks rather similar to that.
My initial design had left lots of things unspecified, and lots of back and forth
with Fable made me decide on all of those, and it is now a better language for it.

It is also an experiment in using AI to implement a new language, rather than
reproduce an existing one.

You may wonder why I had it work in C++, if clearly I could have used any
language, like Rust, or my own Lobster, or.. Goose itself (that may still happen).
With Fable, it was my observation that it is almost equally capable in any
language, and the strong guardrails of Rust or other languages are not as pressing
as they once were.
Since the compiler emits C, you likely already need to have a C/C++ compiler around,
so sticking inside one ecosystem would seem to simplify deployment and adoption.
I've also integrated libtcc and who knows what other C libraries in the future.
And, like I said, to have the compiler code mimic my existing Lobster compiler seemed
fun, at least I can read it like it is my own.
