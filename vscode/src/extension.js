'use strict';

const vscode = require('vscode');
const path = require('node:path');
const fs = require('node:fs/promises');
const os = require('node:os');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const { configuration, settings, argumentsFor, stdlibDirectories, absolute } = require('./config');
const { parseDiagnostics, parseJsonDiagnostics, failureMessage, runCompiler, CheckQueue } = require('./diagnostics');
const { declarations, imports, importCandidates } = require('./language');
const { probe, serverSetup, createClient } = require('./client');

const isSunbit = doc => doc.languageId === 'goose' && doc.uri.scheme === 'file';
const isProjectInput = doc => isSunbit(doc) || (doc.uri.scheme === 'file' && ['bit.project', 'bit.lock'].includes(path.basename(doc.uri.fsPath)));

// What deactivation stops: the language server of the window, if one runs.
let stopOnDeactivate = async () => {};

async function activate(context) {
    const diagnostics = vscode.languages.createDiagnosticCollection('sunbit');
    const output = vscode.window.createOutputChannel('bit lang');
    const ownsLanguage = () => !vscode.extensions.getExtension('aardappel.goose-language');
    let languageOwner = ownsLanguage();
    async function updateContexts() {
        const config = configuration(vscode, vscode.window.activeTextEditor?.document.uri);
        await Promise.all([
            vscode.commands.executeCommand('setContext', 'sunbit.languageOwner', languageOwner),
            vscode.commands.executeCommand('setContext', 'sunbit.runKeys', languageOwner && config.get('useRunKeybindings', true))
        ]);
    }
    let disposed = false;
    let publication = 0;
    let reportedFailure = '';

    // The extension runs in one of two modes. With a compiler that serves an
    // editor (`bit lsp`), the language server analyzes the programs as they
    // are edited and answers the editor's queries; otherwise, and in an
    // untrusted workspace, the saved files are checked with `bit check`
    // (the check-on-save mode: the queue, the outline and the import links
    // below). `server` is the language server's state: off, starting or
    // running, with the setup it was started for.
    let server = { status: 'off' };
    // The check-on-save mode's subscriptions while it runs.
    let fallback;

    // What the last check of each entry file found: a failure with no source
    // location, or the number of errors, and whether sources changed since.
    let checked = new Map();
    // The status of the active file's entry, in the bottom status bar. With
    // the server: the errors it reports, over every file. Without: the last
    // check, marked stale once sources change, with a spinner while a new
    // check runs. Another entry's results never stand in for it.
    const checkStatus = vscode.window.createStatusBarItem('sunbit.check', vscode.StatusBarAlignment.Left, 4);
    checkStatus.name = 'bit lang: Check';
    function updateCheckStatus() {
        const doc = vscode.window.activeTextEditor?.document;
        if (!languageOwner || !vscode.workspace.isTrusted || doc?.languageId !== 'goose') { checkStatus.hide(); return; }
        checkStatus.command = 'sunbit.showOutput';
        checkStatus.backgroundColor = undefined;
        if (server.status !== 'off') {
            if (server.status === 'starting') {
                checkStatus.text = '$(sync~spin) bit lang: Starting';
                checkStatus.tooltip = 'Starting the bit lang server.';
            } else {
                let errors = 0;
                for (const [, items] of server.client.diagnostics || []) {
                    errors += items.filter(item => item.severity === vscode.DiagnosticSeverity.Error).length;
                }
                if (errors) {
                    checkStatus.text = `$(error) bit lang: ${errors} error${errors === 1 ? '' : 's'}`;
                    checkStatus.tooltip = 'The bit lang server reports errors. Click to open Problems.';
                    checkStatus.command = 'workbench.actions.view.problems';
                } else {
                    checkStatus.text = '$(check) bit lang';
                    checkStatus.tooltip = 'The bit lang server reports no errors. Click to open the bit lang output.';
                }
            }
            checkStatus.show();
            return;
        }
        const config = isSunbit(doc) ? settings(vscode, doc.uri) : undefined;
        const running = config && queue.jobs.has(config.file);
        const last = config && checked.get(config.file);
        if (running) {
            checkStatus.text = '$(sync~spin) bit lang: Checking';
            checkStatus.tooltip = last && !last.stale ? 'Checking again.' : 'Checking the saved files.';
        } else if (!last) {
            checkStatus.text = '$(circle-outline) bit lang';
            checkStatus.tooltip = config?.checkOnSave ? 'Not checked yet. Save to check.' : 'Not checked yet. Run bit lang: Check Program to check.';
        } else if (last.problem) {
            checkStatus.text = `$(warning) bit lang: ${last.problem.title}`;
            checkStatus.tooltip = `${last.problem.message.split('\n').slice(0, 6).join('\n')}\n\nClick to open the bit lang output.`;
            checkStatus.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
        } else if (last.errors > 0) {
            checkStatus.text = `$(error) bit lang: ${last.errors} error${last.errors === 1 ? '' : 's'}`;
            checkStatus.tooltip = 'The last bit lang check found errors. Click to open Problems.';
            checkStatus.command = 'workbench.actions.view.problems';
        } else {
            checkStatus.text = '$(check) bit lang';
            checkStatus.tooltip = 'The last bit lang check found no errors. Click to open the bit lang output.';
        }
        if (last?.stale && !running) {
            checkStatus.text += ' (stale)';
            checkStatus.tooltip = `Edited since this check; save to check again.\n\n${checkStatus.tooltip}`;
        }
        checkStatus.show();
    }

    // A result's diagnostics, built once when it lands, against the sources it
    // checked: a stale result keeps them as they were while files are edited.
    async function build(result) {
        const { config, error, output: text } = result;
        const lines = new Map();
        async function sourceLine(file, line) {
            if (!lines.has(file)) {
                const open = vscode.workspace.textDocuments.find(doc => doc.uri.fsPath === file);
                try {
                    const source = open ? open.getText() : Buffer.from(await vscode.workspace.fs.readFile(vscode.Uri.file(file))).toString('utf8');
                    lines.set(file, source.split(/\r?\n/));
                } catch { lines.set(file, []); }
            }
            return lines.get(file)[line];
        }
        // The diagnostics as data from a compiler with --diagnostics json, or
        // read from the text of one without.
        const parsed = result.diagnostics
            ? await parseJsonDiagnostics(result.diagnostics, config.cwd, sourceLine)
            : parseDiagnostics(text, config.cwd);
        output.appendLine(`> ${config.compiler} ${(result.args || argumentsFor('check', config)).map(arg => JSON.stringify(arg)).join(' ')}`);
        if (text.trim()) output.appendLine(text.trimEnd());
        // A failure with no source location is not an error on any line. It is
        // listed in Problems against the checked file at an empty range, so it
        // marks no text. It also goes to the status bar and the output channel.
        let problem;
        if (error && !parsed.some(item => item.severity === 'error')) {
            output.appendLine(error.message);
            const missing = error.code === 'ENOENT';
            const message = missing
                ? `bit lang compiler not found: ${config.compiler}. Set sunbit.compilerPath to the executable.`
                : error.killed ? `bit lang check exceeded ${config.timeout} ms or was terminated.`
                : failureMessage(text) || error.message;
            problem = { message, title: missing ? 'Compiler Not Found' : error.killed ? 'Check Timed Out' : 'Check Failed' };
            parsed.push({ file: config.file, line: 0, column: 0, empty: true, severity: 'warning', message: `bit lang check failed: ${message}`, related: [] });
            if (missing && reportedFailure !== message) {
                reportedFailure = message;
                void vscode.window.showWarningMessage(message);
            }
        } else if (!error) reportedFailure = '';
        const files = new Map();
        let errors = 0;
        for (const item of parsed) {
            const line = (await sourceLine(item.file, item.line)) ?? '';
            const start = item.column === undefined ? Math.max(0, line.search(/\S/)) : Math.min(item.column, line.length);
            const from = new vscode.Position(item.line, start);
            let range;
            if (item.empty) range = new vscode.Range(from, from);
            else if (item.endLine !== undefined) {
                // The range the compiler reports, ending one past its last character.
                const endLine = item.endLine === item.line ? line : (await sourceLine(item.file, item.endLine)) ?? '';
                const to = new vscode.Position(item.endLine, Math.min(item.endColumn, endLine.length));
                range = new vscode.Range(from, to.isBefore(from) ? from : to);
            } else {
                // Without one: the identifier at the column, or the line's text.
                const end = item.column === undefined ? line.length : Math.min(line.length, start + (line.slice(start).match(/^[A-Za-z_][A-Za-z0-9_]*/)?.[0].length || 1));
                range = new vscode.Range(item.line, start, item.line, Math.max(start, end));
            }
            const diagnostic = new vscode.Diagnostic(range, item.message,
                item.severity === 'warning' ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Error);
            diagnostic.source = 'bit lang';
            diagnostic.relatedInformation = item.related.map(frame => new vscode.DiagnosticRelatedInformation(
                new vscode.Location(vscode.Uri.file(frame.file), new vscode.Range(frame.line, frame.column ?? 0, frame.line, frame.column ?? 0)), frame.message));
            const entry = files.get(item.file) || [];
            if (entry.some(other => other.message === diagnostic.message && other.range.isEqual(range))) continue;
            entry.push(diagnostic);
            files.set(item.file, entry);
            if (diagnostic.severity === vscode.DiagnosticSeverity.Error) errors++;
        }
        return { files, problem, errors };
    }
    const built = new WeakMap();

    async function publish(results) {
        if (disposed) return;
        const generation = ++publication;
        const current = [...results.values()];
        for (const result of current) if (!built.has(result)) built.set(result, build(result));
        const found = await Promise.all(current.map(result => built.get(result)));
        if (disposed || generation !== publication) return;
        const grouped = new Map();
        checked = new Map();
        current.forEach((result, i) => {
            const { files, problem, errors } = found[i];
            checked.set(result.config.file, { problem, errors, stale: !!result.stale });
            for (const [file, items] of files) {
                const entry = grouped.get(file) || [];
                for (const diagnostic of items) {
                    if (!entry.some(other => other.message === diagnostic.message && other.range.isEqual(diagnostic.range))) entry.push(diagnostic);
                }
                grouped.set(file, entry);
            }
        });
        diagnostics.clear();
        diagnostics.set([...grouped].map(([file, items]) => [vscode.Uri.file(file), items]));
        updateCheckStatus();
    }

    const queue = new CheckQueue(runCompiler, results => {
        void publish(results).catch(error => output.appendLine(`Diagnostics: ${error.message}`));
    });
    const cwdOf = doc => vscode.workspace.getWorkspaceFolder(doc.uri)?.uri.fsPath || path.dirname(doc.uri.fsPath);
    const dirtyIn = cwd => vscode.workspace.textDocuments.some(doc => isProjectInput(doc) && doc.isDirty && cwdOf(doc) === cwd);

    function check(doc) {
        if (disposed || !fallback || !vscode.workspace.isTrusted || !isSunbit(doc) || doc.isDirty) return;
        const config = settings(vscode, doc.uri);
        if (config.checkOnSave && !dirtyIn(config.cwd)) void queue.schedule(config);
    }

    // Check the entry files of open documents in cwd (or everywhere), and drop
    // the results of entries no open document checks any more.
    function recheck(cwd) {
        if (!fallback) return;
        const entries = new Map();
        for (const doc of vscode.workspace.textDocuments) {
            if (!isSunbit(doc)) continue;
            const config = settings(vscode, doc.uri);
            if (config.checkOnSave && !entries.has(config.file)) entries.set(config.file, { doc, cwd: config.cwd });
        }
        queue.retain(file => entries.has(file));
        for (const entry of entries.values()) if (!cwd || entry.cwd === cwd) check(entry.doc);
    }

    // Sources in cwd were saved, closed or changed on disk: what was found
    // stays, stale, until rechecked.
    function refresh(cwd) {
        queue.stale(cwd);
        recheck(cwd);
    }

    // The check-on-save mode: the checks of saved files, the outline from a
    // lexical scan and the import links, which the server provides otherwise.
    function startFallback() {
        if (fallback || disposed) return;
        const watcher = vscode.workspace.createFileSystemWatcher('**/{*.goose,bit.project,bit.lock}');
        const changedOnDisk = async uri => {
            const cwd = settings(vscode, uri).cwd;
            // Filesystem notifications can arrive after a manual check of a just-
            // saved file. Do not cancel that check or erase its current results.
            let modified = Infinity;
            try { modified = (await vscode.workspace.fs.stat(uri)).mtime; } catch { /* Deleted file. */ }
            if (disposed || !fallback) return;
            // A stale result is already due to be replaced, so it does not count.
            const existing = [...queue.results.values(), ...queue.jobs.values()].filter(item => item.config.cwd === cwd && !item.stale);
            if (existing.length && existing.every(item => item.startedAt === undefined || item.startedAt > modified)) return;
            refresh(cwd);
        };
        fallback = vscode.Disposable.from(
            vscode.languages.registerDocumentSymbolProvider([{ language: 'goose', scheme: 'file' }, { language: 'goose', scheme: 'untitled' }], {
                provideDocumentSymbols(doc) {
                    return declarations(doc.getText()).map(item => new vscode.DocumentSymbol(item.name, item.detail,
                        vscode.SymbolKind[item.kind], new vscode.Range(doc.positionAt(item.rangeStart), doc.positionAt(item.rangeEnd)),
                        new vscode.Range(doc.positionAt(item.start), doc.positionAt(item.end))));
                }
            }),
            vscode.languages.registerDocumentLinkProvider({ language: 'goose', scheme: 'file' }, {
                async provideDocumentLinks(doc, token) {
                    const config = settings(vscode, doc.uri);
                    const dirs = stdlibDirectories(config);
                    const links = [];
                    for (const item of imports(doc.getText())) {
                        for (const candidate of importCandidates(item, doc.uri.fsPath, config.source, dirs)) {
                            if (token.isCancellationRequested) return [];
                            try {
                                const uri = vscode.Uri.file(candidate);
                                const stat = await vscode.workspace.fs.stat(uri);
                                if (!(stat.type & vscode.FileType.File)) continue;
                                const link = new vscode.DocumentLink(new vscode.Range(doc.positionAt(item.start), doc.positionAt(item.end)), uri);
                                link.tooltip = 'Open bit lang module';
                                links.push(link);
                                break;
                            } catch { /* Try the next location, as the compiler does. */ }
                        }
                    }
                    return links;
                }
            }),
            vscode.workspace.onDidOpenTextDocument(check),
            vscode.workspace.onDidSaveTextDocument(doc => {
                if (isProjectInput(doc)) refresh(cwdOf(doc));
            }),
            vscode.workspace.onDidChangeTextDocument(event => {
                if (isProjectInput(event.document) && event.contentChanges.length) queue.stale(cwdOf(event.document));
            }),
            vscode.workspace.onDidCloseTextDocument(doc => {
                if (isProjectInput(doc)) refresh(cwdOf(doc));
            }),
            watcher, watcher.onDidCreate(changedOnDisk), watcher.onDidChange(changedOnDisk), watcher.onDidDelete(changedOnDisk)
        );
        recheck();
        updateCheckStatus();
    }

    function stopFallback() {
        if (!fallback) return;
        fallback.dispose();
        fallback = undefined;
        queue.invalidate();
    }

    // --- the language server ---------------------------------------------

    async function stopServer() {
        const client = server.client;
        server.watcher?.dispose();
        server = { status: 'off' };
        if (client) {
            try { await client.stop(); } catch { /* It may be gone already. */ }
        }
        updateCheckStatus();
    }
    stopOnDeactivate = stopServer;

    async function startServer(setup, version) {
        await stopServer();
        if (disposed) return;
        const watcher = vscode.workspace.createFileSystemWatcher('**/{*.goose,bit.project,bit.lock}');
        const client = createClient(require('vscode-languageclient/node'), setup, output, watcher);
        const changedEntry = uri => {
            if (path.basename(uri.fsPath) === 'bit.project' &&
                JSON.stringify(serverSetup(vscode).entryFiles) !== JSON.stringify(setup.entryFiles)) void decide();
        };
        watcher.onDidCreate(changedEntry);
        watcher.onDidDelete(changedEntry);
        server = { status: 'starting', client, watcher, setup, version };
        updateCheckStatus();
        output.appendLine(`> ${setup.compiler} ${setup.args.map(arg => JSON.stringify(arg)).join(' ')}  (language server, protocol ${version})`);
        try {
            await client.start();
            if (server.client !== client) return;
            server.status = 'running';
        } catch (error) {
            if (server.client !== client) return;
            output.appendLine(`The bit lang server did not start: ${error.message}`);
            watcher.dispose();
            server = { status: 'off' };
            void vscode.window.showWarningMessage(`The bit lang server did not start (${error.message}); checking saved files instead. See the bit lang output.`);
            startFallback();
        }
        updateCheckStatus();
    }

    // Which mode runs: the server where the settings ask for one, the
    // workspace is trusted and the compiler serves an editor, else the checks
    // of saved files. Decided again when that may have changed: the settings,
    // the folders, the workspace's trust, a restart. A server already running
    // for the same setup stays.
    let deciding = Promise.resolve();
    function decide(restart = false) {
        deciding = deciding.then(async () => {
            if (disposed) return;
            if (!languageOwner) {
                stopFallback();
                await stopServer();
                return;
            }
            const setup = serverSetup(vscode);
            const version = vscode.workspace.isTrusted && setup.enabled ? await probe(setup.compiler, setup.cwd) : undefined;
            if (disposed) return;
            if (!version) {
                await stopServer();
                startFallback();
                return;
            }
            if (!restart && server.client && JSON.stringify(server.setup) === JSON.stringify(setup)) return;
            stopFallback();
            await startServer(setup, version);
        }).catch(error => output.appendLine(`Language server: ${error.message}`));
        return deciding;
    }

    // The document a command acts on, the active editor's or the one at
    // `uri`, saved with the open bit lang files of its folder.
    async function savedDocument(uri) {
        const pick = async () => uri
            ? vscode.workspace.openTextDocument(uri).then(doc => doc, () => undefined)
            : vscode.window.activeTextEditor?.document;
        const doc = await pick();
        if (!doc || doc.languageId !== 'goose') return undefined;
        if (!vscode.workspace.isTrusted) {
            void vscode.window.showWarningMessage('Trust this workspace to run the bit lang compiler.');
            return undefined;
        }
        if (doc.isUntitled && !await doc.save()) return undefined;
        const active = await pick();
        if (!active || !isSunbit(active)) return undefined;
        return await saveInputs(cwdOf(active)) ? active : undefined;
    }

    async function saveInputs(cwd) {
        for (const open of vscode.workspace.textDocuments) {
            if (isProjectInput(open) && open.isDirty && cwdOf(open) === cwd && !await open.save()) return false;
        }
        return true;
    }

    function folderTarget(folder, action) {
        if (!folder) return undefined;
        const config = settings(vscode, folder.uri, { action }, folder);
        return config.file !== folder.uri.fsPath ? vscode.Uri.file(config.file) : undefined;
    }

    function makeTask(definition, uri, scope, name) {
        if (!vscode.workspace.isTrusted || uri.scheme !== 'file') return undefined;
        const config = settings(vscode, uri, definition, typeof scope === 'object' ? scope : undefined);
        const titles = { check: 'Check Program', run: 'Run with JIT', build: 'Build Executable', generateC: 'Generate C', test: 'Run Project Tests' };
        if (!titles[definition.action]) return undefined;
        const test = definition.action === 'test';
        if (test && (!config.project || (definition.backend !== undefined && !['jit', 'native'].includes(definition.backend)))) return undefined;
        const args = argumentsFor(definition.action, config, test ? definition : {});
        const executionOptions = { cwd: config.cwd };
        if (test && config.stdlib) executionOptions.env = { GOOSE_STDLIB: config.stdlib };
        const identity = { ...definition, type: 'sunbit' };
        if (!config.project) identity.file = config.file;
        const task = new vscode.Task(identity,
            scope || config.workspaceFolder || vscode.TaskScope.Workspace,
            name || titles[definition.action], 'bit lang',
            new vscode.ProcessExecution(config.compiler, args, executionOptions), '$sunbit');
        // VS Code reserves isDefault for tasks.json. Contribute JIT as our only
        // build task; explicit Check/Generate C tasks remain in Tasks: Run Task.
        if (languageOwner && definition.action === 'run') task.group = vscode.TaskGroup.Build;
        if (test) task.group = vscode.TaskGroup.Test;
        task.presentationOptions = { reveal: vscode.TaskRevealKind.Always, panel: vscode.TaskPanelKind.Dedicated, clear: true };
        return task;
    }

    // Build a fresh executable for each session, including when two windows
    // debug the same target. LLDB needs its executable and symbols until exit.
    async function debugProgram(config, noDebug = false) {
        const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'sunbit-debug-'));
        const program = path.join(dir, process.platform === 'win32' ? 'program.exe' : 'program');
        const cleanup = () => fs.rm(dir, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 })
            .catch(error => output.appendLine(error.message));
        let listener;
        let started = false;
        try {
            const args = argumentsFor('buildDebug', { ...config, output: program });
            await execFile(config.compiler, args, { cwd: config.cwd, windowsHide: true, maxBuffer: 8 * 1024 * 1024 });
            if (!vscode.workspace.isTrusted) return;
            listener = vscode.debug.onDidTerminateDebugSession(session => {
                if (session.configuration.program === program) {
                    listener.dispose();
                    void cleanup();
                }
            });
            started = await vscode.debug.startDebugging(config.workspaceFolder, {
                type: 'lldb-dap', request: 'launch', name: 'Debug ' + path.basename(config.cwd),
                program, cwd: config.cwd, args: config.runArguments
            }, { noDebug });
        } catch (error) {
            output.appendLine([error.stdout, error.stderr].filter(Boolean).join('\n') || error.message);
            output.show(true);
        } finally {
            if (!started) {
                listener?.dispose();
                await cleanup();
            }
        }
    }

    const runStatus = vscode.window.createStatusBarItem('sunbit.run', vscode.StatusBarAlignment.Left, 5);
    runStatus.name = 'bit lang: Run with JIT';
    runStatus.text = '$(play) Run';
    runStatus.tooltip = 'Compile and run bit lang with the JIT';
    runStatus.command = 'sunbit.run';
    function updateRunStatus() {
        if (languageOwner && vscode.workspace.isTrusted && vscode.window.activeTextEditor?.document.languageId === 'goose') runStatus.show();
        else runStatus.hide();
    }

    const jitLaunch = { type: 'sunbit', request: 'launch', name: 'bit lang: Run with JIT', noDebug: true };
    const launchConfigurations = () => [{ ...jitLaunch },
        { type: 'sunbit', request: 'launch', name: 'bit lang: Debug Program with LLDB', mode: 'native' }];
    // The JIT runs in a task terminal. Native launches delegate to LLVM's adapter.
    const launchProvider = {
        provideDebugConfigurations: launchConfigurations,
        resolveDebugConfiguration(_folder, config) {
            return { ...jitLaunch, ...config, noDebug: config.mode === 'native' ? config.noDebug : true };
        },
        async resolveDebugConfigurationWithSubstitutedVariables(folder, config) {
            if (!vscode.workspace.isTrusted) return undefined;
            if (config.request !== 'launch') {
                void vscode.window.showErrorMessage('Choose a launch configuration to run a bit lang program.');
                return undefined;
            }
            const active = vscode.window.activeTextEditor?.document;
            let uri;
            if (config.program) {
                const file = config.program;
                const base = folder?.uri.fsPath || (active?.uri.scheme === 'file' ? path.dirname(active.uri.fsPath) : undefined);
                if (!base && !path.isAbsolute(file)) {
                    void vscode.window.showErrorMessage('Open a workspace folder or use an absolute bit lang program path.');
                    return undefined;
                }
                uri = vscode.Uri.file(absolute(file, base || path.dirname(file), active?.uri.fsPath || ''));
            } else if (active?.languageId === 'goose' && (!folder || cwdOf(active) === folder.uri.fsPath)) {
                uri = (await savedDocument())?.uri;
            } else uri = folderTarget(folder, 'run');
            if (!uri) {
                void vscode.window.showErrorMessage('Open a project or a bit lang file, or set sunbit.entryFile.');
                return undefined;
            }
            const definition = { type: 'sunbit', action: 'run' };
            if (config.program) definition.file = uri.fsPath;
            const target = settings(vscode, uri, definition, folder);
            if (!await saveInputs(target.cwd)) return undefined;
            if (config.program) {
                const sourceFolder = vscode.workspace.getWorkspaceFolder(uri)?.uri.fsPath || path.dirname(uri.fsPath);
                if (sourceFolder !== target.cwd && !await saveInputs(sourceFolder)) return undefined;
            }
            if (config.mode === 'native') await debugProgram(target, config.noDebug);
            else await vscode.tasks.executeTask(makeTask(definition, uri, folder));
            return undefined;
        }
    };

    context.subscriptions.push(
        diagnostics, output, runStatus, checkStatus,
        { dispose() { disposed = true; stopFallback(); queue.invalidate(); void stopServer(); } },
        vscode.window.onDidChangeActiveTextEditor(() => { updateRunStatus(); updateCheckStatus(); }),
        vscode.languages.onDidChangeDiagnostics(() => { if (server.status !== 'off') updateCheckStatus(); }),
        vscode.workspace.onDidGrantWorkspaceTrust(() => { updateRunStatus(); updateCheckStatus(); void decide(); }),
        vscode.debug.registerDebugConfigurationProvider('sunbit', launchProvider),
        vscode.debug.registerDebugConfigurationProvider('sunbit', { provideDebugConfigurations: launchConfigurations }, vscode.DebugConfigurationProviderTriggerKind.Dynamic),
        vscode.commands.registerCommand('sunbit.showOutput', () => output.show()),
        vscode.commands.registerCommand('sunbit.restartServer', () => decide(true)),
        vscode.commands.registerCommand('sunbit.debug', async () => {
            const doc = await savedDocument();
            if (doc) await debugProgram(settings(vscode, doc.uri));
        }),
        vscode.commands.registerCommand('sunbit.check', async () => {
            const doc = await savedDocument();
            if (!doc) return;
            // With the server checking the program as it is edited, an explicit
            // check shows the compiler's whole output in a terminal.
            if (!languageOwner || server.status !== 'off') {
                await vscode.tasks.executeTask(makeTask({ type: 'sunbit', action: 'check' }, doc.uri));
                return;
            }
            const completed = await queue.schedule(settings(vscode, doc.uri), 0);
            if (completed) output.show(true);
        }),
        // The server's code lens above a `main` passes its file's URI, as a
        // string: that file runs. The editor title's play button passes its
        // resource, which runs as the active file does, the entry file
        // standing for it where sunbit.entryFile sets one.
        vscode.commands.registerCommand('sunbit.run', async target => {
            const uri = typeof target === 'string' ? vscode.Uri.parse(target) : undefined;
            const doc = await savedDocument(uri);
            if (!doc) return;
            const definition = { type: 'sunbit', action: 'run' };
            if (uri) definition.file = doc.uri.fsPath;
            await vscode.tasks.executeTask(makeTask(definition, doc.uri));
        }),
        ...['build', 'generateC'].map(action => vscode.commands.registerCommand(`sunbit.${action}`, async () => {
            const doc = await savedDocument();
            if (doc) await vscode.tasks.executeTask(makeTask({ type: 'sunbit', action }, doc.uri));
        })),
        // The server's code lens above a generic function: its
        // specializations, one per line.
        vscode.commands.registerCommand('sunbit.showInstantiations', (name, lines) => {
            if (Array.isArray(lines)) void vscode.window.showQuickPick(lines, { title: `Instantiations of ${name}` });
        }),
        vscode.tasks.registerTaskProvider('sunbit', {
            provideTasks() {
                if (!vscode.workspace.isTrusted) return [];
                const doc = vscode.window.activeTextEditor?.document;
                const folders = vscode.workspace.workspaceFolders || [];
                const active = doc && isSunbit(doc) ? doc.uri : undefined;
                const owner = active && vscode.workspace.getWorkspaceFolder(active);
                const tasks = active && !owner ? ['run', 'check', 'build', 'generateC'].map(action => makeTask({ action }, active)) : [];
                for (const folder of folders) {
                    const tests = makeTask({ action: 'test' }, folder.uri, folder);
                    if (tests) tasks.push(tests);
                    for (const action of ['run', 'check', 'build', 'generateC']) {
                        const uri = folder.uri.fsPath === owner?.uri.fsPath ? active : folderTarget(folder, action);
                        if (uri) tasks.push(makeTask({ action }, uri, folder));
                    }
                }
                return tasks;
            },
            resolveTask(task) {
                if (!vscode.workspace.isTrusted) return undefined;
                const folder = typeof task.scope === 'object' ? task.scope : undefined;
                const active = vscode.window.activeTextEditor?.document;
                const base = folder?.uri.fsPath;
                const file = task.definition.file;
                const uri = file && base && !file.includes('${file}')
                    ? vscode.Uri.file(absolute(file, base, ''))
                    : active && isSunbit(active) && (!base || cwdOf(active) === base) ? active.uri
                    : !file ? folderTarget(folder, task.definition.action) : undefined;
                if (!uri) return undefined;
                const resolved = makeTask(task.definition, uri, task.scope, task.name);
                if (resolved) {
                    resolved.definition = task.definition;
                    resolved.presentationOptions = task.presentationOptions;
                    if (task.group) resolved.group = task.group;
                    resolved.problemMatchers = task.problemMatchers.length ? task.problemMatchers : ['$sunbit'];
                    resolved.runOptions = task.runOptions;
                }
                return resolved;
            }
        }),
        // Results checked with other settings or workspace folders no longer
        // apply, and the server may be wanted, or wanted otherwise.
        vscode.workspace.onDidChangeConfiguration(event => {
            if (!event.affectsConfiguration('sunbit') && !event.affectsConfiguration('goose')) return;
            void updateContexts();
            if (fallback) { queue.invalidate(); recheck(); }
            void decide();
        }),
        vscode.extensions.onDidChange(() => {
            const next = ownsLanguage();
            if (next === languageOwner) return;
            languageOwner = next;
            void updateContexts();
            updateRunStatus();
            updateCheckStatus();
            void decide();
        }),
        vscode.workspace.onDidChangeWorkspaceFolders(() => {
            if (fallback) { queue.invalidate(); recheck(); }
            void decide();
        }),
        // A bit lang file opened without a folder decides the server's working
        // directory: the first one starts the server.
        vscode.workspace.onDidOpenTextDocument(doc => {
            if (isSunbit(doc) && !vscode.workspace.workspaceFolders?.length && server.status === 'off') void decide();
        })
    );
    await updateContexts();
    if (!languageOwner) output.appendLine('Goose provides language services in this workspace. Disable the Goose extension for this workspace and reload to use the bit lang server.');
    updateRunStatus();
    updateCheckStatus();
    await decide();
    return { server: () => server };
}

function deactivate() {
    return stopOnDeactivate();
}

module.exports = { activate, deactivate };
