# bit lang minimal toolchain

Unpack the entire directory for your OS and CPU. Add the directory containing `bit` (Windows `bit.exe`) to PATH. Keep `stdlib/` and `tcclib/` beside it. If you previously set `GOOSE_STDLIB` or `GOOSE_TCCLIB` for a source build, unset those overrides. Run `bit version` to confirm which installation you selected.

## Start offline

Run these commands in a writable directory outside the installation. A fresh project includes its lock file.

```sh
bit init hello
cd hello
bit check --locked --offline
bit run --locked --offline
bit format --check .
```

The program prints `Hello, bit lang!`. Earlier Sunbit builds print `Hello, Sunbit!`. To try the test runner, create `tests/smoke_test.goose` with this content and run `bit test --jit --locked --offline`.

```goose
fn main() {
    assert(1 + 1 == 2);
}
```

Configure an editor to launch `bit lsp` over standard input and output. The compiler, standard library, TinyCC support files, asynchronous I/O backend and native link inputs are included. Running pure bit lang programs with the embedded JIT needs no system C compiler. Use `bit build --locked --offline` for a native executable with a system C compiler and SDK. On Windows, install the MSVC C++ build tools and Windows SDK. A package with native sources can require additional build tools even for a JIT run.

## Restore optional components

Only the `bit` entry point is included. Use the full package for `goose`, examples, manuals, editor extension, registry tools and the bundled sources and link libraries for `gfx`, `audio`, `ui` and `physics`. The compiler binary is unchanged, so `bit toolchain` may list modules whose files are absent. An offline check of such an import with an empty cache reports that the package is not fetched.

For offline use, unpack the complete package of the same version and architecture alongside this one. Switch PATH to that directory or invoke its `bit` by absolute path. Retry with `--locked --offline`. Keep the old project lock and switch back by selecting the original directory. Never overlay the two trees. Third-party project dependencies still need their own cached or vendored sources.

See `LICENSE` and `licenses/` for bundled notices, including components compiled into `bit`.
