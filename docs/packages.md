# Building programs and using packages

<details>
<summary>Table of contents</summary>

- [1. Running and building](#1-running-and-building)
- [2. Using a package](#2-using-a-package)
- [3. A program with C of its own](#3-a-program-with-c-of-its-own)
- [4. Making a package](#4-making-a-package)
- [5. The cache](#5-the-cache)

</details>

This page explains how to turn a bit lang program into an executable, how to
use libraries that are not part of the compiler, and how to make such a
library. The design behind this, and how the compiler implements it, are
described in [design/packages.md](design/packages.md).

With a bit lang compiler that provides `bit init`, create a project and run it
without fetching any dependencies:

```sh
bit init hello
cd hello
bit check --locked --offline
bit run --locked --offline
bit build --locked --offline -o hello
```

New builds print `Hello, bit lang!`. Older Sunbit previews print
`Hello, Sunbit!`. Commit `bit.project`, `main.goose` and
`bit.lock` together. Run `bit init` without an argument to initialize the
current directory. The directory name becomes the project name. An explicit
target may be a new directory in an existing parent. Unrelated files such as
a README are allowed. If any of the three target names is occupied, including
by a directory or a dangling symlink, the command exits with status 1 and
preserves the existing contents. All templates also refuse a pending edit
(`.bit.edit.pending`). Resolve the original edit before reusing its directory.
`bit init` still refuses a literal backslash in a Unix target directory.
If a symlink followed by `..` would make `--project` select a different
directory, initialization fails. Pass the resolved path to both commands.
For an existing project, the source driver preserves literal backslashes
in the POSIX directory passed to `--project`. Inside a manifest, both slash
spellings remain separators. The lock uses `/` on every target.

### Start an application with a test

If `bit help init` lists `--with-tests`, start in an empty directory.
With `bit` on your `PATH`, these commands work without Git, network access
or a C compiler.

```sh
bit init --with-tests "demo app"
cd "demo app"
bit format --check .
bit check
bit run
bit test --locked --offline
```

The app prints `42`. The test runner reports

```text
ok tests/logic_test.goose
1 passed, 0 failed
```

Both `main.goose` and `tests/logic_test.goose` import `logic.goose`. In that
file, change `return a + b;` to `return a - b;`. Run the last two commands
again. The app prints `-4` and the test fails at the first assertion in
`tests/logic_test.goose`. Restore the addition and rerun the test. The same
`bit.lock` works throughout. Commit all three source files, `bit.project`
and `bit.lock` together.

In an existing directory, `bit test` also runs any other tests it discovers.
To run only the generated test, use
`bit test --locked --offline tests/logic_test.goose`.

With a C compiler, also run `bit build --locked --offline -o demo` and
`bit test --native --locked --offline`. The executable prints `42` and
the native test reports the same passing result.

### Use an unpacked candidate for a new project

Extract the toolchain for your OS and CPU and add its directory to `PATH`.
Run `bit version` and record the candidate identifier. Follow the tested
application example above if the candidate supports `--with-tests`.
For older candidates, run the `bit init hello` example instead, add the
arithmetic test below and run `bit test --locked --offline` and
`bit test --native --locked --offline` in `hello`. Each command should
print `1 passed, 0 failed`.

To verify a complete candidate, download its separate `SHA256SUMS` and platform
artifacts from the same workflow run. Extract the outer artifact downloads into
one directory so that it contains the manifest, four inner toolchain archives
and four standalone `logq` files. Keep the inner archives compressed.
In the unpacked toolchain’s `examples/sumcheck` directory, run
`bit build --locked --offline -O2 -o sumcheck` (use `-o sumcheck.exe` on Windows).
Move the resulting executable to another directory and run it with the absolute
path to `SHA256SUMS`. Each of the eight file names should be followed by `: OK`;
the process should exit zero. Unpacking or recompressing an inner archive changes
the bytes being checked.

For an existing project, keep its `bit.project`, `bit.lock` and local package
directories together. Switch the compiler on `PATH`, run `bit check --locked
--offline` and `bit test --locked --offline`, then rebuild the native executable.
For Git or registry dependencies on a fresh machine, first populate the cache
with `bit fetch --locked`. Projects that use only local files can do the whole
upgrade offline. [Versioned compatibility and migration](sunbit-spec.md)

### Compare two toolchains with the original lock

On macOS arm64, unpack both toolchains into the current directory. The commands
below build the older candidate's own `logq` project twice, with separate empty
caches. Both runs should print `1`, and both lock comparisons should succeed.

```sh
(
  set -eu
  old="$PWD/sunbit-snapshot-b1050d5-macos-arm64"
  new="$PWD/sunbit-snapshot-da4dbf1-macos-arm64"
  work=$(mktemp -d)
  cp -R "$old/examples/logq" "$work/project"
  cd "$work/project"
  cp bit.lock "$work/original.lock"
  unset SUNBIT_CACHE_DIR
  for toolchain in "$old" "$new"; do
    export SUNBIT_HOME="$work/cache-$(basename "$toolchain")"
    "$toolchain/bit" version
    "$toolchain/bit" check --locked --offline
    "$toolchain/bit" build --locked --offline -O2 -o "$work/logq"
    printf '%s\n' '{"level":"info"}' '{"level":"error"}' | "$work/logq" --level error --count
    cmp bit.lock "$work/original.lock"
  done
)
```

To check a single download, put the inner archive beside the original
`SHA256SUMS`. Use a verifier built from the new candidate's
`examples/sumcheck`. From that directory of downloads, run
`/path/to/sumcheck --only sunbit-snapshot-da4dbf1-macos-arm64.tar.gz SHA256SUMS`.
An intact archive prints its name followed by `: OK` and exits 0. A changed
archive prints `: FAILED` and exits 1. Use the exact manifest filename for your
platform. The full-manifest command above checks all eight files.

### Testing an application

Put each test program directly under `tests/` beside the manifest. For example,
save this as `tests/arithmetic_test.goose`:

```goose
fn main() {
    assert(6 * 7 == 42);
}
```

Run `bit test --locked --offline` from the project, or select its manifest
with `bit test --project path/to/bit.project --offline`. The default backend
is JIT. Use `--native` to compile and execute each test with the system C
compiler, including tests that start threads.

If `bit help test` lists optimization levels, run
`bit test --native -O0 --locked --offline` to test without automatic inlining.
Choose `-O0`, `-O1` or `-O2` with either backend. The last level on the command
line applies to the application check and every selected test. These flags
select the bit lang optimizer level and leave the system C compiler's flags unchanged.

If `bit help test` lists `--debug`, use `bit test --debug tests/arithmetic_test.goose`
to enable the same runtime overflow, conversion and tag checks as `bit run --debug`.
A failing entry reports its source location and the suite continues with the next entry.
The default inlining level stays at `-O2`. To include source-level debugging information
use `-g` (also spelled `--debug-info`), which enables the checks and defaults to `-O0`.
An explicit level overrides that default regardless of flag order.

To see which level the compiler used, run `bit test --native -g -O1 --stats`.
The application check and each compiled test write their compiler statistics to
stderr. The per-test results and final summary stay on stdout. With `--list --stats`,
only the application is compiled for checking and stdout contains just the selected paths.

With a toolchain supporting file selection, copy a path from a failure report to
rerun that entry, for example `bit test tests/arithmetic_test.goose --native`.
You can pass several paths in one command. Paths refer to the manifest
directory even when you use `--project` elsewhere. The runner checks that
every requested entry was discovered before starting any of them, then runs
each selected file once in filename order. Omit the paths to run the whole suite.

Run `bit test --list --offline` to see the discovered paths, one per line.
You can use the same file arguments to preview a selection or pass them
after [`bit dev --test`](command_line.md#bit-dev) to rerun it after saves. Listing checks
the application and its lock, then prints the paths without compiling or
executing the test programs. The runner rechecks the manifest and lock after
discovery, before printing any paths. An empty suite produces empty output.

The runner checks the application first, then runs regular `*_test.goose`
files in filename order. Each gets its own process and the manifest directory
as its working directory. Plain imports can use modules next to the application
entry and locked direct dependencies, including packages declared with
`import name from "source";` in the application entry. Relative imports such as `import .helper;`
look beside the test. Subdirectories can hold fixtures. Symlinked entries are
skipped, and `tests/` itself must be a directory if present. A Unix test
filename containing a literal backslash produces a discovery error.

An assertion reports its bit lang source file and line. Program output and
diagnostics go to stderr. Per-entry results and the final counts go to stdout.
Paths containing ASCII control characters appear as quoted bit lang string
literals so that each result fits on one line. Pass the actual filename to
rerun such a test. A write error on stdout fails the command.

A compile error or nonzero program exit fails that entry and the runner
continues. The command exits 1 on failure and 0 when all tests pass. A valid
project with no tests reports `0 passed, 0 failed`. By default tests use the
application's locked direct packages and dependency edges. In manifest format 3,
declare the source of a fixture package in `paths`, `git` or `releases`, then
add `test_packages = ["fixture"];`. Run `bit lock` to record the application
and test graphs in one file. Production imports of that package fail. The [bytecount trial](trials/bytecount/README.md) shows a worker using a file reader and a test-only package, with an offline test you can run against a downloaded compiler.
`bit fetch --locked` prepares both graphs for offline use. Adding a test using
already locked dependencies requires no change to the lock. If the manifest or lock changes during a run,
rerun the suite against the new inputs.

When you open the project directory as an LSP workspace folder, `bit lsp`
analyzes an open `tests/NAME_test.goose` as a test entry with that same lock.
Definitions and diagnostics follow the editor buffer. Saving a new lock or
changing workspace folders updates the test's dependency resolution.

#### Limiting each test file

```sh
bit test --offline --timeout-ms 5000
bit test --native --timeout-ms 30000 --json=2 tests/arithmetic_test.goose
```

The default has no time limit. `--timeout-ms N` accepts a single decimal integer
from 1 to 2147483647. The application check and test discovery happen first.
Each selected file then gets its own wall-clock budget. A native test shares
that budget across waiting for its build lock, compiling and running. Allow
time for a cold runtime build. Listing accepts no timeout.

On timeout the runner stops the managed processes, counts the file as failed
and continues in filename order. It exits 1 even if the remaining files pass.
Workers use a POSIX process group or a Windows job. Descendants still in the
group or job are stopped when the worker finishes, including on normal exit.
If an enclosing managed command times out first, its exit triggers cleanup
of the nested test worker even if the file still has time left. On POSIX a
guard performs that cleanup [asynchronously](design/sunbit-dev.md#嵌套受管进程).
Programs that detach into a separate POSIX session or process group are outside
that scope. Forced termination may leave files incomplete and buffered output
unwritten. Changes to the manifest or lock still invalidate the entire report.

#### Reading a JSON test report

The first four-platform candidate with JSON project test reports is [`snapshot-10d9ee0`](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267). Run `bit test --locked --offline --json`
to write one JSON document to stdout. Test output, compiler diagnostics and `--stats`
go to stderr. For a project containing the arithmetic test above, the result is

```json
{"format":1,"mode":"run","tests":[{"path":"tests/arithmetic_test.goose","status":"passed","exit_code":0}],"passed":1,"failed":0}
```

Use `bit test --list --json` to discover paths. Its document has `"mode":"list"` and the same
ordered `tests` array, with only the path fields on each entry and no counts. Empty suites
produce an empty array. UTF-8 paths are strings relative to the manifest. On a filesystem
that permits other byte sequences, such an entry has `"path":null` and a `path_bytes` array
containing the unsigned bytes of the entire relative path. Either representation identifies
the entry exactly for reruns.

The [multi-project runner](../examples/projtest/README.md) preserves this representation
inside each `report`. Only the outer manifest path uses `project_base64` when needed.
By default `projtest` requests format 1. Its `--timeout-ms` applies to the
entire project. To opt into format 2 and limit individual files, run
`projtest ROOT ABSOLUTE_BIT --file-timeout-ms 5000 --timeout-ms 30000`.
The file budget includes launching and checking the selected file's project.
File timeouts leave the other tests runnable. A project timeout produces
`"status":"timed_out"` and `"report":null` and the next project still runs.
See the [two deadlines and examples](../examples/projtest/README.md#两级时限).

On POSIX, a Python caller can rerun a single entry from the project directory by
passing its original path as one argument, even if the name contains a newline.

```python
import subprocess

def rerun(entry):
    path = entry["path"] if entry["path"] is not None else bytes(entry["path_bytes"])
    return subprocess.run(["bit", "test", "--locked", "--offline", "--json", path]).returncode
```

For timed runs, select `--json=2` explicitly. Plain `--json` keeps format 1
and rejects `--timeout-ms`. Format 2 keeps the path representation, order and
counts, and adds a timeout result with a null exit code. A program that exits
124 has an ordinary failure with exit code 124. A timed suite might produce

```json
{"format":2,"mode":"run","tests":[{"path":"tests/slow_test.goose","status":"timeout","exit_code":null,"timeout_ms":5000},{"path":"tests/z_test.goose","status":"passed","exit_code":0}],"passed":1,"failed":1}
```

In run mode, an ordinary failed entry has `"status":"failed"` and the worker's nonzero exit code.
The command exits 1 if any test fails and still emits the complete report.
The runner compares the manifest and lock bytes after each worker, including the native build
before it launches the test executable. An invalid selection, failed application check, or
change observed at a worker boundary exits 1
without a JSON document. A caller should parse stdout when present and check the exit
code as well. An output error can leave an incomplete document.

### Selecting an application manifest

In a bit lang source checkout, `bit check`, `bit build` and `bit run` read
`bit.project` in the current directory when invoked without a source
file. Each accepts `--project path/to/bit.project` from another directory.
The shipped `examples/packidx/bit.project` selects this entry and path package.

```text
format = 1;
name = "packidx";
entry = "main.goose";
paths = [["packindex", "./packindex"]];
```

The entry and package directories are relative to the manifest. An
`import packindex;` uses the declared directory. An entry file that also
declares the source can be used as long as both paths resolve to the same
directory. The compiler only opens packages reached by an import.
To use a Git source, declare its name, repository and ref in the manifest,
for example `git = [["mylib", "https://git.example.org/team/mylib.git", "v1.0"]];`.
Each package has one source across both lists. Use a Git credential helper
or an SSH agent for private repositories.

A format-2 manifest can select an exact version from a private Git index:

```text
format = 2;
name = "packstat";
entry = "main.goose";
registries = [["team", "ssh://git@host.example/team/index.git"]];
releases = [["packindex", "team", "1.0.0"]];
```

Use `bit lock` to pin the index commit, published version, source URL and full source commit.
`bit fetch --locked` needs only the source repository. After fetching, `bit build --locked --offline`
and the editor use the same cached source. Existing format-1 path and Git projects keep their
current manifests and locks. When adding a registry, upgrade the compiler and set the manifest format
to 2 before running `bit lock`. A reachable release produces a format-2 lock.
To try this on one computer, use
`python3 scripts/setup_pack_projects.py --registry --exe /path/to/bit --out /new/directory`.
The two independent applications each get their own cache and lock. [Index layout and resolution](design/sunbit-project-packages.md#私有索引的精确版本解析--2026-12-03)

A format-3 manifest also accepts a stable release range such as
`releases = [["packindex", "team", "^1.2.3"]];`. A new selection uses the
highest active matching release. A normal `bit lock` keeps a compatible locked
version, including offline. Run `bit lock --update packindex` to select again.
`~1.2.3` permits later patches in 1.2, `^0.2.3` permits later patches in 0.2,
and `^0.0.3` selects exactly 0.0.3. A plain `1.2.3` remains exact.
Public Git indexes can enforce package-specific SSH signer grants on every
push. See [index setup and selection rules](design/sunbit-host-bundles-and-package-scopes.md)
and the [backup and recovery guide](design/sunbit-registry-recovery.md).

Index maintainers withdraw a version by adding `yanked/<name>/<version>.json` with its
`name` and `version`. Fresh locks and explicit updates skip withdrawn versions
when selecting a range. An exact request for a withdrawn release fails. Previously
locked projects can still fetch that source commit or rebuild offline from their cache.
The setup script installs a pull request check in the example index. To check a proposed
change locally, run `python3 tools/check_registry.py --base <published-commit> --head HEAD`
in that index. It compares committed trees, including on case-insensitive filesystems.
The check rejects deleted or retargeted versions, withdrawn markers removed from the
index, and noncanonical metadata paths. A team hosting the index can make
`check-index` a required status check on its publication branch.

`bit lock` writes `bit.lock` beside the manifest, with one node for each
reachable package. A Git node records its requested ref, object format and
full commit ID. A path node records its directory relative to the manifest.
Commit the lock with the project. Running the same command again retains
matching Git selections, even if a tag has moved. A root or dependency that
requests an additional ref at the same commit records that requirement so
it can be checked offline. The adjacent `.bit.lock.guard` coordinates writers.
`bit lock --update mylib` resolves just that Git selection again and follows
its new imports. To change two interdependent selections together, pass
`--update` twice. A failed update leaves the previous lock in place.
The running program resolves data files from the caller's working directory.
Passing an explicit source file selects the original file mode.
`bit lsp` reads the manifest directly inside each workspace folder supplied
by the editor. Go to Definition follows the same path packages as the CLI.
Changing the manifest or creating a missing package source refreshes the
analysis when the client sends a watched-file notification. The editor reads
Git dependencies from the local cache and reports missing packages at the import.

Run `bit lock` after creating a manifest by hand or changing its imports.
`bit init`, `bit add` and `bit remove` generate a lock as part of the command.
`bit fetch`, `bit check`, `bit test`, `bit build` and
`bit run` read the lock. They report a missing or stale lock with the
command to regenerate it. After `bit fetch`, `bit build --locked --offline`
can use the pinned Git objects without querying tags or branches.
The CLI and editor verify cached worktrees and recursive submodules against
the lock. An offline check reports the affected package and commit when
source files differ or extra files are present. An online `bit fetch` can
publish a clean checkout alongside the old one. The editor only reads the
cache and refreshes the project after a saved lock change.

### Finding packages in one Git index

Use a source-built `bit`. Choose one index with `--index URL` or an alias
from a manifest with `--registry ALIAS`. There is no default registry.
The driver fetches index metadata and matches names locally. Neither command
fetches package sources, runs package builds, reads the lock or edits a project.
For API declarations and examples in a locked project, use `bit doc`.

Try both lookup methods from the bit lang checkout with a disposable local
index. The setup step also creates two already locked sample applications.

```sh
demo=$(mktemp -d)
export PATH="$PWD/build:$PATH"
export SUNBIT_HOME="$demo/home"
unset SUNBIT_CACHE_DIR
python3 scripts/setup_pack_projects.py --registry --exe build/bit --out "$demo/projects"
index=$(python3 -c 'import pathlib,sys;print(pathlib.Path(sys.argv[1]).resolve().as_uri())' "$demo/projects/index")
bit search pack --index "$index"
bit info packindex --registry team --project "$demo/projects/packstat/bit.project" --offline
bit info packindex --index "$index" --version 1.0.0
```

Use the printed `bit add` command in a new application that needs the package.
The explicit URL form uses the alias `index`. Change it if that name already
identifies another source. A named registry preserves its alias. If you supplied
`--project`, both the printed `bit add` and `bit lock` commands use that file.
Check the URL and compatibility before adding the exact version. Add
`import packindex;` and run `bit lock` in the application.
If the import already exists, `bit add` resolves it immediately. The resolver
checks withdrawals again at selection time. A stale recommendation cannot
install a replacement version.

Search accepts a nonempty fragment of lowercase ASCII letters, digits and
underscores. Exact names come first, then prefixes, then other substrings.
Ties use alphabetical order. Each package shows its highest available stable
version, or its highest withdrawn version if none remain. Details list
versions in descending numeric order. Use `--version` for one exact version.
Withdrawn versions are visible for historical reference. The suggested
command uses the highest available version in the displayed details.
When newer withdrawals would fill the limit, details reserve the last row
for the highest available version. For example, with 2.0.0 withdrawn and
1.8.0 available, `--limit 1` shows 1.8.0. An explicit `--version 2.0.0`
shows the withdrawal without suggesting a substitute.
`--limit N` accepts 1 through 100. Defaults are 10 packages and 100 versions.
An empty search succeeds. Missing details and invalid input exit with code 1.

Online requests follow the [same confirmation rules](#confirming-a-mirrored-index)
as new selections. With `--offline`, the driver reads the last locally
confirmed index for this URL in the selected cache. This view may miss
recent withdrawals. If none is available, repeat without `--offline`.
Changing the cache directory can require another online lookup.

#### Reading package metadata from an agent or script

Use the local index above. JSON format 1 includes the canonical registry,
index commit, freshness (`online` or `offline-possibly-stale`), truncation
flag and results. Each result contains `name`, `version`, `withdrawn`, `url`,
`objectFormat` and `commit`. The `add` field is an argument array for an
available detail result, otherwise null. Inspect the arguments before
running them in your target project. The example only prints the proposal.

```sh
python3 - "$index" <<'PY'
import json, subprocess, sys
url = sys.argv[1]
doc = json.loads(subprocess.check_output([
    "bit", "info", "packindex", "--version", "1.0.0", "--index", url, "--json"
]))
assert doc["format"] == 1 and doc["registry"] == url and doc["freshness"] == "online"
row, = doc["results"]
if not row["withdrawn"] and doc["add"]:
    print(row["url"], row["commit"], doc["add"])
PY
```

### Proposing a public Git release or withdrawal

Ask an index maintainer to grant your SSH public key for the package in
`publishers/dep.allowed` on `main` in a separate review. Use the complete
toolchain with its adjacent `scripts/` directory. Only these author commands
require Python 3.8+ and a registered Git signing identity. For signing, use
Git with SSH signing support and OpenSSH's `ssh-keygen`. Configure Git's
`user.name`, `user.email` and `user.signingKey` for the author. A key path
needs its adjacent `.pub` file. You may instead point to the public file or
use `key::` followed by a public key with the corresponding identity in your
agent. Use the agent for passphrase-protected keys.

From the author repository, after pushing the source commit to a publicly
readable HTTPS Git repository, substitute the two canonical URLs below.
Use the same HTTPS spelling as [mirror rules](#checking-a-registry-and-its-replicas).
A private login or a local-only commit cannot prove public availability.

```sh
index=https://git.example.org/sunbit/index.git
source=https://git.example.org/team/dep.git
oid=$(git rev-parse HEAD)
bit publish dep --index "$index" --version 1.2.3 --source "$source" --rev "$oid" --dry-run
bit publish dep --index "$index" --version 1.2.3 --source "$source" --rev "$oid" --prepare ../dep-review
```

The JSON preview reports the current `base`, exact `sourceCommit`, new
record and host dependency hints. Both commands read committed Git objects
directly. Local edits are ignored. The source needs a regular root
`dep.goose` file. If present, `bit.project` must name `dep` and select
that entry. The compiler parses the entry and its optional `dep.build`,
without following imports. Nested build files are listed for review.
Gitlinks and Git LFS pointers cannot be retained by this release format.
Run builds and tests separately in a trusted project and attach the results
to the review. Preflight alone cannot establish platform compatibility.

`--dry-run` checks the configured public key against the package grant
without signing. `--prepare` repeats the checks and uses Git to sign one
child of the current index tip. It verifies the signature against the parent
policy before delivering `proposal.bundle` and `review.json` in a new
directory. Both commands leave the remote index untouched. An existing
destination is an error. If the index advances, prepare a new proposal
against its new head. Rebasing changes the signed object.

Once a release has been accepted, withdrawal adds a separate marker. It
uses the recorded source identity even if the source is now offline.

```sh
bit yank dep --index "$index" --version 1.2.3 --dry-run
bit yank dep --index "$index" --version 1.2.3 --prepare ../dep-withdrawal
```

For independent review, start with a clean copy of the trusted original
index in a new directory and the verifier from a trusted toolchain. The
bundle is incremental. The following example assumes the original index
still points to the proposal's parent. Compare the resulting object IDs
and the single added record with the review. Ignore any suggested commands
or hooks from the submission.

```sh
bundle="$PWD/../dep-review/proposal.bundle"
git clone --bare --single-branch --branch main "$index" review.git
base=$(git -C review.git rev-parse refs/heads/main)
git -C review.git bundle verify "$bundle"
git -C review.git fetch --no-tags "$bundle" refs/heads/proposal
head=$(git -C review.git rev-parse FETCH_HEAD)
python3 -I /trusted/sunbit/scripts/check_registry.py --repo review.git --base "$base" --head "$head" --public
git -C review.git diff --no-ext-diff --no-textconv "$base" "$head"
```

The Git objects and parent grant are authoritative. The JSON summary is a
reading aid. Neither this review nor the author's commands publish a release.
The index maintainer can use the [controlled writer](design/sunbit-registry-writer.md)
to inspect the signed bundle and advance the index. Use a trusted copy
of the toolchain and an independently confirmed base commit. The first
command reads the index only. The second verifies a new source in a
temporary repository and attempts a fast-forward of the reviewed commit.

```sh
writer=/trusted/sunbit/scripts/accept_registry.py
python3 -I "$writer" --index "$index" --base "$base" --bundle "$bundle"
python3 -I "$writer" --index "$index" --base "$base" --bundle "$bundle" --apply "$head"
```

For withdrawals the source can be offline. Keep the original base and
proposal IDs when retrying an interrupted write. A successful retry
reports `already-applied` if that commit is already on the main branch.

Package authors should keep published commits reachable in their own repositories,
including after withdrawal. A protected version tag can help with this.

The planned public index and its read-only mirrors contain metadata only.
Clients fetch the pinned source directly from the author's repository or a
[user-configured mirror](#user-git-mirrors). If all sources lose that commit,
a fresh machine cannot recover it from the lock alone. Keep a complete
cache for offline use or save a [vendor export](#using-exported-sources)
in advance for supported projects.

### Checking a registry and its replicas

Keep the registry URL in the manifest stable. A registry alias such as
`community` is local to the project. Renaming it in both lists preserves
the lock. Changing the URL selects a different registry even if it currently
serves the same Git commit. Edit the manifest explicitly, run `bit lock`,
review the source URLs and commits in the diff, then rerun the tests.
One import name can have only one source across the application and tests.

#### Running the packaged registry drill

[**snapshot-6196c60**](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281)
is the first verified candidate with `test/registry_release.py`. From the
unpacked directory, run the following command. It uses the adjacent compiler, examples, signing
helper and operator scripts. No source checkout or hosting account is needed.

```sh
python3 -I -B test/registry_release.py
```

On Windows use `python -I -B test/registry_release.py`. To check a round trip,
append `--previous /absolute/path/to/older/bit` (or the path to `bit.exe`).
Keep both toolchains intact. Use [`snapshot-69be123`](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590)
as the older one. It includes the commands and operator scripts but lacks the
drill itself. On Git 2.34 use the newer replica and recovery tools together.
The earlier scripts require `git symbolic-ref --no-recurse`.
Among the macOS arm64 downloads compared, [`snapshot-54c07c9`](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440)
was the earliest to pass with an externally supplied drill.
`snapshot-039c79b` supports vendor exports but lacks the discovery,
mirror and signing commands.

| Role | Tools to have available |
| --- | --- |
| Consumer | Git for discovery and fetching source. A complete [vendor export](#using-exported-sources) supports offline use without Git. |
| Author | Git with SSH signing, OpenSSH `ssh-keygen`, Python 3 and the adjacent proposal helper. |
| Index operator | Git, OpenSSH for signature verification and Python 3 with its standard library. The index stores metadata only. |
| Local drill | All of the above, `ssh`, the OpenSSL command for a temporary certificate, a native C toolchain and permission to bind a loopback port. Use Python 3.10+ for the drill. |
| SQLite examples | The Windows system `winsqlite3.dll`, Linux `libsqlite3.so.0` or macOS system SQLite. The registry drill uses only the source library `packindex`. |

The drill uses temporary keys and a private home, removes Node.js from the
test PATH and runs Git smart HTTPS on loopback. It signs and reviews a
proposal, changes index replicas, withdraws the release and fetches the
locked source directly from the author. Look for five `offline OK` lines per
stage and `registry drill passed, original mirror settings restored`. A
comparison must show the same lock digest for each case in `baseline`,
`candidate` and `rollback`. See the [platform results](design/sunbit-registry-delivery.md#四平台候选复验)
for the tested tool versions and rollback logs.

#### Running the source checkout tests

From the bit lang source checkout, the following exercise creates a signed
index, an independent source repository and two read-only replicas of each.
It uses local Git, OpenSSH with commit signing, Python and the native build
toolchain. It creates temporary signing identities and deletes the sandbox
on exit. No hosting accounts are used.

```sh
python3 -I test/registry_mirrors.py --exe build/bit
```

For a second check with the unpacked `snapshot-039c79b` compiler for this
platform, set `OLD_BIT` to its executable and run

```sh
python3 -I test/registry_mirrors.py --exe build/bit --previous-exe "$OLD_BIT"
```

The second command also checks formats 1, 2 and 3 with the old compiler
using populated caches, no URL rewrites and all Git transports disabled.
It rejects a byte-identical copy of the current executable. Use the
verified archive for the intended platform to establish its provenance.
The first output line should be
`3 sites x 4 clean resolutions: identical locks and dependency graphs for each consumer`.
Each site's four projects use separate empty caches. Git Trace2 records
which repositories actually served each request. The test checks these
paths, the canonical URL markers in the cache, the lock bytes and
`bit deps --json` output across sites.
The two application locks have different project names.

Here is one `packstat` lock from the exercise. The URLs use a reserved
domain. The temporary publisher signs each new index, so `indexCommit`
varies between runs. The example releases exist only inside this fixture.

```json
{
  "format": 2,
  "project": {
    "name": "packstat",
    "entry": "main.goose"
  },
  "roots": [
    "packindex"
  ],
  "packages": [
    {
      "name": "packindex",
      "kind": "release",
      "registry": "https://github.example.invalid/sunbit/sunbit-index.git",
      "indexCommit": "d0da7cc2dea94e208b96b8843a76f0aaac8b797e",
      "version": "1.4.0",
      "url": "https://github.example.invalid/sunbit/packindex.git",
      "objectFormat": "sha1",
      "commit": "78c3f153daf493472f0a5d3de3382bb4d35cd6f0",
      "requires": []
    }
  ]
}
```

| Experiment | Expected result |
| --- | --- |
| Resolve `packstat` and `packwhere` with exact `1.4.0` | Both retain 1.4.0. Offline JIT and native runs count 24 objects and match Git's offset for the chosen object. |
| Use a direct Git commit or a test-only dependency | The Git node remains format 1. A test-only release is absent from the application graph and visible with `bit deps --tests --json` in format 3. |
| Select a range on a fresh format-3 project | `~1.4.0` selects 1.4.2 and `^1.4.0` selects 1.6.0. A normal lock keeps an existing matching 1.4.0. |
| Preview the incompatible 1.6.0 | Its reader drops SHA-256 support. Compilation succeeds, both test backends fail and no approval ID is issued. |
| Retarget 1.4.0 or omit its source commit | Index review and explicit updates reject retargeting. Even a matching tag cannot replace the locked commit. Retrying against a complete copy succeeds. |
| Withdraw 1.4.0 on the primary index | Fresh exact selection with an empty cache and only the index available fails. An explicit update preserves the lock. With the existing lock, a fresh cache can fetch the pinned commit from just the source replica and rebuild offline. |

The fixture uses per-process Git URL rewrites to simulate transport. It
does not configure a mirror in `bit`. Without an index rule, the resolver
reads the HEAD served by the configured Git transport. A stale copy can
still list a withdrawn release. Keep the trusted URL in the manifest and
use an [index rule](#confirming-a-mirrored-index) for replicas. See the
[repository layout and migration boundary](design/sunbit-project-packages.md#git-包中心的包身份与只读副本).

### User Git mirrors

In a source build of `bit`, a user can choose where to fetch a known Git
commit. Keep the original URL in `bit.project` and `bit.lock`. For example,
replace the three example URLs below with your repositories.

```sh
SOURCE=https://primary.example.invalid/org/dep.git
COPY=https://first.example.invalid/org/dep.git
OTHER=https://second.example.invalid/org/dep.git
bit registry mirror set --kind source --from "$SOURCE" --to "$COPY" --to "$OTHER"
bit registry mirror list
bit registry mirror list --json
bit fetch --locked
bit check --locked --offline
bit registry mirror remove --kind source --from "$SOURCE"
```

Setting, listing and removing rules work offline. Each `set` replaces one
complete rule. Repeat `--to` in preference order. By default the example
allows only the two copies. Repeat the full `set` command with
`--allow-origin` to permit ref lookup at the original and to allow it as the
last source for a known commit. Omitting the flag clears that permission.
The JSON listing has the same schema as the settings file.

```json
{"format":1,"mirrors":[{"kind":"source","from":"https://primary.example.invalid/org/dep.git","to":["https://first.example.invalid/org/dep.git","https://second.example.invalid/org/dep.git"],"allowOrigin":false}]}
```

Rules live in `$SUNBIT_HOME/registry-mirrors.json` (by default
`~/.sunbit/registry-mirrors.json`). They stay there when the cache moves.
Do not commit this user file. Older drivers including `snapshot-039c79b`
ignore it and may contact the original URL. Use a populated cache with
`--offline` when replaying an old lock with those drivers.

* Rules match a kind and the full URL byte for byte. Use `https://`, a
  lowercase DNS name, an optional non-default port and a path of ASCII
  letters, digits, dots, hyphens, underscores and tildes separated by
  slashes. Keep `.git` if the original uses it. Credentials, URL parameters,
  escapes, trailing slashes, wildcards, chains and cycles are rejected.
  SSH, file and path inputs keep their existing behavior.
* A mirror supplies only a complete commit. A warm checkout keeps its original
  cache slot and Git origin. If a project needs to resolve a branch or tag,
  `--allow-origin` lets the original repository select the commit. Without
  that permission use a full commit or an existing lock. A mirror's tag
  never selects the version. Matched standalone imports require a pinned
  project dependency. Mirrored Git LFS downloads remain unsupported.
* The driver checks Git's effective destination and disables HTTP redirects.
  It tries the next permitted location only for recognized failures resolving
  that host or an explicit Git response that the requested object is missing.
  An access denial, ambiguous server error, unsupported language of the
  diagnostic or unverified content stops the command. Inspect permissions
  and use `set` to choose a different copy. This policy relies on the local
  Git installation, configuration, DNS, proxy and TLS trust settings.

#### Confirming a mirrored index

An index rule is independent of a source rule, even for the same URL.
Use this with a trusted HTTPS index whose publication branch is `main`.
If an older driver saved a rule with `--allow-origin`, upgrading activates
that permission for new selections. Review `bit registry mirror list` first.
Replace the example URLs with the index in your manifest and a read-only copy.

```sh
INDEX=https://primary.example.invalid/org/index.git
REPLICA=https://first.example.invalid/org/index.git
bit registry mirror set --kind index --from "$INDEX" --to "$REPLICA" --allow-origin
bit registry mirror list
bit lock
```

For each index that needs a new selection, `bit` confirms
`refs/heads/main` at the original URL once per resolution, including when
the index is cached. Application and test dependencies share this commit.
On a cache miss, the driver requests this exact commit from each permitted
mirror in order, then the original, subject to the retry rules above.
Neither a mirror's HEAD nor a tag chooses a version. No mirror URL enters
the lock. Registries without a matching rule keep their current behavior.

* If the original cannot confirm `main`, new selections stop. Omitting
  `--allow-origin` also stops them, with no request to either index.
  This build does not accept signed mirror tags as proof of freshness.
* If a confirmed commit cannot be fetched, check the reported URL and
  commit. If the requested version was withdrawn, review the version
  requirement. These failures preserve the manifest and lock.
* `bit lock --update NAME` and `bit upgrade NAME --apply ID` confirm again.
  A changed candidate index commit requires a new upgrade preview.
  Existing locked fetches need only the source. After `bit fetch --locked`,
  use `bit check --locked --offline` to work without either index.

Index operators can [audit replicas and restore the signed index](design/sunbit-registry-recovery.md#官方索引的同步切换和恢复)
with `scripts/registry_replicas.py` and `scripts/verify_registry_restore.py --index-only`.
The local report suggests a route only for matching replicas. It never
changes your settings. Check source availability separately using
`bit fetch --locked` in a fresh cache.

#### Projects with Git submodules

Each submodule needs a separate source rule. For instance, if
`https://primary.example.invalid/org/dep.git` declares `../helper.git`,
use the sibling of the original repository, even if the parent mirror
has a different directory layout.

```sh
bit registry mirror set --kind source \
  --from https://primary.example.invalid/org/helper.git \
  --to https://first.example.invalid/libraries/helper.git
bit fetch --locked
bit test --locked --offline
bit vendor --locked --offline
bit check --vendored
```

Use canonical HTTPS URLs or Git's leading `./` and `../` relative forms.
The driver lists missing mappings before downloading children at that level.
Each child uses its own destination order and permission to contact its origin.
The parent's gitlink pins the child commit. Branch hints in `.gitmodules`
do not override it. Mirrored checkouts support up to 32 nested levels.
An interrupted fetch can be retried with the same command. Previously
verified cache entries remain available to other readers.

### Adding and removing dependencies

Use a source-built `bit` in the directory containing `bit.project`, or pass
`--project FILE`. A path is relative to that manifest even when you run the
command from another directory. The examples below are independent.

```sh
bit add packindex --path ./packindex
bit add fixtures --test --path ../fixtures
bit add parser --git "$repo" --rev "$commit"
bit add demojson --registry team --index "$index_url" --version 1.4.0
bit add codec --registry team --version '~2.3.0'
bit remove packindex --offline
```

Use the full lowercase 40- or 64-digit Git commit ID for `--rev`. A registry
alias must already exist or be introduced with `--index`. An existing alias
cannot be redirected. A bare `1.4.0` always means that release. Request a
range explicitly with `'^1.4.0'` or `'~1.4.0'`. The editor raises the manifest
format only when needed, to 2 for an exact release and 3 for a range or a
test grant. Removing a declaration retains the format and registry aliases.

Both commands resolve the candidate with the same rules as `bit lock`.
They preserve comments, existing declarations and matching pins. Neither
command edits imports. An unused application declaration prints
`not reachable` and has no node in the lock. It does not contact its source.
After adding an import, run `bit lock`. A `--test` declaration is a test root
immediately. Application code cannot import it. Use `--offline` to prohibit
fetches and remote ref lookups. Selecting a new registry release requires
access to the index.

Remove imports from application, dependency and test sources before running
`bit remove NAME`. The command also checks real test entries and their modules.
A live import reports its file, line and a chain such as
`project -> bridge -> demojson`. Removing a test package drops its grant in
the same edit. A duplicate add, unknown removal or failed resolution leaves
both files untouched. Review and commit the resulting manifest and lock.

**Interrupted edits.** The commands take the project writer lock for the
final input check and publication. If the lock changes, the driver writes
`.bit.edit.pending`, replaces `bit.lock` and then replaces the manifest.
Each replacement is atomic. A reader seeing the journal asks you to retry.
If the writer exited before cleanup, use `bit lock --recover` with the same
`--project FILE`. This runs locally, restores the old lock when only the
lock was replaced, and keeps a completed pair. If either file has unrelated
edits, recovery stops for review. Keep copies of both files and the journal
before reconciling them. Do not commit the journal. An external editor
does not participate in the writer lock. Avoid saving either file during
publication.

### Previewing one dependency update

From a trusted application with an existing lock, use the source-built
compiler to preview a single Git or registry package. For example, if the
project depends on `demojson`, run

```sh
bit upgrade demojson
```

The report shows the current and proposed sources, exact commits, registry
versions where applicable, and dependency paths from the application and its
tests. Lines beginning with `+` or `-` show other package and edge changes.
An exact `1.4.0` stays exact. A range such as `^1.4.0` may select `1.6.0`,
which can still break a test even when compilation succeeds.

The command runs `bit lock --update` on a copy, then checks and builds the
application offline. JIT and native tests run in separate copies. The two
test results are reported independently, with diagnostics on stderr. An
error returns status 1. With no tests, a successful check and build give
an `unverified` preview with status 0 and no approval ID.

Pass `--timeout-ms N` to limit each test file separately on each backend.
For example, use `bit upgrade demojson --timeout-ms 30000` and, after review,
`bit upgrade demojson --apply "$preview_id" --timeout-ms 30000`. Specify
the limit on each invocation. The default is unlimited. The
[per-file budget](#limiting-each-test-file) includes native test compilation.
Dependency resolution and the application check and build run outside it.
A timeout fails verification, produces no usable preview ID and leaves the
original manifest and lock untouched, including during adoption.

If both suites pass and the lock changed, inspect the report. To adopt
the change, rerun the command with the full ID printed after `preview`.

```sh
read -r preview_id
bit upgrade demojson --apply "$preview_id"
```

Paste the ID when `read` waits for input. Use the same `--project FILE` for
both commands if the manifest is elsewhere. Adoption resolves again and
requires the same package name, original manifest bytes, original lock
bytes and complete candidate lock. If a tag or index moved, preview again.
The command repeats the build and both test suites against the current
sources, then checks the original files under the project writer lock
before replacing `bit.lock` atomically. A failed verification leaves the
original lock alone. `bit lock --update NAME` remains the direct update
command without these checks.

**Scope and storage.** Use an entry inside the manifest directory. Ordinary
files, test fixtures and existing sibling path packages declared in the
manifest or referenced by a source-only lock entry are copied under the
selected cache. A new transitive import can use a previously unreachable
declaration. Keep space for two copies and temporary build products.
The copier skips Git metadata, writer guards and the active cache. Links,
special files and path packages containing the project are unsupported.
Path packages have no release to upgrade. The resolver needs Git.
`--offline` forbids fetching and remote ref lookups, so a registry HEAD or
mutable tag that needs a lookup cannot be refreshed offline.

Only run this command with trusted sources and tests. The copies isolate
relative file writes. Programs still have the caller's permissions and
can write absolute paths or contact services. A forced process kill can
leave a worker running and a temporary directory under `upgrade/` in the
cache. A retry uses a fresh directory. Remove an abandoned directory only
after its workers exit.

#### Preparing an offline rollback

Before adopting an update, save the application sources, manifest, lock,
tests and the previous toolchain with its matching standard library.
Keep the earlier toolchain's own cache available. For example, in a clean
copy of the original project, use an absolute path for `OLD_BIT` and a
dedicated directory for `OLD_HOME`.

```sh
(
  set -eu
  unset SUNBIT_CACHE_DIR
  export SUNBIT_HOME="$OLD_HOME"
  "$OLD_BIT" fetch --locked
  "$OLD_BIT" check --locked --offline
  "$OLD_BIT" test --locked --offline
)
```

Preserve that home directory. After rollback, restore the original project
and use the same home and executable for the two offline commands. A newer
toolchain's cached checkout may be invisible to an earlier version.
See the [two-library delivery and rollback exercise](design/sunbit-registry-delivery.md)
for the tested SQLite and source-only examples.

### Exporting locked sources

Use [`snapshot-039c79b`](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464) or a later compatible toolchain.
The exporting machine also needs Git.
Start with a project that has a reviewed `bit.lock`.

```sh
bit vendor --locked
bit vendor --locked --offline --project app/bit.project --output "../portable sources"
```

The first command creates `vendor/` next to the manifest. The second
uses only previously fetched packages. Relative output paths start at the
manifest directory, even when invoked from elsewhere. An absolute path
can put the export on a different drive.

The command validates the same application and test graphs as `bit fetch`.
It keeps the original manifest and lock, including locked versions selected
from ranges. Run `bit lock` to fix a missing or stale lock, review any
changes, then retry. If a checkout is missing offline, run `bit fetch`
on a connected machine first.

An export includes Git and registry sources, nested submodules and the
commit and tree records needed to verify every file against the lock.
Keep `bit.project` and the original `bit.lock` with your project. Copy
path packages separately and preserve their relative paths. Inspect the
source and commit metadata before sharing them. They may include author
addresses, submodule URLs and commit messages.

Repeating a command verifies and reuses an identical directory. If your
lock changes, use a new `--output` path. The command leaves existing files
and earlier exports intact. It stages files beside the destination and
publishes only a complete verified directory. A hard kill can leave an
unpublished `.bit-vendor-*` directory. Retrying uses a fresh directory.

The first format rejects symbolic links, checkout attributes, native
`.build` packages and names that collide across file systems. Files that
require POSIX execute bits cannot be exported on Windows. The toolchain,
C compiler and system libraries remain separate.

### Using exported sources

On the receiving machine, use the matching `bit` and keep the original
`bit.lock` byte for byte. From the project directory, run any of the following.

```sh
bit check --vendored
bit run --vendored
bit build --vendored -o program
bit test --vendored --jit
bit test --vendored --native
bit lsp --vendored
```

`--vendored` selects `vendor/` beside the manifest. Use `--vendored=DIR`
for another location. Relative paths start at the manifest directory,
even when a test worker changes its working directory. For example, the
second export above can be checked with the following command.

```sh
bit check --project app/bit.project --vendored="../portable sources"
```

Each invocation verifies the entire export against the lock, including
test dependencies. Only tests can import test-only packages. Dependency
resolution needs no Git, registry or package cache. Native compilation
still needs the system toolchain and writable build storage. This option
does not restrict network access by the program itself.

If verification fails, the command stops even if a cached checkout exists.
Check the lock and directory first. To replace a damaged export, run
`bit vendor --locked --output NEW_DIR` in the original project and copy
the fresh directory. Without `--vendored`, the presence of `vendor/` has
no effect. `--offline` alone uses the normal local package cache.

For LSP clients, set `initializationOptions.vendored` to `true` or a directory
string. Each workspace project resolves the option relative to its own
manifest. To switch sources, send `workspace/didChangeConfiguration` with
`settings.sunbit.vendored` set to the new value or `false` to restore the
normal cache. Definition requests target the verified files on disk.
Notify the server through `workspace/didChangeWatchedFiles` when replacing
files in the export, including metadata under `objects/`.
See the [format and offline verification example](design/sunbit-vendor.md).

#### Moving a project to another drive

Copy the project sources, tests, manifest, original lock and the whole
export. Keep the relative layout of **path dependencies** outside the
project, too. Those files are not pinned by the export. Bring the matching
`bit` toolchain and standard library separately. Native builds also require
a C compiler, headers and linker. Install any system libraries needed to
build or run the program on the receiving machine.

Run `bit check --vendored` before building. If the message mentions
`execute bits differ`, compare the file modes on both drives. Some WSL
mounts expose every file as executable. In that case, carry a tar archive
on the other drive and extract it on a filesystem that preserves POSIX
modes. For a self-contained project called `app`, run these commands in
its parent directory using a fresh archive name.

```sh
tar -cf /mnt/d/app-sources.tar app
dest=$(mktemp -d)
tar -xf /mnt/d/app-sources.tar -C "$dest"
bit check --project "$dest/app/bit.project" --vendored
```

If a transfer loses files or changes their contents, keep the failed
copy separate and copy a verified export again. Do not edit the lock or
the records under `objects/` to match the damaged files. For rollback,
keep the previous toolchain, standard library and ordinary package cache
together. Use `bit run --locked --offline` with that toolchain on the
original project. The previous `snapshot-10d9ee0` candidate can read
the original locks for formats 1 through 3. It cannot read a vendor
directory. See the [cross-volume checks](design/sunbit-vendor.md#sunb-54-跨盘交付与回退).

### Inspecting locked dependencies

Run `bit deps` in a project to list the packages selected in its lock. Each
row identifies a direct or transitive dependency. Path packages show their
relative directory. Git packages show the requested ref and full source
commit. Registry packages show the version, source URL and commit, plus the
index URL and its separate commit.

To explain one package, pass its import name:

```sh
bit deps --project examples/packidx/bit.project --why packindex
```

```text
project "packidx"
direct "packindex" path "packindex"
project -> "packindex"
```

When two packages both require the target, the report includes both branches.
Each edge appears once, including any path or Git ref that qualified the import.
The command reads the selected manifest and adjacent `bit.lock` (format 1, 2 or 3).
It reports the application graph by default. Add `--tests` to include test dependencies.
A copy of just these two files suffices. An empty cache works, and the command
never fetches packages. `--offline` and `--locked` make these defaults explicit.
The query reports the recorded selections even if a dependency declaration has
since changed. Use `bit check --locked` to verify the source tree against them.
A valid empty graph lists no dependencies. An unknown package, invalid lock or
mismatch with the manifest's project name or entry exits with status 1.

#### Reading a graph from a script

With the source-built compiler, run the following from the repository root.

```sh
build/bit deps --json --project examples/packidx/bit.project
```

The command writes one UTF-8 JSON object to stdout. Here it is formatted
for readability.

```json
{
  "format": 1,
  "project": {"name": "packidx", "entry": "main.goose"},
  "include_tests": false,
  "why": null,
  "packages": [
    {"name": "packindex", "kind": "path", "path": "packindex",
     "scopes": {"application": "direct"}}
  ],
  "edges": [
    {"from": null, "to": "packindex", "scopes": ["application"]}
  ]
}
```

Check the exit status before reading stdout. Query errors go to stderr.
`format` versions the report independently of the lock. Readers should check
for format 1 and ignore additional fields. An empty graph has two empty arrays.

- `packages` contains one record per name, sorted by name. The source fields
  mirror the lock. A `path` package has a relative `path`. A `git` package has
  `url`, `ref`, `objectFormat` and `commit`. A `release` package has `url`,
  `objectFormat`, `commit`, `version`, `registry` and `indexCommit`. Recorded
  URLs, including local `file:` URLs, are preserved. No cache paths are added.
- Each package's `scopes` maps each graph in which it appears to `direct`
  (a root requirement) or `transitive`. `--tests` sets `include_tests` to
  true and includes the test graph if present. A package may be direct in
  the application and transitive in tests.
- `edges` uses package names as endpoints. A null `from` denotes a graph
  root. An import may specify a `path` or a pair of `url` and `ref`. Edges
  sort by parent (roots first), target, path, URL and ref. Identical edges
  list their scopes once, in `application`, `tests` order. When following a
  chain, keep the same scope throughout.
- `--why NAME` sets `why` to the target name and returns the target and all
  its ancestors, including their package records. Each graph is traced
  independently. Only scopes and edges that lead to the target are included.
  A test-only target requires `--tests`.

## 1. Running and building

`goose foo.goose` (or `goose run foo.goose`) compiles the program into the
compiler's own process and runs it there, with no C compiler and no build
step. `goose build foo.goose` makes an executable, `foo` or `foo.exe`,
beside the source, with a C compiler found on the machine:

```bash
goose build foo.goose && ./foo
goose build --dry-run foo.goose         # print the commands instead of running them
```

`goose toolchain` shows which C compiler a build uses, and `--cc clang`,
`GOOSE_CC` or `cc = "clang";` in `~/.goose/config` selects another. The
runtime and the C of each package are compiled once per C compiler, and an
executable is linked with the native parts of the packages it uses. A run
builds the same native parts into a library that it loads, unless the
package is compiled into the compiler. Everything the compiler produces
along the way goes under `~/.goose` (`GOOSE_HOME` moves it,
[§5](#5-the-cache)).

[The command line](command_line.md) describes the rest: every option of
run, build and check, what the compiler prints, and how to write the C
for a build system of your own.

## 2. Using a package

A *package* is a library in a directory of its own: a module named after it,
`name.goose`, further modules beside it, and possibly C. The packages the
compiler knows by name are the *blessed* ones (`src/blessed.txt`). A program
imports them like any other module:

```goose
import gfx;
import physics;
```

The first time, the compiler fetches the package from its repository at the
pinned tag into `~/.goose/pkg`, builds its C with cmake and the C compiler,
and keeps both. A compiler configured with
`-DGOOSE_BUILTIN_LIBS=all` has the blessed packages compiled in and runs
such a program with nothing else installed; `goose toolchain` lists what is
built in.

Any other package, or another version of a blessed one, is declared in the
program's *root file* (the one named on the command line), with its source:

```goose
import mylib from "joe/mylib@v2";                  // GitHub, at tag v2
import mylib from "github.com/joe/mylib@3f2c1a9";  // any host, at a commit
import mylib from "https://git.example.com/x/mylib.git@main";   // any git URL, at a branch
import mylib from "../mylib";                      // a directory, used in place
```

`import name from "source";` declares the package `name` and imports its
module `name.goose`; its other modules are imported with
`import name.other;`. A git source needs a ref after `@`. A tag or a commit
pins the package. A branch does too, until
`goose fetch --update program.goose` fetches it again. A path is relative
to the file that contains the import, and nothing is copied: you can edit
the library and run the program.

**Only the root file declares packages.** Every other file, including the
library's own files, imports by name alone. A library that needs another package
writes the same `import other from "…";` line in its own files, and the
compiler reads it as a *requirement*: if the root does not declare `other`,
the error says exactly what line to add to the root. If the root declares
the same package from a different ref, the compiler warns; if it declares
it from a different source, that is an error. So a program's dependencies
are flat, pinned and in one place, and a program contains only one version
of each package.

`goose fetch program.goose` fetches everything the root declares, for a
later offline session, and `--offline` makes any command fetch nothing.
When a tool that is needed is missing, the error
names it: `git` to fetch, `cmake` for a package built with CMake, and a C
compiler for any C code. A program with no C and no such packages needs
none of them.

## 3. A program with C of its own

C that belongs to the program goes in a sidecar beside the root file,
`foo.build` beside `foo.goose`:

```goose
// foo.build
c_sources = ["impl.c", "vendor/stb_impl.c"];   // compiled with the program's build
c_include = ["vendor"];
c_defines = ["IMPL_FAST=1"];
c_flags_cc = ["-mavx2"];                       // compile flags for gcc and clang; c_flags_msvc for MSVC
c_libs = ["m"];                                // system libraries, by name
c_libs_windows = ["user32"];                   // one platform's part
dylibs_linux = ["SDL2=libSDL2-2.0.so.0"];      // what an extern "SDL2" block opens here
output = "foo";                                // the executable's name, if not the file's
```

The file looks like Goose (`//` comments, `key = value;`, strings, `true`
and `false`, `[lists]`), and every `c_*` key can take a `_windows`,
`_linux` or `_macos` suffix for a part that applies to one platform only.
`goose build` compiles and links that C; `goose run` builds it into a
library that the in-process run loads. Either way, an `extern fn` in the
program can call it:

```goose
extern fn impl_sum(a: i32, b: i32) -> i32;
extern fn impl_count(s: const u8[:], c: u8) -> i64;   // a slice arrives as { data, len }
```

A single-header library needs only one `impl.c` that defines its
implementation macro and includes the header. Alternatively,
`--include shim.h` on the command line splices a header into the generated
C; this still works for small shims written against the generated types
(spec §7.10, [command_line.md](command_line.md#8-writing-the-c-yourself)).

## 4. Making a package

### Create and consume a library

With a source build that lists `--lib` in `bit help init`, run these commands
in an empty working directory. The generated library exports `calc::answer()`.

```sh
bit init --lib calc
(
  cd calc
  bit check --locked --offline
  bit test --locked --offline
  bit test --native --locked --offline
)
bit init client
cd client
cat >main.goose <<'EOF'
import calc;
fn main() { print(calc::answer()); }
EOF
bit add calc --path ../calc --offline
bit run --locked --offline
```

Both test runs should report `1 passed, 0 failed`. The client prints `42`.
With a compiler that provides [`bit doc`](command_line.md#bit-doc), run
`bit doc --package calc calc::answer` in the client to inspect the exact
source it consumes. The new library template includes a runnable example.
Write the import before `bit add` so the new dependency is reachable when the
lock is written. If you add the import later, run `bit lock --offline` first.
Other clients can use the same directory. A path lock follows edits there.
For a fixed version use `bit add calc --git "$repo" --rev "$commit"` in a
fresh client with the same import, substituting the repository URL and full
commit ID. Once cached, that client can also run with `--locked --offline`.

`bit init --lib` uses the current directory by default. To keep the directory
name separate from the import name, use `bit init --lib --name calc "计算 库"`
and point the client at `--path "../计算 库"`. Use a valid import identifier.
Keywords, Windows device names and `main` (the usual client entry filename)
are rejected. Initialization keeps existing files, refuses collisions and
requires a real directory for `tests/` if present.
An existing `calc.build` also blocks library initialization because clients
would automatically load its native build settings. Use a different import
name or add the intended sidecar after creating the library.

Commit `calc.goose`, `tests/calc_test.goose`, `bit.project` and `bit.lock`.
The format 1 project selects `calc.goose` directly. The test supplies its
own `fn main()`. Use `bit check` and `bit test` in the library, and run or
build the client to get an executable. The accepted `snapshot-039c79b` can
use this layout even though its initializer only creates applications.

Use `bit add oracle --test --path ../oracle` in the library for a test fixture.
This upgrades the library's own manifest and lock to format 3. Production
code cannot import `oracle`. Clients resolve imports from the library's
source using their own manifests and locks. They do not inherit the
library's tests or test dependencies.

### Try the SQLite Git package

Use a source build with `bit help doc`, Git, Python 3 and a C compiler.
From the bit lang root, choose a **new** output directory outside this checkout.
Setup refuses existing directories and links. If a Git or compiler command
fails, setup removes its unfinished directory so you can retry the same command.
The script creates three local repositories. It copies only the library files
and creates fresh manifests and locks for the writer and reader. Both use
`bit add sqlite --git URL --rev FULL_COMMIT`. No registry is involved.

```sh
bit="$PWD/build/bit"
out="$(mktemp -d)/demo"
python3 scripts/setup_sqlite_projects.py --exe "$bit" --out "$out"
cd "$out"
"$bit" test --project sqlite/bit.project --locked --offline
(
    unset SUNBIT_CACHE_DIR
    for app in blobput blobget; do
        export SUNBIT_HOME="$out/homes/$app"
        "$bit" doc --project "$app/bit.project" --package sqlite with_memory
        "$bit" build --project "$app/bit.project" --locked --offline -o "$out/$app-bin"
    done
)
printf abc > input.bin
./blobput-bin notes.db first input.bin
./blobget-bin notes.db first
```

Expect `1` and `blob YWJj`. For an unpacked toolchain containing this script
use `bit="$PWD/bit"` before starting. See the [library README](../examples/blobput/sqlite/README.md)
for a minimal program. The demo uses a local `file:` URL, so keep the output
directory in place. To share the library across machines, host the generated
`sqlite/` repository at a reachable Git URL, add that URL and the full commit
to each new client, and commit each client's manifest and lock.

On a fresh builder run `bit fetch --locked` from the client with the repository
available. Reuse that same cache for `bit build --locked --offline -o app`.
The native `sqlite.build` file requires the Git checkout. `bit vendor` cannot
deliver it or install the target's system library. Deploy the binary on a
64-bit target with the corresponding library. See [tested loader paths and
upgrade checks](design/sunbit-sqlite-scopes.md#sunb-66).

### Import and query logs offline

The [logstore CLI](../examples/logstore/README.md) uses a separate
[bit lang library](../examples/logstore/store/bit.project) that depends on the SQLite
package above. Both paths appear in the application's manifest. Only
`logstore` is a direct dependency in the lock. Keep the sibling
`examples/blobput/sqlite` directory when copying the example.

```sh
bit test --project examples/logstore/store/bit.project --locked --offline
bit run --project examples/logstore/bit.project --locked --offline -- import logs.db input.jsonl
bit run --project examples/logstore/bit.project --locked --offline -- count logs.db --level error
```

Each successful import appends a whole file. Use a fresh database to compare
one import to `logq --level error --count input.jsonl`. See the
[record and rollback rules](design/sunbit-logstore.md).

### Package layout

A package is a git repository (or any directory) laid out like this:

```
mylib/
  mylib.goose        the entry: `namespace mylib;`, its declarations
  mylib.build        the sidecar, when there is C to build (optional)
  extra.goose        another module: `import mylib.extra;`
  src/, include/     the C, if any
  examples/, test/   programs of its own, each a root file
  README.md
```

Inside the package, `import helper;` finds `helper.goose` under the
package's root, `import .helper;` finds it relative to the importing file,
and `import std;` reaches the standard library. By convention a package's
files declare its name as their namespace.

A library that needs another package writes the requirement in its entry
file, `import vec_extras from "github.com/x/vec_extras@v2";`, and the
compiler checks it against the program's root as described above. The
library's own examples and tests are root files, so in them the line
declares the package, and the examples run on their own.

### The native part

A package can call a library installed on the machine or shipped beside the
program without compiling C of its own. An `extern "name" { ... }` block
declares functions to load from that shared library by name at program startup
(spec §7.10).

If the name produces the wrong library filename, map it in the sidecar's
`dylibs` list using a platform suffix, for example `dylibs_linux =
["SDL2=libSDL2-2.0.so.0"];`. A package supplies defaults for its own names. The
program's sidecar can override any of those names, with precedence determined
separately for each platform. Mapping a name that no block declares is an error.

A program that calls only these functions compiles and links no native code and
can run with `goose run` without a C toolchain. The rest of this section covers
packages that compile their own C.

A package can include headers in the program's generated C, so the C compiler
can inline small adapters into Goose functions:

```goose
// mylib.build
c_headers = ["include/adapters.h"];
```

Paths are relative to the package root, or the program's directory for its
own sidecar. As with `--include`, headers follow the generated types and
precede extern prototypes and function bodies. They can define `static inline`
implementations of `extern fn` declarations without a separate object file
or a command-line `--include`. Types from unimported modules are not available.
Headers must compile with the selected backend, including TinyCC for
`goose run`; a header-only package needs no external C toolchain for that mode.

`c_headers` takes the same platform suffixes as the other `c_*` lists. Headers
are included in list order: command-line `--include` entries, the program's
sidecar, then packages in load order. Headers include their own dependencies;
`c_include`, `c_defines` and `c_flags_*` still apply only to separately compiled
native sources, not the program's generated C.

For initialization that must run on both backends, call an explicit setup
function and arrange cleanup in the caller. The JIT loads separately compiled
package libraries through the system loader. It skips constructor and
destructor arrays in the C headers it compiles directly. Use `bit build`
for a header that requires these hooks. An explicit exit or a live worker
can bypass exit handlers even in a native binary. See the
[reproducible package example](design/jit_backend.md#reproduce-the-comparison).

The sidecar names the C in one of two ways. The first is plain sources,
which the compiler compiles with the given includes, defines, flags and
libraries:

```goose
// mylib.build
c_sources = ["src/mylib.c"];
c_include = ["include"];
c_libs_linux = ["m"];
```

The second is a CMake project at the package root, named by its static
library target:

```goose
// mylib.build
cmake_target = "mylib";
cmake_options = ["MYLIB_SIMD=ON"];
```

The compiler then configures and builds a small wrapper project around the
package's own CMakeLists and uses the target's complete link line, so a
package can be a thin Goose layer over an existing C library without any
CMake code written specifically for Goose. Submodules the package needs are
cloned with it. Either way, the native part is built once per C compiler
under `~/.goose/build`, and a program links it statically.

The functions that the package's `extern fn`s name must be defined by that
C (or by the C library); the runtime's own `gs_os_*` functions and similar
ones belong to the standard library. Every `.goose` file under the package
root belongs to the package, except files in a directory below the root
that has a sidecar of its own (such as an example program with its own C),
and files in the directories that the sidecar excludes:

```goose
// mylib.build
exclude = ["tools", "third_party/demo"];
```

Since a package is its directory, two packages cannot share a root: a
program that declares two packages from one directory, or from one
repository at the same ref, is an error. Each needs a directory or
repository of its own.

Most values an `extern fn` passes have layouts that C can declare for
itself, such as a slice as `{ data, len }` (spec §7.10). A builder
(`T[>..]&`, such as `u8[>..]&`) is the exception: C appends to it through
the runtime's `gs_rref`, and `goose.h` gives separately compiled C access to
the runtime for this, along with `gs_bld_append` for bytes. The
compiler puts that header on the include path of every native part,
including the program's own and CMake targets, and rebuilds them all when
the header changes:

```c
#include "goose.h"
void mylib_name(gs_rref out, int64_t id) {   /* extern fn mylib_name(out: u8[>..]&, id: i64); */
    gs_bld_append(out, "item", 4);
}
```

A package's C is self-contained: two packages that must share C share a
repository, as `gfx`, `audio` and `ui` do. A package whose functions keep
one state for the process, or that may only be called from the main thread,
says so in its sidecar with `main_thread_only = true;`, and calling it from
a `thread_fn` is then a compile error.

### Using Goose types in a C header

A `c_headers` adapter uses the types Goose has already declared; it does not
redeclare them or import a C struct into Goose. Here is a complete local
package and a program that calls it:

```goose
// mylib/mylib.goose
namespace mylib;
struct Pair { lo: u32, hi: u32 }
extern fn swap(p: Pair) -> Pair = "mylib_swap";
```

```goose
// mylib/mylib.build
c_headers = ["include/adapters.h"];
```

```c
// mylib/include/adapters.h
#ifndef MYLIB_ADAPTERS_H
#define MYLIB_ADAPTERS_H

static inline mylib_Pair_g5 mylib_swap(mylib_Pair_g5 p) {
    mylib_Pair_g5 result;
    result.lo_g = p.hi_g;
    result.hi_g = p.lo_g;
    return result;
}

#endif
```

```goose
// app.goose, beside the mylib directory
import mylib from "./mylib";
fn main() {
    let p = mylib::swap(mylib::Pair { 20, 22 });
    assert(p.lo == 22 && p.hi == 20);
    print(p.lo, " ", p.hi);
}
```

`goose run app.goose` prints `22 20`; `goose build app.goose` builds the
same program with the native C compiler. Neither needs `--include` or a
separately compiled `.c` file.

The names in the header follow spec §7.10:

| Goose declaration | C spelling | Rule |
| --- | --- | --- |
| `mylib::Pair` | `mylib_Pair_g5` | namespace, `_`, type name, `_g`, namespace length |
| `Pair` without a namespace | `Pair_g` | type name followed by `_g` |
| Fields `lo`, `hi` | `lo_g`, `hi_g` | field name followed by `_g`, without the namespace |
| `swap(...) = "mylib_swap"` | `mylib_swap` | the explicit extern symbol, unchanged |

The `5` is the length of `mylib`, not an import-order number. For example,
`goosimd::Bytes32` becomes `goosimd_Bytes32_g7`. A package's import path does
not set these names; its `namespace` declaration does.

Inspect the actual declarations with `goose -o app.c app.goose`: the type
definitions appear before the adapter's `#include`, and extern prototypes
follow it. This is especially useful for generic or composite types, whose
names include their type arguments and may need collision suffixes. User
field names get `_g`; compiler-defined slice members remain `data` and `len`.

Use the generated type rather than a second C definition with similar
fields. These naming rules are not a stable binary ABI contract: matching
names or fields does not establish compatible layout, alignment, or calling
conventions with an independently compiled C library. Goose structs are
packed, not naturally aligned C structs. An adapter for an existing C API
must account for that API's representation rather than assume the types are
interchangeable. Separately compiled `c_sources` do not see the generated
declarations; this example relies on compiling the header and the Goose code
together in the same C translation unit.

### Files a package needs at run time

`embed_file("path")` reads a file when the program is compiled (the path is
relative to the file containing the call) and gives its bytes as a
`const u8[:]` into static data, such as a font, a table or a shader source.
This is how a package ships data without having to deploy separate files.
Files read at run time belong to the program (`resource_dir()`,
`docs/stdlib.md`).

### Publishing

Push the repository, tag a version, and tell users the line to write:

```goose
import mylib from "github.com/you/mylib@v1";
```

A direct Git import can use a full commit to pin its source. Teams publishing named releases
can add the version and source commit to their private Git index. Code from
a fetched package runs on the user's machine when its C is built, as with
any build script; pinning a version expresses trust in that code.

## 5. The cache

Starting with candidate `snapshot-039c79b`, `bit cache dir` prints the effective path and its
source. Check `bit help cache` for availability in an unpacked preview.
`SUNBIT_HOME` still selects the user directory (default `~/.sunbit`).
The compiler setting `cc` stays in its `config` file. The compatibility
driver `goose` continues to use `GOOSE_HOME` (default `~/.goose`).

| Priority | Cache location | `cache_source` |
| --- | --- | --- |
| 1 | Nonempty `SUNBIT_CACHE_DIR` in the current environment | `SUNBIT_CACHE_DIR` |
| 2 | Directory saved by `bit cache dir --set PATH` in this user directory | `setting` |
| 3 | Explicit `SUNBIT_HOME`, otherwise `~/.sunbit` | `SUNBIT_HOME` or `default` |

`bit toolchain --json` reports `home`, `cache_dir` and `cache_source`.
The selected root holds `pkg/` for source checkouts and registry indexes,
`build/` for generated C, native packages, tests, runtime objects and logs,
and `toolchain/` for compiler detection. Projects on the same machine
can reuse this root. The manifest and lock stay with the project.

### Choose a drive

Use an absolute path. For a removable disk, mount it first and check the
drive letter or mount point. With the environment override unset, run
these commands from a project that already has a lock.

```powershell
bit cache dir --set 'E:\bit lang 缓存'
bit cache dir
bit fetch --locked
bit build --locked --offline
```

```sh
bit cache dir --set "/Volumes/DevDisk/bit lang cache"
bit cache dir
bit fetch --locked
bit build --locked --offline
```

For a temporary override, point `SUNBIT_CACHE_DIR` at an absolute directory
or a new directory with an existing parent. For example, on Linux run
`SUNBIT_CACHE_DIR=/mnt/data/sunbit bit fetch --locked` after mounting
`/mnt/data`. The override takes precedence even while saving or resetting
a choice. Clear it in your shell to use the saved choice.

A saved selection pairs the user's `cache-dir` file with a
`.sunbit-cache-id` marker in the selected directory. If that directory
disappears or the marker changes, cache access fails with the path.
An unreadable link at `cache-dir` also stops access. Reconnect the drive
or run `bit cache dir --reset` to remove the setting itself, including a
dangling link. Saving a choice checks existing cache subdirectories and
preserves the identity of an initialized cache. Direct environment
overrides name a path and do not verify a saved disk marker.
The language server reads a changed selection on the next analysis.
Restart it to pick up changes to its environment.

### Move offline or switch back

Changing the setting leaves the old directory intact. For an offline move,
stop writers, note the previous path, select an empty target, then copy the
whole `pkg/` directory with hidden files, submodules, permissions and
symlinks preserved. Leave the destination marker in place. Build files and
toolchain probes are regenerated locally. For example, with both drives
mounted and no environment override, starting from the default cache:

```sh
old="${SUNBIT_HOME:-$HOME/.sunbit}"
new="/Volumes/DevDisk/bit lang cache"
bit cache dir --set "$new" &&
  cp -a "$old/pkg" "$new/" &&
  bit check --locked --offline &&
  bit build --locked --offline
```

If the destination filesystem changes executable bits, Git may report
a modified checkout. Verify the file contents and inspect `git diff --summary`
in the copied checkout. For a plain checkout with only mode changes, running
`git init -q` in that copy lets Git detect the destination's capabilities.
Recheck with the original lock. If the filesystem cannot preserve required
links or checkout metadata, use a compatible volume or fetch from the locked
source when connected.

`bit cache dir --reset` removes only the saved selection. To restore a
previously selected custom path, specify it again with `--set`. Keep the
original cache until the offline check and build succeed. Older drivers
ignore the separate setting and still use the original home.
