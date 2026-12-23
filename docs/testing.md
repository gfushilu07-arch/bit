# Compiler and runtime tests

> **Deprecated language features:** `reusable` and `reusable[]`. Use
> [`slot_pool<T>`](stdlib.md#slot_pool) for slots and
> [`slice_pool<T>`](stdlib.md#slice_pool) for contiguous runs.
> Builtin behavior and historical examples below remain relevant to existing
> code; removal is planned separately, after the remaining migration gaps.

<details>
<summary>Table of contents</summary>

- [Running the suite](#running-the-suite)
  - [Verify a minimal installation](#verify-a-minimal-installation)
  - [Rehearse one local build](#rehearse-one-local-build)
  - [Replay edit and build measurements](#replay-edit-and-build-measurements)
  - [Verify native source debugging](#verify-native-source-debugging)
  - [Verify the internal debug report](#verify-the-internal-debug-report)
  - [Verify bit debug](#verify-bit-debug)
  - [Replay the debugging benchmark](#replay-the-debugging-benchmark)
  - [Verify native debug artifacts](#verify-native-debug-artifacts)
  - [Replay source variables](#replay-source-variables)
  - [Verify debug session cleanup](#verify-debug-session-cleanup)
  - [Verify the LLDB DAP adapter](#verify-the-lldb-dap-adapter)
  - [Verify the GDB MI2 adapter](#verify-the-gdb-mi2-adapter)
- [Fixture layout](#fixture-layout)
- [Configurations and backends](#configurations-and-backends)
- [Expected output and diagnostics](#expected-output-and-diagnostics)
- [Additional compiler checks](#additional-compiler-checks)
- [Fixture audit](#fixture-audit)

</details>

## Running the suite

To check the language server test client independently, run the first
command below. The next three exercise the shared protocol, bit lang
projects and thread diagnostics.
For a Windows Debug build, use `build/Debug/goose.exe` and `build/Debug/bit.exe`.

```sh
python -I test/lsp_protocol_timeout.py
python -I test/lsp_protocol.py --exe build/goose
python test/project_lsp.py --exe build/bit
python -I test/thread_diagnostics.py --exe build/bit
```

The [protocol deadline checks](design/language_server.md#protocol-client-deadlines)
start a local Python peer and wait for its ready notification before timing
each exchange. A stalled read has a 100 ms budget plus 350 ms for scheduling
and cleanup. The worker has an independent 40 s limit. The full server
fixture suite runs as part of `test/run_tests.py`.

The deterministic language server test sends saved call hierarchy items
through `Server::Handle` directly after a document change. No background
analysis runs between the messages. The same test cancels an edit,
checks that the previous report survives, then settles and checks the
version of the clear. Run the test in a separate build directory.

```sh
cmake -S . -B build-lsp -DGOOSE_BUILD_LSP_TESTS=ON
cmake --build build-lsp --target goose_lsp_test --config Debug
ctest --test-dir build-lsp -C Debug -R lsp_call_hierarchy --output-on-failure
```

Run `python test/run_tests.py --profile baseline --cc native --require-clang`
after a normal compiler build. CI runs this on Windows, macOS and Linux.

The runners execute `-j`/`--jobs` jobs at once, defaulting to one per logical
processor up to 32. Their threads mostly wait for Goose, the C compiler, and the
programs they start. Each job buffers its output, and those buffers are printed
in job order. Logs therefore stay comparable regardless of the number of jobs.
`-j1` runs everything in order on one thread.

Runs of the same fixture are sequential because one run may write a file that
another would see (`stdlib_os.goose`, for example). The Goose-in-Goose chains
and sample runner start first. The sample runner (`samples/run_samples.py`) is a
separate process using the same number of jobs. The -O0 bootstrap chain is the
longest job, and the whole suite takes about as long as that chain.

`--gpu-jobs N` limits concurrent gfx programs within each runner for GPU drivers
that cannot handle many headless devices. There is no limit by default.

For Windows release acceptance, `--cc msvc` runs native sample builds with
the selected `cl.exe`. The runner also supports a prepared command prompt with
`cl.exe` on PATH and its SDK include and library paths set. Add `--require-gpu`
to fail if a graphics sample is skipped on an enabled backend. The manual
Release workflow exposes this check as `require_windows_gpu`. It installs the
verified x64 Vulkan loader and Mesa lavapipe on the temporary runner and
compares each graphics sample's stdout with its fixture on both execution paths.
To repeat it from the matching checkout, set `$package` to the unpacked candidate directory
and run the sample suite in PowerShell.

```powershell
python samples/run_samples.py --exe "$package/bit.exe" --samples-dir "$package/samples" --cc msvc --require-all-modules --require-gpu --gpu-jobs 1
```

For the next candidate, `compare_previous` uses the latest accepted rollback
toolchain in [release_preview.py](../test/release_preview.py). When promoting
a snapshot, record its verified run ID and inner archive digests together and
move `CURRENT_ROLLBACK` to that version. Older entries remain available to
`release_project.py --previous-archive` for historical comparisons.

[SUNB-50](https://multica.ai/sunbit/issues/01a26976-6517-77f5-b43b-1c800cc41c96)
also transfers two projects from the unpacked Linux toolchain to each
candidate runner. The separate `vendor-handoff` artifact contains test inputs
and a transfer checksum. Only the four archives and four standalone programs
belong in `SHA256SUMS`. Use Python 3.12 or newer with assertions enabled for this replay.
The projects and their local Git repositories are disposable.

For a single machine, follow [Rehearse one local build](#rehearse-one-local-build).
The hosted release jobs always require the complete eight-file manifest.

To replay a new run, download its artifacts into `dist/` with the directories
merged. Set `VERSION` to the candidate name, `TARGET` to the matching host
platform and `PREVIOUS` to the pinned older toolchain archive outside `dist/`.
To replay [SUNB-119 (`snapshot-49df6ca`)](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716),
use the matching [`snapshot-949caaa` archive](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542)
as `PREVIOUS`. Keep `--require-rest` to verify both read-only and writable rollback.
The [toolchain trials](toolchains.md) also transfer projects and applications between jobs.
To replay [SUNB-109 (`snapshot-949caaa`)](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542),
use [`snapshot-bf7427e`](https://github.com/gfushilu07-arch/bit/actions/runs/49765033024)
for the same CPU and OS as `PREVIOUS`. This comparison needs its original
`logstore` and `logstored` projects. Omitting `--previous-archive` and
`--countd-baseline` runs a candidate-only check and leaves rollback unverified.
To replay SUNB-95 (`snapshot-bf7427e`), use `snapshot-6196c60` as `PREVIOUS`.
To replay SUNB-82 (`snapshot-6196c60`), use `snapshot-69be123` as `PREVIOUS`.
To replay SUNB-72 (`snapshot-69be123`), use `snapshot-54c07c9` as `PREVIOUS`.
To replay SUNB-63 (`snapshot-54c07c9`), use `snapshot-039c79b` as `PREVIOUS`.
The upgrade check rejects the same version even in separate directories.
Run from the candidate checkout. Put the three original projects from
`8bf32123043402adbf19bc42dc657ce60c1d0a7e` under `previous/examples/`.

Run the inventory check once on any host. It reads all eight downloads,
checks the four archives for the expected executables and CPU types, and
prints their checksums. Compare those values with the **Candidate checksums**
job summary for that commit. The per-platform replay still needs the matching
host to run the programs and verify the reported version. The inventory also
works with `VERSION=snapshot-039c79b` and its original eight files and manifest.

```sh
set -e
python3 test/release_inventory.py --assets dist --version "$VERSION" --require-registry --logstore-source . --require-rest
(cd dist && shasum -a 256 -c vendor-handoff.sha256)
python3 test/release_project.py --assets dist --platform "$TARGET" --version "$VERSION" \
  --vendor-sha256 "$(cut -d' ' -f1 dist/vendor-handoff.sha256)" \
  --previous-archive "$PREVIOUS" --upgrade-from previous/examples \
  --countd-baseline previous/examples/countd --require-threaded-jit \
  --require-package-scopes --require-preview --require-countd --require-stop --require-concurrency \
  --require-reliability --require-applications --require-registry --require-logstore --require-rest \
  --stdlib-report stdlib-report.txt
```

For [SUNB-109](https://multica.ai/sunbit/issues/01a27d3a-0afe-7a12-b70c-bff36a64c6fb),
keep `--require-rest` on both commands. The inventory includes the REST
applications, HTTP libraries, TLS backend sources and offline test scripts.
The [target check](../test/release_rest.py) recomputes the runtime ID from
the checkout, verifies both compiler names and builds the original locked
projects offline. It runs the packaged Git drill in isolated Python mode,
including write conflicts, cancellation before and after commit, restart and
shutdown. The read-only check uses the previous release's original projects
and a fresh copy of the same SQLite database at each stage. Both queries
must return 2 and the input files and database bytes must remain unchanged.
Omit `--require-rest` on both commands for SUNB-95 and older candidates.

For [SUNB-121](https://multica.ai/sunbit/issues/01a29329-6790-791c-9020-db854c847ee7),
pass `--require-rest --previous-archive "$PREVIOUS"` with the pinned
`snapshot-949caaa` archive for the target. The writable check builds that
archive's original `userd` and eight dependencies offline with separate
caches. All three builds use the same source files, locks and temporary
database. The old compiler's service creates user 23 at version 1. The
candidate reads and updates that row, then rejects a stale update with 409.
The old compiler's service must read the updated name and version 2.
An independent SQLite client compares each HTTP result with the stored
row. After each STOP it opens the existing file without creating it,
starts an [exclusive transaction](https://www.sqlite.org/lang_transaction.html#deferred_immediate_and_exclusive_transactions)
without waiting and requires [integrity_check](https://www.sqlite.org/pragma.html#pragma_integrity_check)
to return only `ok`. The pinned `snapshot-bf7427e` baseline predates `userd`
and exercises the read-only projects alone.

Run the fault probes separately against the **current** examples. Set
`PKG` to the extracted package directory. Use `bit.exe` on Windows.

```sh
python3 -B test/user_service.py --exe "$PKG/bit" --examples "$PKG/examples"
python3 -B test/release_rollback.py
```

The first command checks JIT and native at `-O0` and `-O2`. It covers worker
exit before receiving work, after publishing a reply and inside a write
transaction, both before and after the caller times out. The cancellation
probe gates the first worker on the next queued request. Leave the normal
request deadline in place so a replacement worker can finish its own write.
The HTTP checks require a complete 413 response on repeated 4097-byte uploads
and a bounded shutdown when a client sends only the headers. The second
command checks the rollback selection and rejects a missing original lock.

For [SUNB-120](https://multica.ai/sunbit/issues/01a29329-4f41-77f1-9f22-81fad5ebdc02),
keep the project job's [sparse checkout](https://github.com/actions/checkout/blob/v4/README.md#fetch-only-a-single-file)
free of application sources. The inventory compares the two modules and their
tests with the build checkout. The project job reads them from the extracted
archive. `--require-logstore` checks the CLI and LSP field locations, including
the call inside the installed workpool. `--require-rest` runs the locked
workpool suite on JIT and native and compares every test path and result.
The current suite requires `pool`, `owned` and `restart`.

Only the pinned candidate archives for `snapshot-bf7427e` and
`snapshot-949caaa` predate `workpool::send_copy`. Their diagnostic replay
runs the 27 standalone rejections and one clean edit. The latter candidate
also runs its original `pool` test with `--require-rest`. These exceptions
depend on the candidate's version and platform digest, regardless of the
archive used for rollback.

On Windows, a child process can briefly keep a staged directory busy.
Following [Go 1.25's Windows file operations](https://github.com/golang/go/blob/go1.25.0/src/cmd/internal/robustio/robustio_windows.go)
and [graceful-fs 4.2.11](https://github.com/isaacs/node-graceful-fs/blob/v4.2.11/polyfills.js),
the packager retries only a directory rename on Windows errors 5, 32 and
33, for up to six retries. Run `python3 test/release_retries.py --exe ./build/bit`
with a compiler that can find its standard library. The test covers transient
and persistent errors, restoration of the old package and a competing writer.

For [SUNB-95](https://multica.ai/sunbit/issues/01a278bc-7e7c-7f16-a919-366b5f597b90),
run the inventory against a clean checkout of the exact candidate commit.
`--logstore-source .` walks the standard library and the example and benchmark
trees selected in [release_inventory.py](../test/release_inventory.py). It
rejects missing, changed, duplicate or extra bit lang sources, build mappings,
manifests and locks. It compares the async backend's version, source digest
and license with the vendored libuv files. Starting with SUNB-109, it checks
every object in `tcclib/async/sunbit-io.a` or `sunbit-io.lib` against the target
CPU and object format. It requires one object per source in the target's
`uv_a` build, including `async_io_uv.c` and `process_uv.c`, and checks both
linker response files. When updating [libuv 1.53.0](https://github.com/libuv/libuv/blob/v1.53.0/CMakeLists.txt)
or [bit lang's CMake configuration](../cmake/libuv.cmake), review the source
names in `io_objects` and the library order in `IO_LIBRARIES` together.

One host can inspect all four archives without a cross-linker. The reader
uses [Go 1.25's archive alignment rules](https://github.com/golang/go/blob/go1.25.0/src/cmd/link/internal/ld/lib.go#L984)
and handles [LLVM 21's Darwin inline names](https://github.com/llvm/llvm-project/blob/llvmorg-21.1.0/llvm/lib/Object/Archive.cpp#L713)
and [COFF archive indexes](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format#archive-library-file-format).
Run `python3 test/release_rollback.py` to check missing, duplicate, renamed or
mixed objects, invalid name offsets, truncated archives and foreign link flags
even when the outer checksums are recomputed. Names and headers alone cannot
establish that a same-name object contains the intended code.
Each target still has to link and run its own programs.

The project job consumes the downloaded copies. `--require-logstore` checks installed APIs, CLI and LSP
diagnostics, test deadlines and the locked SQLite service at both optimization
levels. With `--previous-archive` it also builds the previous package's original
`projtest` three times, using the previous, current and previous compiler in
that order. To replay `snapshot-6196c60` or older downloads as the candidate,
omit both `--logstore-source .` and `--require-logstore`.

For SUNB-82 and newer packages, keep `--require-registry` on **both**
Python commands above. The inventory checks for complete, unique
registry files in all four archives. Project acceptance runs the
[packaged drill](packages.md#running-the-packaged-registry-drill) with an
isolated Python import path. With `--previous-archive` it also requires five
matching lock digests across the original, candidate and restored toolchains.
Omit `--require-registry` on both commands to replay `snapshot-69be123` or older
downloads. Those packages do not include the drill.

For SUNB-72, `--require-applications` exercises library creation, live path
consumers, a pinned Git consumer, offline interface queries and the SQLite
package installed from the archive. It runs URL resolution and checks the
missing TLS diagnostic on JIT `-O0` and native `-O2`. A comparison uses the
previous archive's original client projects and the previous compiler to
create and retest the SQLite lock. Both versions must include the URL examples.
Omit this option when replaying SUNB-63 against `snapshot-039c79b` or earlier.
Without `--previous-archive` it checks only the current toolchain.

To isolate failures, set `BIT` and `OLD_BIT` to different versions of
the unpacked `bit` or `bit.exe` for the host. Keep each archive's directory
layout intact. Omit `--previous-exe` for a single-toolchain SQLite test.

```sh
python3 test/project_library.py --exe "$BIT"
python3 test/project_doc.py --exe "$BIT" --unpacked
python3 test/sqlite_package.py --exe "$BIT" --unpacked --previous-exe "$OLD_BIT"
```

The release build also [tests the HTTP clients](#replay-the-http-clients)
with a separately built TLS library before upload.

The standard library gate also runs on its own. From the source checkout,
use the first command for CI or the second to compare an unpacked candidate
with the selected previous archive. Set `BIT` to the unpacked
`bit` or `bit.exe`. Use the matching platform for both executables.

```sh
python3 test/stdlib_contract.py --exe build/bit --stdlib stdlib
python3 test/stdlib_contract.py --exe "$BIT" --platform "$TARGET" \
  --previous-archive "$PREVIOUS" --report stdlib-report.txt
```

The gate copies only the compiler, `stdlib` and `tcclib` to a clean location.
It checks source membership and the public signature counts and digests in
[stdlib-modules.tsv](stdlib-modules.tsv), then exercises locked
offline projects with and without the new interfaces. The report identifies
the failing program, phase and optimization level. For a deliberate API
change, inspect the old/new signature lines and update the affected catalog
rows and migration notes together. The comparison preserves the relative
order of visible fields and variants within each owner, plus C import and
export names. Moving an entire declaration or reordering overloads does
not affect the digest. The signatures omit default expressions
and inferred return types. Keep program tests for those behaviors.
Historical release replays can omit `--stdlib-report` when the candidate
predates `bit doc`.

Run `python3 -I test/records_cli.py --exe build/bit --measure` to compare
whole-block and single-byte feeds using the locked `logq` reader and query.
The `stdlib_records` and `tcp_records` fixtures exercise arbitrary boundaries
and socket reads in the baseline suite. [Method and sample results](design/sunbit-records.md).

Run `python3 test/datetime_cli.py --exe build/bit --stdlib stdlib` to compare
log timestamp conversions with an independent Gregorian calendar under
`UTC0` and `EST5`. A native sweep also checks every date in years 0000–9999.
Omit `--stdlib` for an unpacked toolchain. The standard
library gate also checks wall time across a virtual service timeout.
[Range and test cases](design/sunbit-datetime.md).

Use `python3 test/url_cli.py --exe build/bit --backend "$TLS_LIBRARY"`
with the same shared library as the getjson test. The URL package and
urlresolve run without it. Two consumers pin, upgrade and restore the
same Git revisions with the local origin removed during offline builds.
For an unpacked toolchain, use its compiler and add
`--examples "$package/examples"`. [Test scope](design/sunbit-url.md).

Set `compare_previous` on the manual workflow to include the actual rollback.
The [reliability checks](../test/release_reliability.py) build each archive's
own `projtest` and run both readers against both compilers. They check an
ordinary failure with exit code 124 and rejection of unsolicited format 2 by
both default readers. The new reader also runs in explicit file-timeout
mode against producers with format 2. Run
`python3 test/projtest_cli.py --exe build/bit --previous-exe previous/bit`
with an unpacked snapshot-6196c60 to exercise this matrix locally, including
file and project deadlines and surviving-child markers. Omit the last
option to test the current toolchain alone.
The reader in `snapshot-039c79b` must reject byte paths. Both readers must
preserve them when comparing `snapshot-54c07c9` with `snapshot-69be123`.
They also exercise timeouts, process cleanup, named returns, handle transfers,
checked reads, filecopy, native package callbacks and the bundled SQLite examples.
Use a host with SQLite and a Git installation that supports SSH signing for
the offline registry recovery exercise. Without a previous archive this only
checks the current package.

The comparison requires both archives to contain `examples/projtest`.
For a rollback to a toolchain predating that example, omit
`--require-reliability`. Report checks use the
[Python JSON decoder's pair hook](https://github.com/python/cpython/blob/v3.14.0/Lib/json/__init__.py)
to reject repeated fields and compare JSON types, so a boolean or a
floating-point number cannot stand in for an integer exit code.

Omit `--require-reliability` when replaying `snapshot-039c79b` or earlier.
For an older run without the transfer fixture, omit the checksum command and
`--vendor-sha256`. An explicitly empty digest is an error. Run
`python3 test/release_rollback.py` to check rejection before extraction.
See the [coverage and host dependencies](design/sunbit-vendor.md#sunb-50-候选验收).

Before extracting the handoff, check required files, explicit parent directories,
types and portable names. Python's [tarfile data filter](https://github.com/python/cpython/blob/v3.14.0/Lib/tarfile.py)
still runs during extraction. Like [Go x/mod v0.28.0](https://github.com/golang/mod/blob/v0.28.0/zip/zip.go),
check the entire path inventory first so a late file/directory conflict cannot
leave half a project on disk. Content and lock verification follow extraction.

When staging from a Git hook, the packager lists tracked files in the bit lang
checkout using Git's repository-local variable list. The pack-index tests
also isolate their temporary Git repositories and the compiler's fetch
processes from the caller's repository and index. An alternate-index staging
case runs in `test/release_retries.py`. [Git 2.52 hook environment](https://github.com/git/git/blob/v2.52.0/Documentation/githooks.adoc)

The log is divided into sections (parse, roundtrip and typecheck; generated
C; JIT runs; `errors_tc/`; samples; ...). Each section ends with a line
counting its checks, such as `== typecheck errors (...): 1668 ok`. Anything
a section prints other than its ok lines is shown in place, under the
section's title: a failure together with what led to it, and the skips. `-v`
also prints a line for every check that passed. Under GitHub Actions, those
ok lines are kept in a collapsed group per section, and the group is closed
before anything else prints. After the log, the FAIL lines are repeated with
the titles of their sections; under GitHub Actions they are printed as
annotations.

Each fixture is compiled as few times as its checks allow. One run of
`goose --roundtrip --check` parses the fixture, checks that its dump parses
again to the same dump, and typechecks it. That run adds `--bce-test` where
the fixture has annotations, uses `--parse` instead of `--check` for a
`parse-only` fixture, and adds `--dump-file` to write the dump for a
`dump-runtime` fixture. Each run has `--stats`, with which every run that
gets past resolution prints `parsed ok`, so a single `--check` of an `errors_tc/` fixture can tell a
parse failure from a typecheck failure. Where an optimization level both
builds the C and runs the program through TinyCC, one
`goose -O<n> --jit -o <file>` does both: it writes the C, then runs the
program in-process. In this mode the compiler emits each project header
relative to the C output where possible, and resolves it to a local file for
the in-memory run. TinyCC compiles a string and has no output-file directory
to search for a quoted header. The JIT runtime test puts the caller, header
and C output in three different directories, including paths with spaces.
It mixes absolute and relative spellings for `--include` and `-o` and checks
the same relative include in each generated file. The CLI path test also
checks that `-o file.c` in the working directory preserves an explicitly
rooted header. See the [vendored TinyCC revision](../third_party/tinycc/README.md),
its [header search implementation](https://github.com/TinyCC/tinycc/blob/0fb54300b56512754221d80adda85ddb9815bceb/tccpp.c)
and the [GCC quoted include search order](https://gcc.gnu.org/onlinedocs/cpp/Search-Path.html).

Most of those runs, and the runs of the `errors/` and `errors_tc/`
fixtures, share a compiler process with other fixtures.
`goose --multi-test <flags> a.goose b.goose ...` compiles each file in turn,
exactly as a separate run on that file would. It ends each file's part of
stdout and of stderr with a line `==== goose --multi-test: exit <code> <file>`.
From these lines the runner gives every fixture exactly the exit code and
output that a run of its own would have produced. Starting a compiler
process takes about as long as checking a small fixture, so a batch of 20 is
checked in a tenth of the time. If a batch crashes or aborts, the results for
the files before the one it was compiling are kept; that file and the rest
are then run one per process, so the crash is reported for the right
fixture. Runs that write a dump (`dump-runtime`), use `runtime-define`
defines, or run a program (TinyCC) still use one process each.

The C of the fixtures that do not link a native layer is also built a batch
at a time, at each optimization level and for the dump and `GS_DEBUG`
programs. One C compiler run compiles each program's unit with its `main`
renamed, together with a `main` that runs the program named by its first
argument, and links them once against the runtime object
(`CC.compile_programs` in `scripts/toolchain.py`). Every run of a program is
still a separate process. Where a batch does not build, each program in it
is built on its own, which shows why it failed. Starting and linking take
most of a C compiler run's time for these programs, so a batch of 20 builds
in a fifth of the time. `--batch N` sets how many files go to one compiler
process and how many programs go into one executable (by default, a number
that leaves every job some batches); `--batch 1` gives each file its own
process and each program its own executable.

### Verify a minimal installation

From a source checkout with Git and Python 3.12, select a verified full
installation with the matching standard library and TinyCC layout. Set
`FULL` to its unpacked root and `MINIMAL` to a new path outside that tree.
Staging reads the Git index and the installation. It does not run the
target compiler. The default release and its checksums stay separate.

```sh
python3 -B scripts/package_release.py --minimal-from "$FULL" --out "$MINIMAL"
python3 -B -m unittest discover -s bench/toolchain_size
python3 -B bench/toolchain_size/report.py
```

Use the [offline quick start](minimal.md) in a writable project directory.
The unpacked tree has no independent proof of provenance. For the
four-target comparison, follow the [source checkout protocol](../bench/toolchain_size/README.md)
to verify the original downloads, create reproducible archives and test
each on its own target. The optional `--minimal-dir` check in
`test/release_inventory.py` requires pinned full archives for the selected version and still checks the complete candidate. No minimal artifact is
published by the release workflow.

### Rehearse one local build

Use this procedure for [SUNB-122](https://multica.ai/sunbit/issues/01a29329-81c9-7531-8e42-e317a6e63440)
before submitting a candidate. The inventory accepts `--local-pair TARGET`.
The project runner takes `--local-pair` and uses its existing `--platform TARGET`.
Both require the full option name and exactly the archive and standalone
`logq` records for that target. Both validate all four programs before
extraction. Keep the inventory step to verify the packaged sources,
registry tools and libuv. Never use this manifest for publication.

Build a clean checkout at `REV` with the [release configuration](../.github/workflows/release.yml).
For macOS, set `CPU` to `arm64` or `x86_64`, `TARGET` to `macos-arm64` or
`macos-x64` respectively and `PAIR` to an empty absolute output directory
outside the checkout. Use the target's C compiler for dynamic test
libraries too. Under Rosetta, run x86_64 Python and put temporary wrappers
for `clang`, `clang++`, `cc` and `c++` that pass `-arch x86_64` first on the
test PATH. Keep OpenSSL 3 on PATH for the registry drill.
Run the [C callback fixture](../test/safety_boundaries.py) from the build
checkout with the extracted compiler. Both source CI and the release build
job run this test. Neither the project checkout nor the archive contains
the test driver or its C fixture.

```sh
set -eu
unset GOOSE_STDLIB GOOSE_TCCLIB GOOSE_HOME SUNBIT_HOME SUNBIT_CACHE_DIR PYTHONOPTIMIZE PYTHONPATH
REV=$(git rev-parse HEAD)
VERSION="snapshot-$(printf '%.7s' "$REV")"
name="sunbit-$VERSION-$TARGET"
export MACOSX_DEPLOYMENT_TARGET=13.3 COPYFILE_DISABLE=1
cmake -S . -B build/replay -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES="$CPU" \
  -DGOOSE_BUILTIN_LIBS=all -DGOOSE_TCC_LIB_PATH= -DGOOSE_STDLIB_PATH= \
  -DGOOSE_VERSION="$VERSION" -DSUNBIT_VERSION="$VERSION"
cmake --build build/replay --config Release --parallel 3
python3 scripts/package_release.py --build build/replay --config Release --out "$PAIR/$name"
(cd "$PAIR" && tar -czf "$name.tar.gz" "$name" && cp "$name/logq" "logq-$VERSION-$TARGET")
mv build/replay "$(mktemp -d build/replay-away.XXXXXXXX)/build"
PKG=$(mktemp -d)
tar -xzf "$PAIR/$name.tar.gz" -C "$PKG"
SUNBIT_HOME="$PKG/cache" GOOSE_HOME="$PKG/cache" python3 -B test/safety_boundaries.py --exe "$PKG/$name/bit"
```

Move the build checkout aside. Start in a separate
acceptance checkout containing `REV` and the workflow's pinned comparison
commit. Use Python 3.12+ with PyYAML 6. Set `PREVIOUS` to the absolute path of
the pinned archive for the same CPU and OS, and `HANDOFF` to the absolute
directory with the verified Linux vendor fixture and its checksum from the
same producing job. The commands export only the workflow inputs at `REV`,
using just the two updated validation scripts from the acceptance commit.
For a new build, use the same commit for both.

```sh
set -eu
unset PYTHONOPTIMIZE PYTHONPATH
python3 -B test/release_rollback.py
WORK=$(mktemp -d /tmp/sunbit-replay.XXXXXXXX)
WORK=$(cd "$WORK" && pwd -P)
export REV WORK
python3 - <<'PY'
import os, subprocess, tarfile, tempfile, yaml
from pathlib import Path
def show(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"])

rev = os.environ["REV"]
jobs = yaml.safe_load(show(rev, ".github/workflows/release.yml"))["jobs"]
root = Path(os.environ["WORK"])
for job, step, dest in (("checksums", 0, "check"), ("project", 0, "project"),
                        ("project", 1, "project/previous")):
    cfg = jobs[job]["steps"][step]["with"]
    assert not cfg["sparse-checkout-cone-mode"]
    paths = cfg["sparse-checkout"].strip().splitlines()
    assert paths and all(p.startswith("/") for p in paths)
    with tempfile.TemporaryFile() as f:
        subprocess.run(["git", "archive", cfg.get("ref", rev), "--",
                        *(p[1:] for p in paths)], stdout=f, check=True)
        f.seek(0)
        with tarfile.open(fileobj=f) as src:
            src.extractall(root / dest, filter="data")
    for script in ("test/release_project.py", "test/release_inventory.py"):
        if (root / dest / script).is_file():
            (root / dest / script).write_bytes(show("HEAD", script))
PY
(
  cd "$WORK/project"
  test ! -e examples
  test ! -e stdlib
  mkdir dist "$WORK/home" "$WORK/tmp"
  unset XDG_CACHE_HOME
  export HOME="$WORK/home" TMPDIR="$WORK/tmp" PYTHONDONTWRITEBYTECODE=1
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
  archive="sunbit-$VERSION-$TARGET.tar.gz"
  program="logq-$VERSION-$TARGET"
  cp "$PAIR/$archive" "$PAIR/$program" "$HANDOFF/vendor-handoff.tar" "$HANDOFF/vendor-handoff.sha256" dist/
  (cd dist && shasum -a 256 -c vendor-handoff.sha256 && shasum -a 256 "$archive" "$program" > SHA256SUMS)
  python3 ../check/test/release_inventory.py --assets dist --version "$VERSION" --local-pair "$TARGET" \
    --require-registry --logstore-source ../check --require-rest
  python3 -c 'import shutil; shutil.rmtree("../check")'
  python3 -u test/release_project.py --local-pair --assets dist --platform "$TARGET" --version "$VERSION" \
    --stdlib-report stdlib-report.txt --vendor-sha256 "$(cut -d' ' -f1 dist/vendor-handoff.sha256)" \
    --previous-archive "$PREVIOUS" --countd-baseline previous/examples/countd --upgrade-from previous/examples \
    --require-reliability --require-applications --require-registry --require-logstore --require-rest \
    --require-threaded-jit --require-package-scopes --require-preview --require-countd --require-stop --require-concurrency
)
```

Save `$WORK/project/stdlib-report.txt` and `$WORK/project/dist/SHA256SUMS`
before discarding the workspace. For Linux use the Linux build settings
in the workflow. Windows uses a ZIP archive and a standalone `logq.exe`.

### Replay edit and build measurements

To [replay the first project](../bench/edit_build/first/README.md) in
fresh directories outside the checkout, run
`python3 -IB test/first_project.py --package PATH_TO_UNPACKED_FULL_RELEASE --repeat 5`.
This requires a native C compiler and the [debugger for the host](debugger.md#requirements-and-limits).
On Windows the test checks the unsupported debugger response and still runs native builds.

Run `python3 -I test/project_dev.py --exe build/bit` to check the watch
loop with real saves, dependency changes, redirected diagnostics, test
discovery, missing and restored selections, unrelated edits and interrupts.
These checks require Git for a local repository
and a C compiler for native code. On POSIX the test also interrupts a
stalled checkout check and verifies that its child cannot write after exit.
On Windows use `build/Release/bit.exe` or `build/Debug/bit.exe`.
Run `python3 -I test/project_dev_embed.py --exe build/bit` for binary
assets, file and inline shaders, missing includes and recovery. This
compiles GLSL without a GPU.
Run `python3 -I -B test/project_dev_process.py --exe build/bit --output build/dev-new.json`
with a fresh output path to record [restart and shutdown timings](design/sunbit-dev.md).
The test uses an OS-assigned TCP port on loopback, checks the reply after
each handover and interrupts the watcher with unread output pipes. Omit
`--output` to run without saving a report. The same test runs application
and test listeners inside `process::run_managed`, checks a shorter inner
timeout and an early caller exit, and verifies that an unrelated listener
still replies. The timings cover the ordinary runner only.
Run `python3 test/project_test_timeout.py --exe build/bit` to exercise the
opposite deadline order. The outer capture expires while a timed test
worker is still running. A file released after return detects late writes.

The [watch measurements](../bench/edit_build/watch/README.md) use a
Release build and separate copies of `examples/logq` for manual and
automatic checks. The Windows scripts use a private console for Ctrl-Break.

On macOS or Linux, use Python 3.10+ and the system C compiler. The tests
recompute the two reports from their stored samples and reject stale outputs,
missing pairs, lock drift and failed commands. They also check subprocess
cleanup and the compiler timer. No toolchain download is needed for replay.

```sh
python3 -B -m unittest discover -s bench/edit_build
python3 -B bench/edit_build/measure.py report bench/edit_build/macos-arm64.json
python3 -B bench/edit_build/measure.py report bench/edit_build/linux-x64.json
python3 -B bench/edit_build/profiles.py report bench/edit_build/dev-fast/macos-arm64.json
python3 -B bench/edit_build/profiles.py report bench/edit_build/dev-fast/linux-x64.json
```

For a single compiler, the [dev-fast experiment](../bench/edit_build/dev-fast/README.md)
rotates ordinary builds, explicit `-O0` and `--profile dev-fast` on identical
edits. Replay checks the actual host flags, the lock, failed builds, two
launches per successful build and a larger log scan. Run
`python3 -B test/sunbit_cli.py --bin-dir build` for the profile's CLI and
arithmetic checks. The main test runner exercises concurrent runtime and
native cache reuse across profiles with both cc and MSVC flag spellings.

For a new paired run, follow the [edit and build protocol](../bench/edit_build/README.md).
It needs the original accepted archive and a separate Release build for
the same OS and CPU. Keep timing thresholds out of shared CI runners.

### Verify native delivery size

Replay the [delivery measurements](../bench/app_size/README.md) with
Python 3.10+ and test a relocated executable, its callback library and
the ordinary shared-library exports. Use `build/Release/bit.exe` on Windows
with MSVC. The format tests use the native strip tool on macOS and Linux.

```sh
python3 -B -m unittest discover -s bench/app_size
python3 -B test/small_abi.py --exe build/bit --profile small
python3 -B test/sunbit_cli.py --bin-dir build
```

The replay checks recorded compiler flags, executable metadata, first
and repeat runs, diagnostics and the published table. The ABI test builds
fresh binaries, deletes the build tree and checks the missing-library
diagnostic as well. Use the full protocol for new size or timing claims.

### Verify native source debugging

From the repository root, use a matching `bit` and Python 3.10 or later.
The first test covers project test workers on the JIT and native backends.
The second builds and runs a native project with a path dependency.

```sh
python3 -B test/project_test_debug.py --exe build/bit
python3 -B test/debug_source.py --exe build/bit --require-debugger
```

On macOS use Apple LLDB (`xcrun --find lldb`), on Linux GDB. Both need
permission to launch the child. Without `--require-debugger`, a missing
debugger or a recognized launch denial is reported as `SKIP`. Check this
line before claiming live coverage. A wrong frame, lost local or timeout
fails the run. On Windows use
`python -B test/debug_source.py --exe build/Release/bit.exe` with MSVC.
This checks the linked PDB, including its identity, functions and paths.
It skips interactive breakpoints.

Run `python3 -B test/debug_source_test.py` and
`python3 -B test/debug_pdb_test.py` on any platform to check that an
unexpected stop, a partial function name or a damaged record fails.

The test uses a fresh cache and goes from a result of 42 to 48. It checks
the generated C, map, inlining and host flags, checked arithmetic, cache
reuse across modes and an unchanged lock. To [measure warm builds and
symbol sizes](../bench/edit_build/debug/README.md), append
`--measure build/debug-new.json` with a new output path. On Linux this
also requires GNU `size`. CI runs the functional checks without timing.

### Verify the internal debug report

From the repository root, use a C++20 compiler, a matching `bit` and a
Python 3.10+ environment with the test-only schema validator.

```sh
python3 -m pip install 'jsonschema>=4.18,<5'
python3 -B test/debug_report.py --exe build/bit
```

On Windows pass `--exe build/Release/bit.exe` for a Release build.
The test compiles a temporary C++ fixture and feeds it simulated stops.
It checks the [format 1 example](design/sunbit-ai-debugging.md), exit codes,
UTF-8 byte budget, omitted records and rejection of inconsistent evidence.
It also runs four different native failures through `bit test`, compares
their identical format 2 output, then verifies the repaired test in both
formats. The fixture needs no debugger. Use the live checks above to
verify actual stops or [run the public command](#verify-bit-debug).

### Verify bit debug

Use the Python environment above and a compiler built from the same
checkout. The [command example](debugger.md#inspect-a-failing-test) shows
the expected stops, values, program status and original test command.

```sh
python3 -B test/debug_cli.py --exe build/bit
python3 -B test/debug_cli.py --exe build/bit --no-live
python3 -B test/debug_cli.py --exe build/bit --require-debugger
```

All modes check usage, shell completions, the distinction from `goose`,
rejected options, an unavailable debugger and format 1 reports. CI uses
`--no-live` alongside both protocol replay suites. On Linux this also
uses a scripted MI peer with a real native build to reject a launch or
disconnect after the program starts. It checks the number of launch
attempts and verifies cleanup. No GDB installation is needed for this
part. Windows checks the unsupported backend response. POSIX checks
both an early disconnect and a reader that keeps a full pipe open.
The artifact tests also redirect a manifest path across two directories
sharing one hard-linked manifest, before building and after handoff.

Use `--require-debugger` for a real [Apple LLDB](#verify-the-lldb-dap-adapter)
or [Linux GDB](#verify-the-gdb-mi2-adapter) run. Without either switch,
the script reports a skip if the platform or debugger is unavailable.
The test checks a failure with the default JIT, a native observation
where the tool exits 0 and the program exits 1, then the same JIT
command after correcting the source. A second input catches a constant
answer. It also checks an unchanged lock, rejected source paths, zero
launches on build failure, one launch across repeated hits, source
edits, and a timeout after observation. After timeout the test also
checks that the recorded process is gone. It requires a single JSON
document and empty stderr for format 1, even on a compile error.

Run `python3 -B test/sunbit_cli.py --bin-dir build` for ordinary builds,
`dev-fast` and `small`. On Windows, run this check in a fresh shell without
preloading `vcvars64.bat` so the MSVC discovery test can initialize
the toolchain itself. Run `test/project_test_cli.py`, `test/project_test_json.py`,
`test/project_test_debug.py` and `test/project_test_timeout.py` with
`--exe build/bit` for the existing project test interfaces.

### Replay the debugging benchmark

Run `python3 -B bench/debug/measure.py --self-test` with the same Python
environment as the report tests. CI checks the scorer without a debugger,
model or network. On macOS or Linux use
`python3 -B bench/debug/test_cases.py --exe build/bit` to compare the
original JIT diagnostics with real native stops on five fixtures.
On macOS with Apple LLDB, `python3 -B bench/debug/test_manual.py`
also exercises the interactive decision at the first stop, including
cleanup if the caller times out.

See the [blind evaluation](../bench/debug/README.md) for collecting
private evidence and replaying all three arms. The fixed LLDB commands
measure tool cost separately. Only the model chooses stops in the blind
runs. Each model trial starts from a new project and a new bit lang home.
A successful debugger exit alone cannot count as a repair.

### Verify native debug artifacts

Build `bit` from the same checkout and run these checks from the repository root.

```sh
python3 -B test/debug_artifacts.py --exe build/bit
python3 -B test/debug_symbols.py
python3 -B test/project_test_debug.py --exe build/bit
```

On Windows use `python` and `--exe build/Release/bit.exe` for a Release build.
The first test creates an application and two test dependencies with
identically named modules. A normal native test leaves a known executable
and a marker. Two private builds then have to select the right source, keep
their outputs separate and leave the marker absent. The probe only checks
the handoff points for launch, stop and report. It never starts the test.
It checks the test, program and cold runtime locks, cache changes, edits
with preserved timestamps, incomplete manifests, missing symbols, embedded
data and native headers. Replacing the entire private directory must leave
the replacement intact and mark cleanup unconfirmed. The separate symbol
test builds a tiny C executable, then passes mismatched or truncated bytes
to the same C++ checker used by the driver.

On macOS and Linux the test also wraps the C compiler to fail the link,
remove symbols, substitute an old executable with its own symbols or edit
a dependency during linking. Linux needs `strip`. Windows verifies the linked
MSVC PDB and rejects changes after handoff. See the
[build identity rules](design/sunbit-ai-debugging.md#只启动本次构建) and
[the live debugger checks](#verify-native-source-debugging) for the limits of this test.

### Replay source variables

Use the same checkout, C++20 compiler and Python environment as for the
[internal report](#verify-the-internal-debug-report).

```sh
python3 -B test/debug_values.py --exe build/bit
```

The test builds three native test programs and compares their private
declarations with the version 1 source maps. A C++ fixture replays recorded
frames through the production value reader and report writer. It checks
initialization, shadowing, 64-bit limits, unsupported types, stale builds,
call identity and stack truncation. The compiler supplies the declarations.
The fixture supplies the native values and invocation identities. This
check does not start a debugger or evaluate expressions.

### Verify debug session cleanup

Use the same build and Python environment as for the private artifact checks.
Run from the checkout with local loopback sockets available.

```sh
python3 -B test/debug_session.py --exe build/bit
python3 -I -B test/project_dev_process.py --exe build/bit
python3 -B test/project_test_timeout.py --exe build/bit
python3 -B test/process_capture.py --exe build/bit
```

The first script links a temporary C++ driver against the process layer.
A local Python backend exchanges framed and line-based messages, then
simulates blocked writes, partial replies, premature EOF and continuous
output. A separate program and its worker exercise stdin EOF, output
isolation, port reuse and cancellation. An unrelated service using the
same executable must survive. The script checks open descriptors or handles
after one and eight pairs of sessions. On POSIX it also checks a writer
outside the group and sends SIGINT during a native compile.

The real compiler runs a separate preflight deadline test and a deliberately
slow C compiler. The session log shows the requested budget, wall time
and cleanup time. Tests allow 500 ms of scheduling variation beyond the
2000 ms cleanup budget. The other scripts cover existing watch, test and
capture behavior. Use the [live checks](#verify-native-source-debugging)
separately for actual debugger stops.

### Verify the LLDB DAP adapter

Use the same build and Python environment as for the private artifact checks.
Run from the matching source checkout.

```sh
python3 -B test/debug_dap.py --exe build/bit
python3 -B test/debug_dap.py --exe build/bit --replay-only
python3 -B test/debug_dap.py --exe build/bit --require-debugger
```

Every mode checks that the supplied compiler rejects an unavailable
backend before building a project. The test then builds a temporary C++
probe. A Python peer checks the adapter's requests and replays stops,
out-of-order events, malformed replies and cancellation. CI uses
`--replay-only` on all platforms without a debugger.

The default run also tests the compiler's private adapter on macOS with
Apple `lldb-dap` from `/usr/bin/xcrun --find lldb-dap`. The version output
must identify both LLVM 21.x and Apple `liblldb: lldb-`. Missing tools and
unsupported versions produce a separate skip message. Use
`--require-debugger` to make either condition fail the run.

The live tests check a source step from `w=6` and `h=7` to the first
readable `a=48`, byte and boolean arguments, a dependency breakpoint in a
loop, missed and relocated breakpoints, and suppression of stale
snapshots after a source edit.
They also check that the project’s `.lldbinit` stays inactive, that a
signal interrupts a step, and that cancellation and timeout stop the
test. A fork fixture checks that cleanup waits for the process group
and reports `unconfirmed` if another member outlives the cleanup budget.
Both fixture children exit on their own.

### Verify the GDB MI2 adapter

Use the same build and Python environment as the DAP checks.

```sh
python3 -B test/debug_mi.py --exe build/bit
python3 -B test/debug_mi.py --exe build/bit --replay-only
python3 -B test/debug_mi.py --exe build/bit --require-debugger
```

All modes verify that missing GDB prevents a build, compile the MI parser
checks, and run a scripted MI2 peer. The peer checks the fixed command
set, request tokens, and rejection before launch if automatic loading or
inferior I/O isolation cannot be verified. On Linux the test builds a
private C helper for process identity checks. Copying `/bin/sleep` under
a different name can make a multicall binary exit immediately. One case
deliberately reaps the helper before reporting a stop and checks that the
adapter rejects the stop without querying the thread.
The wrong-PID case verifies that cleanup finds that child independently
and reports uncertain ownership. CI uses `--replay-only`.

The default run also exercises GDB on Linux when available on PATH.
Use `--require-debugger` for live acceptance. The tested setup uses
GDB 12.1, Python 3.10 and Linux 6.18 on x86_64. It allows GDB to trace
its own child and exposes procfs, pidfds and child subreaping. The
fork tests need process group signalling via pidfd (Linux 6.9 or later).
The disconnect fixture checks the identity of its own GDB and kills
that debugger through a pidfd. Run only with a trusted local toolchain.

The live check compares the same source step, scalars and natural exit
as the LLDB fixture. A native control prints 42, 49 and 56 alongside
MI-shaped output. In the debug run the program reads EOF and writes to
`/dev/null`. The test compares a separate result file, checks that no
program output entered the report, and verifies that both the child
and its group leader are gone after normal exit, cancellation and
debugger loss. The [public command tests](#verify-bit-debug) run separately.

### Replay the HTTP clients

Run these checks from the matching source checkout with Python assertions
enabled and `cryptography>=42` installed for the temporary certificates.
Set `package` to the unpacked directory and `BIT` to its `bit` or `bit.exe`.
Build the [TLS client library](../examples/tlsecho/README.md) from the
package's `examples/tlsecho/backend` for the same architecture as `BIT`.
Install it outside the package and set `TLS_LIBRARY` to the shared library file.

```sh
set -e
python3 test/getjson_cli.py --exe "$BIT" --examples "$package/examples" --backend "$TLS_LIBRARY"
python3 test/url_cli.py --exe "$BIT" --examples "$package/examples" --backend "$TLS_LIBRARY"
python3 test/httpclient_cli.py --exe "$BIT" --examples "$package/examples" --backend "$TLS_LIBRARY"
```

The last command requires SUNB-109 or newer. It checks that a GET, its
retry and its redirect all pass the same absolute deadline to the transport.
A separate loopback peer withholds the redirected response and observes the
client closing the connection. Omit `--backend "$TLS_LIBRARY"` on the last
command for plaintext coverage alone.

## Fixture layout

Test fixtures are grouped by category; `run_tests.py` stays at the root of `test/`:

| Path under `test/` | Coverage |
|---|---|
| `syntax/` | Lexer, parser, dump grouping, imports and namespace resolution. Imported helpers live in `syntax/ns/` and `syntax/sub/`. `raw_strings_crlf.goose` is the only file checked out with CRLF line breaks (`.gitattributes`). |
| `typing/` | Types, generics, constants, optional narrowing, dispatch results and recursive return contracts. |
| `lifetimes/` | Reference roots, byte views, borrowed contents and shrinking while references are live. |
| `codegen/` | C names, evaluation order, representations, frame/stack layout and aliasing. |
| `optimizer/` | Inlining, tail recursion and bounds-check elimination. |
| `runtime/` | Runtime diagnostics, reusable slot and slice pool operations and array size checks, and `runtime_trim_memory.c`, the native test of releasing unused data-stack memory. |
| `storage/` | Relative references, pools and serialization. |
| `threads/` | Workers, queues, shared globals, contained workers' aborts and `runtime_threads_lifecycle.c`, the native runtime lifecycle test; `host_exit.c` is the C host of `host_exit.goose`, a library build the host starts, ends with `goose_exit` and starts again (the `host_exit` task). Imported helpers live in `threads/spawn/`. |
| `stdlib/` | Standard-library modules. |
| `goose_in_goose/` | A Goose-written compiler used as one multi-file bootstrap regression: build and run three generations, check a C fixed point and repeated self-checks of the stage-2 compiler, and compare JIT/native self-compilation. |
| `audio/` | The `audio` module: the offline PCM mixer advanced by exact frame counts; the rejection of bad rates, PCM, parameters and output; voice and sound capacity and stale handles; and the threading rejection. |
| `gfx/` | The `gfx` graphics module: headless rendering, textures, compute, frames and input, a runtime misuse, shaders from files and from the program; shader and threading rejections (fixtures with `// error:` markers). The programs hold their shaders; the shader files beside them are for the file form of `embed_shader` and `--compile-shader`. |
| `physics/` | The `physics` module: worlds, bodies, every kind of shape and geometry, all joint kinds, queries, events, recording and replay, a runtime misuse, and the threading rejection. |
| `ui/` | The `ui` module: fonts, windows and layout, widgets, popups and menus, text editing, style, drawing and the input queries, charts, rendering and input through headless gfx, whether the keys and the mouse belong to the ui, a runtime misuse, the layer's misuse messages, and the threading rejection. |
| `packages/` | Programs declaring packages from path sources under `pkgs/`, built by `goose build`: pure Goose packages (`pkg_basic`), one with plain C under its sidecar (`pkg_c_lib`), a CMake one (`pkg_cmake_lib`, which `native_toolchain.py` also uses), and programs with C of their own from a sidecar (`pkg_own_c`; `pkg_float_abi`, floating-point arguments on the stack between native C and TinyCC). `pkgs/col` is the package `errors/pkg_collision.goose` imports. |
| `errors/`, `errors_tc/` | Expected parser/resolver and semantic rejections. `errors/ns_alias/` holds modules that the `ns_alias_*` fixtures import, which are not fixtures of their own. |
| `errors_tc/recovery/` | Programs with several errors, which the parser, resolution and the checker continue past (`docs/design/language_server.md` §5 D). Taken in order, each `// error:` marker must be part of the message of the error at the same position in the order the compiler reports them, and there must be no other errors, both in text and under `--diagnostics json`. `imported/` holds a module that `imports.goose` imports, which is not a fixture of its own. |
| `lsp/` | Language-server fixtures driven by `lsp_protocol.py` over the protocol, not compiled as programs. `basics.goose` declares queries and expected answers in `// lsp:` lines and imports `helper.goose`. `complete.goose` ends with `p.` to test completion. `recovery.goose` has errors in two functions; `// lsp: error` lines specify their locations, and queries use the code checked so far. `broken_decls.goose` has errors inside a struct, an enum, and functions, plus an unresolved import. `exemplar.goose` tests queries on uncalled generic functions using exemplar checks (`docs/design/language_server.md` §11). `roots_lib.goose` contains an error and is opened and closed alongside its importers, `roots_app.goose` and `roots_app2.goose`. `source_index.goose` tests globals whose initializers omit defaults or expand a `const for`, a generic function matching a `const for` arm list, and calls containing commas in literals and comments. `two_a.goose` and `two_b.goose` import `two_shared.goose`; only the second instantiates its generic function. `ufcs_ns.goose` makes UFCS calls on a namespaced type from the global namespace, one of which matches no overload. `ns_alias.goose` names a namespace's declarations through an alias (`namespace g = geo;`). `pools.goose` declares a root struct and uses a `slot_pool` and a `slice_pool`, whose generic functions taking the pool first must be offered as members. `encodings.goose` puts names and an error after multibyte characters, for the position-encoding checks. `builtins.goose` checks hover, definition, rename refusal, signature help (including after errors and on optional-array UFCS calls), completions, semantic tokens, and inlay hints on builtin functions and array properties. |
| `expected/` | Shared output and runtime-diagnostic expectations. |
| `run_tests.py` | The Python test runner. |
| `toolchain_selection.py` | Which compiler the runners use (`find_goose` in `scripts/toolchain.py`). An `--exe` path is used as given, made absolute, even when there are other compilers in `build/`. Without `--exe`, the runners use the first of `build/Release/`, `build/RelWithDebInfo/`, `build/` itself (for a single-configuration generator) and `build/Debug/`, so that a routine run uses an optimized compiler and an assertion build has to be chosen with `--exe`. If there is no compiler in any of these, or the `--exe` path does not exist, the run stops rather than using another compiler. A unittest, run by the main runner. |
| `compiler_roots.cpp` | Root-set join laws, feedback on weakening, order-independent equality and the deliberate comparison projections; compiled and run in both native profiles. |
| `compiler_containers.cpp` | The compiler's `small_vector` and `flat_map` against `std::vector` and `std::unordered_map` under random operations, across in-place/heap storage, growth and erasure, and `flat_map`'s reuse of an erased key's value cell; compiled and run in both native profiles. |
| `resource_paths.py` | Unicode source and C output paths, JIT entry-source resource roots, native executable roots with separate and standalone runtimes, relocation, and unchanged working-directory file access. Called by the main runner. |
| `cli_paths.py` | Tests command-line and import paths. `-o` may target a directory that does not yet exist, for generated C or a `goose build` executable. Package sources may be `"."` or `".."`, and an `--include` path may start with a separator. An unresolved import must report the searched locations. Other cases pass a directory as the source or to `embed_file`, and run a compiler without a source tree beside it, which must find the standard library it was configured with and report that `--gen-runtime-header` finds no runtime sources. Called by the main runner. |
| `extern_types.py` | One imported extern interface and C adapter with unused and partially used functions: slice, reference-pointee and return types are available to the header at O0/O2 through native C and TinyCC, with no implementation needed for an unused extern. Called by the main runner. |
| `extern_dylib.py` | An extern block bound from a shared library that the test builds. Every parameter shape goes through the runtime's binding, with the library opened by a spelling relative to the resource directory and by a bare name on the loader's path, both under the JIT (with no C toolchain available) and in a built program. The generated C is the same across compiles and binds only the members that are called. A missing library or symbol is a runtime error naming the spelling tried, and unused members need neither. A package declaring both kinds of extern builds its native part only for a program that calls its static one. The sidecar's `dylibs` lists map a name to the spelling each platform opens, with the program's mapping taking precedence over a package's, and a malformed entry or a name that no extern block declares is refused. Called by the main runner. |
| `runtime_cache.py`, `runtime_cache_cc.c` | Concurrent first builds share one completed runtime object; a failed compile cannot poison the cache, retry and reuse work, and dry runs leave the cache untouched. A controlled C compiler exercises both driver flag styles in debug and release configurations. Called by the main runner. |
| `native_toolchain.py` | A CMake interface package, runtime and program use one toolchain. Cache paths with and without spaces also exercise response-file arguments, using MinGW GCC on Windows when available. Called by the main runner. |
| `native_cache.py` | When several programs that use one package with C are built for the first time at once, that C is compiled only once. The other builds wait on the lock of the package's build directory and link the objects the first build made; the controlled C compiler of `runtime_cache_cc.c` checks that those objects are complete. A warm build compiles nothing. Both driver flag styles are tested. Called by the main runner. |
| `native_rebuild.py` | Tests when native code is rebuilt. Editing a program's C triggers rebuilding for `goose build` and `goose run`; naming the program by another path does not. Adding an extern fn without changing C rebuilds the JIT library. Other cases cover two C files with the same name in different directories, `--debug` and release builds side by side, and extern fns omitted from a library's symbol table. CMake tests cover reconfiguration after `cmake_options` changes, an undefined `cmake_target` reported during configuration, and a C++ target. Generated CMake files must keep their timestamps when unchanged, and a program's own CMake target must work regardless of how the program is named. Called by the main runner. |
| `native_builder.py` | C compiled on its own appends to a Goose builder: a `u8[>..]&` parameter arrives as `goose.h`'s `gs_rref`, and `gs_bld_append` adds bytes to it, from a program's sidecar C and from a CMake package's target, built by `goose build` and run in-process by `goose run`. Called by the main runner. |
| `runtime_io.py` | A program built by `goose build`, and run by `goose run` where the JIT runs, reads piped stdin: `read_stdin` gets every byte, a `\r\n` and a Ctrl-Z among them, which Windows' text mode would translate and stop at, and `read_line` into a builder already ending in a `\r` keeps that `\r`, and returns a line holding a NUL byte and a 70,000-byte line whole. `read_stdin(out, max)` appends at most `max` bytes a call, across its 64 KB buffer too, and reads nothing for a `max` of 0. On POSIX, `write_file_atomic` over a file keeps its permissions. Called by the main runner. |
| `commit_limit.py` | Windows only: a program running in a job object that limits its processes to committing 100 MB grows a data stack past that limit. The error must say that it is out of memory committing a data stack, not that the stack overran its reservation. Called by the main runner. |
| `huge_pages.py` | Linux only: the first 2 MB of each data stack region is marked for no transparent huge pages (`nh` in `/proc/<pid>/smaps`), so that a stack holding a few bytes commits a page rather than a huge one. Called by the main runner. |
| `exit_race.py` | The main program and eight workers write to stderr and call `exit(7)` at once, with the output redirected. Each of 20 runs of the program built by `goose build` must end with that exit code, even though on Windows two exits running the C library's teardown at the same time can crash it. Called by the main runner. |

Positive fixtures are discovered one level below `test/`; nested import helpers
run through their entry programs. `goose_in_goose/` is handled separately as one
bootstrap program, rather than discovering its modules as standalone fixtures.
Keep fixture stems unique across categories,
since expectations and generated build artifacts use those names. The runner
rejects duplicate names.

## Configurations and backends

| Configuration | Purpose |
|---|---|
| Debug Goose compiler; Goose `-O0` / native C `-O0` versus Goose `-O2` / native C `-O2` | Compare actual unoptimized and optimized executables, including native optimizer effects; check output against the existing fixtures. |
| Goose `-O2`, native C `-O2`, `GS_DEBUG=1`, selected fixtures | Exercise checked arithmetic/conversions and critical runtime paths with optimization enabled. Selection is `codegen_exec.goose` plus files with `runtime-debug` on their first line. |
| Additional Clang C build of `codegen_exec.goose`, native `-O1`, release/debug runtime; Clang builds of `simd_versions.goose`, `stdlib_base64.goose` and `simd_mul_add.goose`, native `-O2`, with `GS_SIMD=2`, `1` and `0`; Clang builds of `vec_elemwise.goose` with `GS_VEC=1` and `0` | Keep a second C-front-end check on the central codegen coverage file without repeating the whole suite for every backend. The `simd` functions' versions (spec §7.12) exist only where clang builds for x86-64: their C must contain every version, and at each level the C may be built for, the program must print what the baseline prints. `mul_add` is the exception. Run with `modes`, `simd_mul_add` reports the rounding of each kind of call: a plain function (once on arm64, twice on x86-64), and in a `simd` function a direct call, an `inline fn` helper, a plain helper and a function value. A direct call and a function value round once in the AVX2 and AVX-512 versions on a CPU with AVX2 and FMA; the helpers do too where Goose inlines them, and at Goose `-O0`, which inlines nothing, they round as the plain function does. The C is generated at both levels. The runner asks the operating system whether the CPU has them, and accepts either rounding where it can't ask. |
| Goose `-O0` and `-O2` through the in-process TinyCC backend, plus `GS_DEBUG=1` on the same selected fixtures, over every test and every sample | Check the generated C against a third, very different C implementation, and check that a program behaves the same whichever backend builds it. |
| One Linux Clang ASan/UBSan job | Instrument the C++ compiler, generated C, selected debug-runtime cases, all samples and the direct runtime tests (`runtime_threads_lifecycle.c`, `runtime_trim_memory.c`). |
| Goose-in-Goose bootstrap, both profiles | Build stage 1 with the real compiler, stage 2 with stage 1, and stage 3 with stage 2. Build all three executables, compare stage-2/stage-3 C, and run two self-checks in stage 2 while stage 3 is emitted and built (the fixed point makes stage 2 the same compiler as stage 3). The baseline profile requires the same self-compiled C across host/native O0 and O2 and across JIT/native execution; the sanitize profile instruments every native stage. |

The debug and dump runs compile generated C directly. For fixtures in
`test/async_io/`, the runner supplies the bundled I/O archive and the
link response file for the selected C compiler. This preserves the test
profile's optimization, debug defines and sanitizer flags. See the separate
target and link flags in [LLVM 20.1.8's runtime tests](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/compiler-rt/test/asan/lit.cfg.py).
Use `dump-runtime` only for dumps that are valid standalone inputs.
An expanded dump of an async program lacks the original standard library
import identity required by `task`. Use the ordinary roundtrip check and
`runtime-debug` for those programs.

Run just the bootstrap with
`python test/run_tests.py --goose-in-goose-only --exe <goose> --cc native`.
The usual `--profile`, `--no-jit`, and `--nocgen` options apply. With no native
C compiler, it still checks the source and, when available, self-compiles through
the JIT, but reports the native chain as skipped. Sources and the exact stage
contract are in [goose_in_goose/README.md](../test/goose_in_goose/README.md);
artifacts and logs go in `build/gen/<profile>/goose_in_goose/O<level>/`.

The sanitizer job builds Goose with
`-O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=all`,
then runs `python test/run_tests.py --exe <instrumented-goose> --profile sanitize --cc clang`.
Generated C uses native `-O1`, with UBSan's alignment check included for packed
accesses as well as for the C++ compiler. ASan observes C allocations, but does not
know logical object boundaries inside Goose's custom virtual-memory arenas.

Generated C is built as `goose -o` writes it, against the separate runtime
(`docs/implementation.md` §7). `GooseRuntime` (`scripts/toolchain.py`) has
the compiler under test write the runtime's C (`--emit-runtime`) once per
run. It compiles that C once per toolchain configuration (compiler,
optimization level, defines and extra flags, so the sanitize profile's
runtime is instrumented as well) into `build/gen/runtime/`, or for the
samples into their own directory. `CC.compile(..., runtime=...)` then links
that object with each program built this way. Stages 2 and 3 of the
bootstrap contain their own runtime and link none. Every TinyCC run compiles
the single-unit form, which `--standalone` writes; the benchmarks build that
form too.

Run `python3 -I test/thread_diagnostics.py --exe build/bit` to check thread
parameters and queue operations in CLI text, JSON and standalone LSP diagnostics.
The test compares field locations across files and UTF-8 and UTF-16 positions,
then runs the [logstore query fixture](../test/runtime/fixtures/logstore_query.goose)
on JIT and native at `-O0` and `-O2`, including the byte limit and overflow.
The workpool cases check the call in the generic package and the nested
declarations in its caller. To test an unpacked candidate independently of
the checkout's examples, set `PKG` to the extracted directory and run

```sh
python3 -I test/thread_diagnostics.py --exe "$PKG/bit" --examples "$PKG/examples"
python3 test/release_retries.py --exe "$PKG/bit"
python3 test/release_rollback.py
```

The first command checks 29 rejections and two clean edits. The staging
test repeats the check without a source examples directory and rejects
each missing module even with the complete checkout available. The rollback
test exercises the release arguments, historical digest checks and missing
or stale archive members.

Run `bit test --project examples/workpool/bit.project
--locked --offline` for snapshot isolation, backpressure and late replies.
The restart fixture covers both a failure before dequeue and a reply
published just before exit. On macOS and Linux,
`python3 -I bench/workpool/check_messages.py` checks interrupted subprocesses,
lock changes, invalid samples and inconsistent layouts without timing thresholds.
`python3 -I bench/workpool/messages.py --exe build/bit --verify`
compares three representations of the same decoded user update in a temporary
copy of the locked service. Only the native `-O2` runs contribute measurements.
See [coverage and limits](design/sunbit-thread-diagnostics.md#工作池消息测量).

The direct `test/threads/runtime_threads_lifecycle.c` regression checks allocations,
mappings and Windows handles across worker churn, including unjoined workers,
concurrent/repeated waits, children outliving their parents and contained
workers that abort; and that `gs_rt_stop` ends the main program with every
allocation and mapping released and the fault handling restored, after
which a program starts and ends again. The `host_exit` task builds
`test/threads/host_exit.goose` for its C host, `host_exit.c`, which starts,
uses and ends the program three times over, each round over fresh globals
and queues. Separate runs check two runtime errors. The `live` run ends
the program while a worker is still running. The `wrong-thread` run calls
an export from a host-created thread after `goose_init` has returned.
The latter checks thread affinity independently of the reentry diagnostics
in `export_callback` and `export_from_worker`.

Run `python3 test/safety_boundaries.py --exe build/bit` for the
[binding examples](design/sunbit-safety-boundaries.md). This requires a
native C compiler. The driver builds the callback library in a temporary
directory and checks both JIT and native builds at `-O0` and `-O2`. The
two cycles in each process check registration failure, copies across
updates, cancellation during a callback, draining before release and
rejection of the old ticket after a new registration.

The direct `test/runtime/runtime_trim_memory.c` test
checks that releasing unused data-stack memory decommits the pages on
Windows and drops them from the resident set on Linux and macOS, while
keeping live partial pages and other stacks. It also checks that discarded
pages are zeroed, that Windows growth recommits through the fault handler
behind a commit mark that each trim moves, and that macOS growth needs no
runtime-handled faults, before or after a trim. Both run in both
profiles. The normal suite also checks
user-visible worker error diagnostics.

The `gfx/` tests exercise the gfx package (https://github.com/aardappel/goose_gfx,
its `docs/gfx.md`). They always parse, typecheck and generate C. When the
compiler includes the gfx layer (configured with the package,
`GOOSE_BUILTIN_LIBS`), `goose build` links the tests against it and they run
at -O0 and -O2 and through TinyCC. They render headless into textures and
read back only pixel-aligned results, so their output is the same on every
backend and GPU. A machine with no GPU device (where the program prints
`gfx: no GPU device`) reports them as skipped, as does a compiler without
the layer. Linux CI runs them on Mesa's lavapipe. The runners set
`GOOSE_GFX_HEADLESS=1`, so no test or sample opens a window. The hidden
`--compile-shader` flag is tested on `gfx/probe.frag` and
`gfx/probe_badset.frag` in every compiler, with or without the layer
([Additional compiler checks](#additional-compiler-checks)).

The `physics/` tests exercise the physics package
(https://github.com/aardappel/goose_physics) in the same way. They always
generate C. When the compiler was configured with the package
(`GOOSE_BUILTIN_LIBS`), `goose build` links them and they run at -O0 and
-O2 and through TinyCC. Box3D is deterministic across platforms and worker
counts, so the tests print rounded physics results and compare them exactly.
Together they call every function of the layer.

The `ui/` tests exercise the ui module of the gfx package (its `docs/ui.md`)
in the same way. `goose build` links the ui layer, and for the test that
renders through gfx, the gfx layer too. A test needs the layers of its own
category and of every module it imports, and is skipped where one of them is
not built into the compiler. The tests drive a context with their own input
and print what comes back and what was drawn; `ui_render` draws through
headless gfx and reads back pixels only where the ui drew solid color.
Together they call every function of the layer.

Each package's own `test/api_check.py` compares the functions, structs, and
constants in its modules with their C headers. This catches
interface mismatches that can compile successfully on both sides. It also
rejects a struct the layer passes by value that TinyCC would pass differently
from the C compilers on System V x86-64: a struct of at most 16 bytes that
has a misaligned field, or that has only floats in one eightbyte and
integers in the other.

The gfx package's own `test/window/run_window_test.py` (in
https://github.com/aardappel/goose_gfx) is run by hand, on a machine with a
display and a GPU. It uses the `scripts/toolchain.py` of a Goose checkout
(the sibling `goose` directory, or whatever `GOOSE_REPO` names). It runs the
showcase `gfx_showcase.goose` with a window, both in-process and built by
every C toolchain found, on each GPU driver of the platform. It checks what
the program reports about its own readbacks, and decodes the screenshots the
program saves (under the package's `build/gfx-window/`) to check them for
detail and compare them across runs.

The native sanitizer profile exercises generated C. A separate check runs
TinyCC programs inside the instrumented host. An explicit `no-jit` marker on
a fixture's first line skips its in-process run. Worker and typed queue
fixtures run against both backends. Prefer portable assertions to skipping a backend;
the math tests allow small rounding differences in transcendental results.
See `docs/design/jit_backend.md` for the backend's remaining limitations and
possible solutions.

### Checking threaded JIT host cleanup

From the repository root on Linux, use Clang, CMake 3.27 or newer, Python 3 and `nm`.

```sh
CC=clang CXX=clang++ cmake -S . -B build-sanitize -DCMAKE_BUILD_TYPE=Debug -DSUNBIT_SANITIZE_HOST=ON
cmake --build build-sanitize --target bit --parallel 2
python3 test/jit_host_sanitize.py --exe build-sanitize/bit --cc clang
```

The test checks the driver and runtime object files separately for ASan and
UBSan references. For a different CMake layout, use `--objects-dir` with
the directory containing the target's `main.cpp.o` and `jit_runtime.c.o`.
The test enables leak detection for runs that return to the host, including
contained worker aborts and messages left in a queue after the last join.
A separate process runs each fixture. With live workers it checks bounded
termination and the expected exit code. A sanitizer report fails the test
even when the guest is expected to abort. For instrumented guest memory
accesses, run the native sanitizer profile described above.

## Expected output and diagnostics

An explicitly requested compiler must exist; CI does not silently skip it.
Every runnable fixture requires an `expected/<name>.out`, including an empty
file when the program should be silent. Expected aborts additionally require
`.aborts` and a nonempty `.stderr` containing the expected runtime diagnostic
substrings. Sanitizer reports fail even when a program was expected to abort.
Resource-bound fixtures can set a limit in their first line, such as
`// runtime-define: GS_MAX_STACKS=1`. The runner passes it as a `-D` to
every compile: the compiler checks `GS_MAX_STACKS` against the program's
static stack count, and the generated C takes care of the rest. Fixtures
that use this:

* `append_destination_storage.goose` detects temporary result stacks that
  output-only comparisons would miss.
* `cycle_scratch_locals.goose` shows that a recursion's scratch locals use
  the same few stacks at every level.
* `discarded_resizable_results.goose` shrinks each stack's reservation
  (`GS_STACK_RESERVE`) so that its loops overflow a stack unless every
  discarded result is released. `guard_flat_storage.goose` does the same for
  what a guard's condition, its else and the rest of its block use on the
  data stacks (the rest of the block is emitted without braces of its own).
  `continue_restores.goose` and `large_fixed_exits.goose` do the same for
  the watermarks that a `continue`, a `break` and a `return ... from`
  restore.
* `thread_cap.goose` shrinks the address space budget (`GS_STACK_BUDGET`)
  so that `hardware_threads()` reports its minimum of one wherever it runs.
* `stack_stats.goose` has its program report its stack use
  (`GS_STACK_STATS`), which is checked through
  `expected/stack_stats.stderr`.

`cycle_static_stacks.goose` runs the shapes that a call into a recursive
cycle allows (§7.8); the `errors_tc/cycle_temporary_*`,
`cycle_construction_*` and `cycle_result_*` fixtures are the rejected
shapes. Codegen fails with an internal error if any program holds a data
stack across such a call. The runner also checks the shape, but not the
counts, of the `--stacks` report of `thread_cap.goose` and
`cycle_scratch_locals.goose`. For `thread_spawn_discarded.goose`, whose
worker holds no regions, it checks that the report gives no thread cap. A
fixture expecting a debug-only abort sets `GS_DEBUG=1` the same way, which
makes every run of it a debug build: `cast_abort_location.goose` and
`overflow_abort_location.goose` check the location that a failing check
reports, and `thread_contained.goose` checks that the debug checks end only
the contained worker.

Parser/resolver errors live in `test/errors/`; semantic errors live in
`test/errors_tc/` and must get past parsing and resolution (`parsed ok`)
before they fail. Each source declares one or
more `// error: <diagnostic substring>` lines. The compiler must exit with 1,
and every marker must occur in one of these: diagnostic headers,
`in const for` expansion context lines, the instantiation chain's `in fn`
lines (without their ` instantiated from <path>:<line>` part), or the
reasons on overload candidates' lines. Echoed source does not count. The
compiler continues past the errors it can recover from, so a fixture may
print more errors than it declares; `test/errors_tc/recovery/` holds the
fixtures that declare all of their errors, in order (see the table above).
In a marker, use the specific rejection reason and relevant types/roots;
omit source paths, line numbers and specification section numbers.
`errors_tc/function_value_chain.goose` names a block's file, line and column
on purpose, because what it checks is how the chain names a block. These
inline assertions replace the old compiler-error `.stderr` files.

A fixture declares the warnings its `--check` prints in the same way, with
one `// warning: <message substring>` line per warning; a positive fixture
that declares none must print none. Markers and warning lines are paired one
to one, and each marker must be part of the message of a different warning
line. So a warning printed twice fails the fixture, just as a missing or an
undeclared warning does (a warning is printed once for its node as written
in the source, `docs/implementation.md` §3.12). Two `&`s on one line that
produce the same warning print two identical lines and need two markers, as
`r6` in `branch_reference_copies.goose` does. The order of the markers does
not matter. Without line numbers, a marker could not say where a warning is,
and warnings print in the order in which checking reaches their nodes: a
callee's body at its first call, a loop's or a construct's once its checks
settle, and redundant casts by line after the whole program. A change to the
checker may rearrange that order without changing what a program is told.
The warnings of a rejection test are checked only if it declares some:
checking stops at its error, so which warnings are printed first depends on
how far checking got. For example, `cycle_local_store.goose` warns about its
recursive call's `&local` before the error that the call reveals, at the
store on the line above.

### Known fixture failures

Keep the intended result in the usual place (`// error:` for a rejection,
`test/expected/<name>.out` for program output). A temporary first-line marker
records the current compiler behavior.

| First line | Outcome counted as an expected failure |
| --- | --- |
| `// xfail: accepts-invalid` | An `errors_tc/` fixture parses and typechecks successfully. |
| `// xfail: typecheck <diagnostic>` | A positive fixture roundtrips, then the typechecker emits one error starting with this text. |
| `// xfail: codegen <diagnostic>` | A positive fixture typechecks, then emitting C reports the specified codegen diagnostic at both -O0 and -O2. |
| `// xfail: stdout-O<levels> <line>` | The program exits successfully and prints this single line at each listed level, for example `stdout-O1,O2`. A listed level is run even where the profile leaves it out. Its other tested levels use the ordinary expected output. |

Use a diagnostic prefix long enough to identify the bug. Compile-time probes stop
at the affected phase. A different failure still fails the suite. When the phase
succeeds as intended, the runner reports `XPASS` and fails the build. Remove the
marker with the compiler fix to run the fixture normally. Each section counts
expected failures (`XFAIL`) separately. Use `-v` to list them individually.

## Additional compiler checks

The POSIX sleep test measures elapsed time independently of the signal rate.
Every sleep must last at least 300 ms. A busy runner can take up to four
such intervals to deliver 20 signals per backend. A short sleep fails
immediately, even if enough signals arrived. See the timing and interruption
tests in [Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/time/sleep_test.go)
and [CPython 3.14.0](https://github.com/python/cpython/blob/v3.14.0/Lib/test/test_eintr.py).

The runner checks more than exit status and runtime output:

| Check | Contract |
|---|---|
| `lexer_tokens.goose` | Exact token stream, including keyword classification, decoded literals and longest-match punctuation. |
| Every positive Goose fixture | Successful parse, successful initial dump, identical dump/reparse/dump, and typechecking with exactly the warnings it declares, unless its first line contains `parse-only`. Parsing also resolves type names; dumping alone does not. |
| First-line `dump-runtime` | Compile and execute the dumped source against the original output. `control_expression_dump.goose` uses this to check grouping semantics, which a stable dump alone cannot establish. |
| Every fixture with `// bce:elide` or `// bce:keep` | Run `-O1 --check --bce-test`, including expected-abort regressions. Native/JIT O0 and O2 runs independently check behavior. |
| `gfx_err_shader_syntax.goose`, `gfx_err_shader_part.goose` | Besides their markers, the error is reported at the program's line holding the offending GLSL. |
| `gfx/probe.frag`, `gfx/probe_badset.frag` | `goose --compile-shader`, the shader compiler that every compiler has, with or without the gfx layer. `probe.frag` compiles, including its `#include` of `probe_common.glsl`, and reports its one sampler and its 32-byte uniform block. `probe_badset.frag`, which has a sampler outside the set that SDL_GPU gives a fragment shader's textures, is rejected with the rule it broke. |
| Generated `call_chain.goose`, `call_chain_too_deep.goose` (`build/gen/<profile>/`) | A compile-time call path through 2000 distinct functions passes the check at `-O0` and runs through TinyCC. At `-O2`, where the inliner may fold its single-use functions into one body only 64 C blocks deep at a time, it builds with the native C compiler and runs (`docs/implementation.md` §4). A path through 6000 functions, each calling the next from 32 blocks deep, is rejected as too deep for the compiler's stack instead of overflowing it (§3.1). |
| Generated `guard_runs.goose` (`build/gen/<profile>/`) | 300 guards in a row, in a function's body and in a loop's body, build with the native C compiler and run at `-O0` and `-O2`: the rest of the block after a guard whose else leaves the block opens no C block (`docs/implementation.md` §6.2). This matters because MSVC stops at 128 nesting levels and clang at 256. A chain of 200 single-use functions, each calling the next behind four guards, folds at `-O2` into bodies 64 blocks deep, which would nest past both limits if the inliner's count left out blocks codegen opens (§4). |
| `loop_shapes.goose` at O1 | Read the generated C: every `shape_` function has the restated loop it is named for, marked by codegen's `/* loop shape: ... */` comment, and no `keep_` function has one (`docs/implementation.md` §6.12). Its runs check that each restated loop computes what a reference loop does. |
| `member_parameters.goose` at O1 | Read the generated C: `walk`, which takes two slices and a `T[>..]&`, has each as two scalar C parameters (data pointer and count, header pointer and stack; spec C.3, `ParamFields`). Its runs pass slices, builders and pool references through calls, a recursion, a case-function dispatch, nested functions' free variables, a `simd` function, a `format` overload and an exported wrapper. |
| `member_stores.goose` at O1 | Read the generated C: `store_links` stores to fields reached through references that cannot be rebound, with no index on the way, as C member stores rather than through a pointer taken first (`StableDest`). Its runs check the stores, and check that when the right side rebinds the reference, the store still goes to the destination named before the right side ran (`evaluation_order.goose` has a right side writing the destination itself). |
| `merged_specs.goose` at O0 | Read `--specs` and the generated C: each function but `main` and `triple` is specialized twice, for a slice rooted at a global and at a local, and has one C function (`docs/implementation.md` §6.15): a plain function calling `triple`, which is specialized once, two calling each other, a long-distance return target, a target inside another that passes the outer one's returns on, a `simd` function and an element-run twin; `mapped`, given two blocks whose C differs in a constant, keeps two, and `ignore` and `discard`, two functions whose C is the same (which it checks), keep one each. Three targets are caught, every number thrown is one of theirs, and only their channels are declared. Its runs check that the redirected calls and the renumbered returns land where they did. |
| `optimize.goose` at O0/O1/O2 | Inspect named tail-recursion bodies in `--specs`: supported integer accumulator and plain recursion become loops, including a list walk that hands on a node read through its parameter. Modulo, floating-point reassociation, nonlocal-return frames, returns inside nested loops and a reference to a local passed down keep their self calls. Mixed operators retain the ineligible call. Leading locals prevent base-case inlining from consuming these cases first. The `gb_` functions count the copies of their first statement: guarded base-case inlining copies the body once per self-call site where the test compares unassigned parameters, including self-calls written with UFCS, but not where the test reads a global or a node, does arithmetic, or reads an assigned parameter. A u64 above i64.max that the optimizer creates (here, the starting accumulator of a fold and of `tre_and`) dumps as that unsigned value. |
| `optimize.goose` at O1, its C | `il_pair`, an `inline fn` returning two values, stays a call in Goose but is declared `GS_INLINE` in the C, for the C compiler to inline (spec §7.13). `il_plain`, a copy of `il_big` without the keyword, is not. |
| `docs/reference.md` | Every ```` ```goose ```` block of the language reference compiles (as written, or wrapped in a `main`), a block marked `// error` fails, no block warns, and where the JIT runs, each complete program prints what the block after it shows. `scripts/check_doc_examples.py` does the work in a process of its own, as the samples' runner does, writing the blocks under `build/gen/<profile>/doc_examples/`; its docstring has the markers a document uses for a block that is only a fragment or is compiled without being run. Run it by hand on any document: `python scripts/check_doc_examples.py docs/reference.md --run -v`. |
| The command line (`driver_verbs` in `run_tests.py`) | The verbs against the flags they stand for: `goose run` (where the JIT runs) prints what the program does, `goose check` only checks it, and `goose run -o` is refused; `goose version` and `goose --version` print the compiler's version and the runtime's 12 hex digits; a word that is not a command, an option or a file is an unknown command, named with the command it is close to; `--color always` and `CLICOLOR_FORCE` color an error and its caret, and output that is not a terminal, or `NO_COLOR`, has none; `goose check` prints nothing on success, and with `--stats` its `typechecked ok` line; every shell's completion script names the commands and their options, bash's (where there is bash) completes a command, an option and a `.goose` file, and zsh's parses (where there is zsh); `goose help --man` holds every command's help, and groff (where there is one) reads it without a warning; a `--stack-reserve` under 64 KB is refused. For the help: `goose --help` names the commands but not the hidden flags; together, `goose <command> --help` for run, build, check, fetch, format, toolchain, version, lsp and completion, `goose help c` and `goose help internals` cover the shared options in `src/main.cpp` except the hidden shader ones. The suite checks project options on `bit`, including `--recover` on `bit lock`, and verifies that the file-only driver omits them; `goose help build` names `--dry-run`; an unknown topic is refused; and no file, or `goose build` with none, prints the usage. `goose toolchain --json` finds a C compiler wherever the runner found one, escapes a tab in `GOOSE_HOME`, and does not mistake a directory named `git` on PATH for git; with no C compiler anywhere, `goose toolchain` names every one it looked for; and `goose build --cc` naming a file that is not a program says why it cannot start it. Where there is a C compiler, `goose build` builds an executable that runs, and `--dry-run` prints what it would run without building one. |
| `doc_comments.py` | `goose --dump-docs` prints the documentation comments of a program's declarations, fields and variants: the run of `//` lines directly above each one, without its indentation. A blank line, a block comment or any token ends a run, a comment after code does not start one, and a banner followed by a blank line belongs to nothing. The program still checks and roundtrips. |
| `format.py` | `goose format`: each golden case, formatted through standard input, prints the layout it expects and is a fixed point. The cases cover the spaces the parser's token roles decide (unary against binary operators, generic lists against comparisons, type suffixes, `as!`, `[>..<]`, ranges), trailing commas added where a list's closing bracket starts a line and not after an initializer list's `..`, an array's fill form, parentheses or a last match arm ending in `return` or a bare `break`, a run of declarations lined up in columns, indentation (tabs, continuations keeping their offset from the line they continue and going no further left than it, so that a chain broken after its operators stays lined up under its first operand, bracket-aligned lines moving with their bracket, the body of a wrapped header or condition, `})`), blank lines, `\r\n` and a byte order mark, trailing comments moved with their line and aligned runs kept aligned, block comments and a multi-line string moved with their line, and a table of statements after semicolons kept. The command line: a file rewritten in place, a formatted one left with its modification time, `--check` listing what is not formatted (exit 1) and writing nothing, the directory walk (`.goose` files, sorted, no dot-directories or build trees unless named), a file that does not parse left as it is while the others are formatted (exit 2, which wins over `--check`'s 1), a read-only file refused, standard input with no files or `-`, wrong arguments, `--verify` and the help. A file's documentation comments come through as `--dump-docs` printed them. A second task, `format_sweep`, runs `goose format --verify` over `samples/`, `stdlib/`, `bench/` and `test/`: every file must format, pass the formatter's own checks (the same tokens and comments, a comma added only before a closing bracket, a parse to the same dump and documentation) and come out the same when formatted again; the only files skipped as not parsing must be under `errors/` or `errors_tc/`, or be the four fixtures broken on purpose. |
| `main_stack.py` | Linux-only: a recursion whose frames are about 4 KB, 3000 deep (about 12 MB for built code; TinyCC uses about 8 KB per frame under `goose run`, about 24 MB): more than the 8 MB soft stack a Linux process often starts with, and less than the 64 MB the executable is given. The array is read after the recursive call, so the call stays a call. The runner lowers the soft `RLIMIT_STACK` to 8 MB for the run and leaves the hard limit, then runs it with `goose run` and, where there is a C compiler, as a built executable. Called by the main runner. |
| `lsp_protocol.py` | Drives `goose lsp` over its protocol to check editor queries, diagnostics, edits, error recovery, root changes, and queries spanning multiple programs. See [Language server protocol checks](#language-server-protocol-checks) below. Before the first client's shutdown, `textDocument/formatting` of an unsaved document with `\r\n` line breaks returns edits that turn its text into what `goose format -` prints and touch only the lines that change; a formatted document gets no edits, and one that does not parse, or one not open, null. An unsaved document with a lone surrogate followed by an escaped non-ASCII character gets its diagnostic at the UTF-16 column after both. |
| `packages_git.py` | Besides the fetches, `goose check --offline` rejects a package not in the cache at its import, naming `goose fetch`, without fetching, and accepts it once fetched. |
| `copy_elision.py` | Programs generated from fixed seeds, built from calls that take and return a fixed struct over 256 bytes (`PtrAbi`): a variable both an argument and the destination, written by a later argument, a function value or a reference during the call, handed on to a `var` parameter directly, through a parameter or through dispatch, a global or a variable at its only use, in loops and not, to callees kept as calls (`recursive`) and callees the inliner takes. Each prints the same at `-O0` and `-O2`, with the copies the code generator leaves out and with `--no-copy-elision`, which makes them all; built where there is a C compiler, else run by the JIT. `python test/copy_elision.py --seeds 0-499` runs a wider sweep and keeps the sources of programs that disagree; `--print SEED` prints one. |
| `diagnostics_json.py` | `goose check --diagnostics json` prints an array with one object per error or warning, whose `text` is what text mode prints on stderr; the progress lines go to stderr instead of stdout. A lexer error is placed at its caret's column, one byte wide, and the errors after a `"""` string that the lexer rejected are placed at their own lines. A typecheck error's range covers the node it is reported at, and its instantiation chain's entries are placed at the calls they name. A warning has a range too. The text of a typecheck error and of a warning shows the source line with a `^~~` under that range. An import error covers the whole import. A `checkfree` function's kept checks are reported as several errors at once. An error with no place in the program has only its text. |

### Conditions an optimization relies on

Where the compiler leaves something out because nothing can tell -- a copy,
a check, a store -- each condition it checks for that should make a test
fail when it is left out. Before sending such a change, drop each condition
in turn (one line each), rebuild, and run the fixtures it concerns; a
condition no test then notices needs a case, and a case that turns out to
take another path than the one it was written for (another condition
deciding first) is not one. The comment at the condition names the case
that covers it, or says why none does: for the copies a fixed struct over
256 bytes takes, see `CodeGen::StableArg`, `MovableArg`, `ParamUnwritten`
and their neighbors in `codegen_calls.h`, with
`codegen/copy_elision_guards.goose` and `copy_elision.py` above. A
condition whose loss only makes the optimization apply less often costs a
copy or a check, not a wrong value; only a check of the generated C, such
as `last_use_moves`, notices it.

### Language server protocol checks

`lsp_protocol.py` first runs `--probe`. A client in the runner then initializes
the server with `test/lsp/basics.goose` as its entry file and the VS Code
extension's commands. It opens the file, waits for diagnostics (there should be
none), and sends the queries specified by its `// lsp:` lines. These check:

* Hover text; definitions at a position, in a file, or absent; document symbols;
  and signature help with the active parameter.
* Semantic token types at a position, including positions with no token; reference
  counts; and renames that either make the expected number of edits or are refused.
  Each rename edit must change only the name's leaf.
* Inlay hint text, position, and count per line. Defaults inserted by the checker
  must produce no hints. Folding ranges must cover the expected lines, and
  selection-range chains must contain the requested range and be nested.
* Code-lens positions and titles. An instantiation lens must have a count matching
  its data lines and the command that lists them. A "Run" lens must carry the
  file's URI; "not instantiated" must be a title alone.
* Completion labels that must be present or absent, and text an item's detail
  must hold. `complete.goose` ends with `p.`, as source often does when an
  editor requests completion.
* Incoming and outgoing calls, including the function at the other end and the
  call lines. Uncalled functions must have no call results, and names that are
  not functions must have no call item.
* A workspace symbol from the imported `helper.goose`.

The test also checks that analysis asks the client to refresh code lenses,
semantic tokens, and inlay hints. It then checks the following changes and
additional roots in order:

1. A burst of edits introduces an error and removes it. Diagnostics must reflect
   the latest text, and a change must cancel an interrupted analysis. The test then
   inserts a line at the top and immediately requests a hover at the shifted
   position. The answer must use the new text. An incremental edit (a range plus
   its fragment, as a client with incremental sync sends) inserts a comment line
   above the file: the hint below it must stand, shifted down a line.
2. `recovery.goose` and `broken_decls.goose` are opened as separate roots. Every
   error must be published, and queries must still receive answers. Document
   symbols requested immediately after opening `recovery.goose` must come from its
   analysis, rather than return an empty result.
3. `source_index.goose` checks that global initializers are indexed as written,
   even though the checker rewrites them in place. Bindings in `const for` arms
   must resolve, and signature help must ignore commas in literals and comments.
   `ufcs_ns.goose` checks that signature help, and hover and definitions on a
   resolved call and on one that matches no overload, find a UFCS call's
   functions in the namespace of its receiver's type, not the global ones.
   `ns_alias.goose` checks that hover, definition, references and rename on a
   name spelled through a namespace alias (`g::norm` for `geo::norm`) find
   its declaration and edit only its leaf, and that completion after `g::`
   offers the aliased namespace's names.
4. `errors_tc/recovery/inside_braces.goose` checks errors inside struct-literal and
   match braces. They must appear at their source locations, with no extra errors.
5. `exemplar.goose` and `errors_tc/recovery/exemplar_unchecked.goose` check queries
   on uncalled generic functions through their exemplars. In the second file,
   those bodies must produce no diagnostics even though no binding could make them
   correct. Its only error is in main, as reported by `goose check`.
6. Roots are opened, closed, and edited. After a request runs the due analyses,
   the test checks the last diagnostics published for each file. It opens
   `roots_lib.goose`, which contains an error, alone and then alongside its
   importer `roots_app.goose`. Closing that importer must leave hover and document
   symbols available again. Next it opens both `roots_app.goose` and
   `roots_app2.goose` as importers, then edits the first to stop importing the
   library. The library's error must appear at every step, only once when both
   roots import it. Separately, `helper.goose` stays open while `basics.goose`
   closes and ceases to be an entry file. The helper's hover must then use its own
   root analysis.

The first server shuts down cleanly. A second client starts with `two_a.goose`
and `two_b.goose` as entry files. It renames a function in their shared import,
`two_shared.goose`, then requests references and incoming calls. Results must
include both programs, with each location listed once. They must also include
callers of a function reached only by the second program's instantiation of a
generic function. Reusing the name of a local in another function in that
shared module must still fail. The second server then shuts down.

The [local rename checks](design/language_server.md#local-rename-safety)
use an unsaved document in UTF-8 and UTF-16. The client applies exactly
two edits for each of a parameter and a local variable, compares the full
text including the untouched function and namespace alias, and verifies
that the server left the disk file alone. It also checks `yield` in an
ordinary async function and `from` in plain and parenthesized returns.
The original and all edited programs must pass `check` and print `32`
under `run`. Refusal cases cover ambiguous long-distance returns,
capture, shadowing, implicit block parameters, compile-time bindings,
an imported array length, an async keyword and incomplete analyses.

One client per offer of `general.positionEncodings` (none, `utf-16`,
`utf-32`, `utf-8` first, `utf-8` last) opens `encodings.goose`, whose names
follow é, ∑ and 🦆. The initialize result must name `utf-8` exactly when it was
offered, and `utf-16` otherwise. In that encoding, the error at `missing`, the
definition, hover and references of `total`, and its semantic token must all be
at the columns the checks compute from the text. Under UTF-8, a hover at a byte
inside 🦆 must find no name.

The [diagnostic version checks](design/language_server.md#diagnostic-versions)
use two entry files that import the same module. A workspace symbol request
settles pending edits. The test inspects every push through that reply,
including clears, quick repairs, version gaps, reopenings and malformed
versions. It checks UTF-8 and UTF-16 ranges after an explicit byte-order
mark and the message format with version support off or absent.
`project_lsp.py` also checks unsaved dependencies, manifest repairs,
temporary standalone roots and disk-only lock diagnostics.

Run `test/lsp_sweep.py` by hand; it is separate from the main runner. It
measures `goose lsp` robustness and latency across every sample, the
goose_in_goose bootstrap, every stdlib module, and all positive, `errors/`, and
`errors_tc/` fixtures.

For each program, it opens a separate root and waits for diagnostics. At every
identifier start and after every `.`, it requests hover, definition, completion,
and signature help, plus incoming and outgoing calls for any function named
there. It requests semantic tokens, symbols, folding, inlay hints, and code
lenses once per program. It then makes ten random one-character edits in a burst
and waits for diagnostics. After restoring the text, it checks that diagnostics
match the initial ones.

The sweep fails if the server exits, returns an error, takes over 2 s for a
request, or stops responding. It prints the slowest files and requests.
`--quick` checks a handful of files in a second or two. The baseline is in
`docs/design/language_server.md` §12.

## Fixture audit

A fixture is load-bearing when some regression would fail it and nothing
else. Two fixtures with similar diagnostics are not necessarily duplicates:
they can exercise different expression visitors, specialization/cache states,
root propagation, or generated layouts. Whole-program globals and call graphs
are also part of many regressions, so combining two fixtures can change the
property under test.

The October 2026 audit measured this. It ran the suite with a compiler built
with clang's `-fsanitize-coverage=trace-pc-guard` and with an instrumented
runtime object, and recorded, for every fixture, the compiler edges its runs
hit and the runtime lines its programs ran. Coverage was counted only toward
fixtures that would notice the same regression:

* a positive fixture's coverage toward other positive fixtures (a rejection
  does not notice the checker refusing a good program);
* a bce-annotated fixture's coverage in `bce.h` toward other annotated
  fixtures;
* a rejection's coverage in the checker's files toward other rejections of
  the same rule (a program accepted by mistake goes unnoticed by positive
  fixtures and by other rules' rejections).

No fixture's coverage was fully contained in that of any single other fixture.
Even when coverage overlaps, a fixture may catch a failure that others miss. A
fixture covered entirely by the rest of its class was therefore removed only if
all of these conditions held:

* Named fixtures checked the same behavior through the same construct.

* It had not been added later as a regression test for a bug those fixtures
  missed.

* It checked nothing that coverage alone cannot show, such as an expected
  runtime diagnostic, an integer width or extreme value, a `GS_DEBUG` check, or
  output text.

A second review challenged every proposed removal. All removals together also
had to preserve each class's coverage.

This removed 153 `errors_tc/` fixtures and two positive ones. Most of the
removed `errors_tc/` fixtures tested a shrink, store or provenance rule
reached through the same construct as a sibling. The two positive ones were
`threads/thread_spawn_bound.goose`, whose generic thread_fn bindings
`thread_spawn_modules.goose` spawns through the same generics with checked
output, and `typing/fill_counts.goose`, whose computed fill counts
`named_const_readonly_refs.goose`, `appended_literals.goose` and
`const_name_scopes.goose` build and print. Nearly every positive candidate
stayed: most abort with a diagnostic that no other fixture's `.stderr` pins,
or pin values, types or output that run the same compiler edges. Small
fixtures on one subject were merged. Each original fixture became a function
of its own, called in the original order, and the expected output is their
outputs concatenated:

| Fixture | Merged from |
|---|---|
| `codegen/adt_field_tags.goose` | `variable_adt_field_tag.goose`, `resizable_adt_tail_tag.goose` |
| `codegen/relative_optional_null.goose` | `relative_null_tests.goose`, `relative_optional_targets.goose` |
| `codegen/named_result_destinations.goose` | `named_result_bytes.goose`, `named_result_exclusions.goose`, `inlined_named_result_tail.goose` |
| `lifetimes/shrink_operand_values.goose` | `shrink_owned_copies.goose`, `shrink_fresh_receivers.goose`, `shrink_argument_values.goose` |
| `lifetimes/break_value_roots.goose` | `break_value_provenance.goose`, `break_value_holder_contents.goose` |
| `storage/relative_default_values.goose` | `relative_defaults.goose`, `relative_default_fields.goose` |
| `storage/serialize_image_checks.goose` | `serialize_canonical.goose`, `serialize_offset_overflow.goose` |
| `syntax/extern_block_dump.goose` | `extern_block.goose`, `extern_block_escapes.goose` |
| `optimizer/basecase_aliased_guards.goose` | `basecase_reference_alias.goose`, `basecase_slice_alias.goose` |
| `optimizer/tail_reference_params.goose` | `tail_reference_rebind.goose`, `tail_reference_read.goose` |
| `runtime/float_text_digits.goose` | `float_text_f64.goose`, `float_text_shortest.goose` |
| `runtime/float_conversions_unchecked.goose` | `f32_casts_unchecked.goose`, `f64_conversions_unchecked.goose` |
| `typing/variable_size_literals.goose` | `variable_element_literals.goose`, `variable_literal_equality.goose` |
| `typing/nested_fn_assignments.goose` | `nested_fn_exits_assigned.goose`, `nested_fn_reused_assigns.goose` |
| `typing/type_aliases.goose` | `alias_nominal_recursion.goose`, `variant_aliases.goose` |
| `typing/dispatch_result_no_reference.goose` | `dispatch_result_diverging_case.goose`, `dispatch_result_null_case.goose` |
| `typing/constant_widths.goose` | `constant_extents.goose`, `constant_shift_wrap.goose` |

The audit also compared each rejection's comment with the error it reports.
Where a later rule caught a fixture first, the fixture was changed to reach
the rule it names. Where its old program was the only test of the path it
did reach, that program was kept as a separate fixture named for that path.
For example, the `growshrink_reach_*` fixtures hold a second root, so that
the caller's storage only bounds what they store, beside the
`growshrink_exact_*` ones, whose holders' contents are known exactly;
`index_type_let_array.goose` and `index_type_fixed_array.goose` pin the two
halves of the index-type array rule; and the `fnval_*` fixtures are named
for the function-value rule they reach. Markers that any rejection of their
kind would match (`cannot clear`, `read-only`, a type name) were replaced by
the specific message. Markers may also match the instantiation chain's frames
and an overload candidate's reason, which some fixtures exist to pin.

The small `return_from_cycle.goose` remains beside `return_from_cached_call.goose`:
the former checks replay through a recursion back edge without an additional
cached-call path, which could otherwise mask a missing propagation step.

CI uses four jobs to cover these configurations without testing every
combination of platform, sanitizer, optimization level, and runtime mode.
Benchmarks run separately from CI.
