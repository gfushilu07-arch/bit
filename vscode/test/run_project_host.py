"""Exercise the editor project commands and native breakpoints in isolated VS Code windows."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

EXTENSION = Path(__file__).resolve().parents[1]


def run(args, root, restricted, coexist=False, disable_legacy=False):
    folders = ["project one", "project two"]
    for name in folders:
        (root / name).mkdir(parents=True)
    profile = root / "profile"
    user = profile / "User"
    user.mkdir(parents=True)
    (user / "settings.json").write_text(json.dumps({
        "security.workspace.trust.startupPrompt": "never",
        "extensions.autoUpdate": False,
        "telemetry.telemetryLevel": "off",
    }))
    workspace = root / "projects.code-workspace"
    workspace.write_text(json.dumps({
        "folders": [{"path": name} for name in folders],
        "settings": {"debug.saveBeforeStart": "none", "goose.compilerPath": "" if restricted else str(args.bit), "goose.entryFile": "solo.goose",
                     "goose.checkOnSave": restricted, "goose.useLanguageServer": restricted or (coexist and not disable_legacy),
                     "lldb-dap.executable-path": str(args.lldb_dap)},
    }))
    isolated = ["--user-data-dir", profile, "--extensions-dir", root / "extensions"]
    development = EXTENSION
    if args.code_cli:
        packages = [EXTENSION / "sunbit-language.vsix"]
        if coexist:
            packages.append(args.legacy_vsix)
        for package in packages:
            subprocess.run([args.code_cli, *isolated, "--install-extension", package], check=True, timeout=90)
        # VS Code requires a development extension to run its test entry point.
        # Use an empty test driver so bit lang itself loads from the installed VSIX.
        development = root / "test-driver"
        development.mkdir()
        (development / "package.json").write_text(json.dumps({
            "name": "editor-tests", "publisher": "sunbit-tests", "version": "0.0.1", "engines": {"vscode": "^1.85.0"},
        }))
    command = [args.editor, *isolated,
               "--disable-updates", "--skip-welcome", "--skip-release-notes",
               f"--extensionDevelopmentPath={development}",
               f"--extensionDevelopmentPath={args.lldb_extension}",
               f"--extensionTestsPath={EXTENSION / 'test' / 'project-host.js'}", workspace]
    if not restricted:
        command.insert(1, "--disable-workspace-trust")
    if disable_legacy:
        command[1:1] = ["--disable-extension", "aardappel.goose-language"]
    subprocess.run(command, check=True, timeout=240, env={
        **os.environ, "GOOSE_TEST_COMPILER": str(args.bit), "SUNBIT_TEST_RESTRICTED": str(int(restricted)),
        "SUNBIT_TEST_EXTENSIONS_DIR": str(root / "extensions") if args.code_cli else "",
        "SUNBIT_TEST_COEXIST": str(int(coexist and not disable_legacy)),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code-cli", type=Path, help="VS Code CLI to install the packaged extension into each fresh profile")
    parser.add_argument("--legacy-vsix", type=Path, help="also verify coexistence with this aardappel.goose-language VSIX")
    for flag, help_text in [("editor", "VS Code application executable"), ("bit", "bit lang compiler"),
                            ("lldb-dap", "LLVM debug adapter executable"),
                            ("lldb-extension", "LLVM LLDB DAP extension directory containing package.json")]:
        parser.add_argument("--" + flag, type=lambda value: Path(value).resolve(strict=True), required=True, help=help_text)
    args = parser.parse_args()
    if args.legacy_vsix and not args.code_cli:
        parser.error("--legacy-vsix requires --code-cli")
    with TemporaryDirectory(prefix="sunbit-editor-") as work:
        for restricted in [False, True]:
            run(args, Path(work) / ("restricted" if restricted else "trusted"), restricted)
        if args.legacy_vsix:
            run(args, Path(work) / "coexist", False, coexist=True)
            run(args, Path(work) / "sunbit-owner", False, coexist=True, disable_legacy=True)
