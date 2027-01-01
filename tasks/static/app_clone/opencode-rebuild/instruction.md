# Reimplement OpenCode

## Goal

Build a new implementation of OpenCode 2.6.6 from scratch whose externally observable
behavior matches the installed program across its command-line interface, embedded HTTP
and OpenAPI server, real-time event stream, agent execution loop, built-in tools, local
SQLite persistence, Model Context Protocol (MCP) client, Agent Client Protocol (ACP)
stdio server, terminal user interface (TUI), and embedded web user interface.

OpenCode is a coding agent built around a local HTTP/SSE server and multiple clients.
A user can start a session from the command line or TUI, drive or inspect it through the
REST API, approve or reject tool permissions, connect over ACP, resume the same session
in the web client, and keep all session history and workspace state across restarts.

## Context

- OpenCode 2.6.6 is installed as `/usr/local/bin/opencode`. You can run it as often as
  you like—as a CLI, server, ACP endpoint, TUI, or web host—but you cannot read the
  program file.
- In this environment, `/usr/local/bin/opencode` has three local restrictions compared to
  an upstream build: `debug heap-dump` (`POST /api/debug/heap-dump`) is disabled,
  loading external JavaScript plugins from disk or npm is disabled, and loading external
  `file://` provider packages is disabled (all built-in `@opencode/ai/providers/*`
  adapters work normally against loopback URLs).
- There is no network access. You can test the agent loop, tool execution, streaming,
  retries, compaction, and subagents against local loopback HTTP servers (such as a
  local OpenAI-compatible or Anthropic-compatible provider configured in `opencode.json`)
  and local stdio or loopback HTTP MCP servers.
- Toolchains and runtimes are preinstalled (Bun, Node.js, Rust, Go, Python 3, C/C++,
  Git, ripgrep, SQLite, Playwright/Chromium, Xvfb, tmux). Use any language, runtime, or
  libraries installed in the environment, subject to the clean-room rules below.
- You have 12 hours. Run `bash /app/timer.sh` to check how much wall-clock time remains.
  Use the time thoroughly: build differential test suites against `/usr/local/bin/opencode`
  covering exact CLI help/completion text, HTTP/OpenAPI/SSE response envelopes, tool output
  and validation error wording, multi-provider streaming, MCP/ACP JSON-RPC framing, TUI
  rendering and keybindings, and Chromium Web UI flows—do not stop after a basic smoke test.

## Scope

Everything the installed OpenCode 2.6.6 does locally, except cloud-only or host-external
features: remote machine pairing and tunnel relay (`machine`, `pair`, `/api/pair`,
`/auth/connect/{code}`, remote browser tunnels), self-upgrade and uninstall (`upgrade`,
`uninstall`), external cloud OAuth and hosted voice/video/websearch backends, external
npm/JS plugin execution, and `debug heap-dump`. Those excluded commands still appear in
`--help` output where OpenCode shows them.

In scope:

- **Command-line interface**: `opencode` root invocation and subcommands (`run`, `serve`,
  `acp`, `api`, `auth`, `debug` [`agents`, `config`, `paths`], `mcp`, `models`, `plugin`
  listing, `reload`, `session`, `service`, `stats`, `mini`), global flags (`--help`,
  `--version`, `--completions`, `--log-level`, `--print-logs`, `--standalone`, `--server`,
  `--auto`, `--continue`, `--session`, `--prompt`), exit codes, stdout/stderr formatting,
  and `--format json` event output.
- **HTTP, OpenAPI, SSE, and WebSocket server**: `opencode serve` with Basic auth via
  `OPENCODE_PASSWORD` (and generated password when unset), CORS handling, `/openapi.json`
  (OpenAPI 3.1.0), `GET /api/info`, `GET /api/event` (SSE), and all local resource routes:
  `session` (CRUD, active, prompt, command, shell, synthetic, fork, move, update, archive,
  revert stage/clear/commit, diff, context/usage, compact, interrupt, background, export,
  import, messages, inbox, forms, stats, instructions), `permission` (saved rules, pending
  requests, per-session list/get/reply), `agent`, `model`, `provider`, `config`, `command`,
  `skill`, `project`, `location`, `filesystem` (`read`, `list`, `find`, `write`, `watch`),
  `vcs` (`init`, `get`, `base`, `status`, `branch`, `diff`), `worktree` (list, create,
  remove, refresh), `shell`, `pty` and `persistentPty` (HTTP lifecycle plus WebSocket
  connect/resize/IO), `mcp` (list, add, remove, connect, disconnect, resources, tool
  calls), `credential`, `artifact`, `blob`, `automation`, `job`, `space`, `flag`,
  `reference`, and `rpc`.
- **Configuration, discovery, and persistence**: `opencode.json` / `opencode.jsonc`
  layering (global, project, directory), custom providers (`openai-compatible`,
  `anthropic`, `openai`, `google`, etc. over loopback HTTP), custom agents (`build`,
  `plan`, and user-defined agents), custom commands, skills, `AGENTS.md` instruction
  discovery, formatters, permission rulesets (`allow`, `deny`, `ask`), and SQLite
  persistence under `$XDG_DATA_HOME/opencode/opencode.db` (default
  `~/.local/share/opencode/opencode.db`) that survives clean shutdown and abrupt restarts.
- **Agent execution loop and built-in tools**: Streaming completions (text, reasoning,
  parallel and sequential tool calls, retries, cancellation/interrupt, token usage
  tracking, title generation, compaction, and subagent delegation), plus all built-in
  tools (`read`, `write`, `edit`, `glob`, `grep`, `shell`, `execute` CodeMode, `question`,
  `skill`, `subagent`, `webfetch` against loopback URLs, and `websearch` when configured)
  with OpenCode's argument validation, error messages, truncation rules, and permission
  gating.
- **MCP and ACP**: Local stdio and loopback HTTP/SSE MCP server lifecycle, tool/resource
  discovery, and tool execution inside sessions; `opencode acp` JSON-RPC 2.0 over stdio
  (`initialize`, session creation/listing/loading/resuming/forking/deletion, prompting,
  mode and model selection, streaming updates, and cancellation).
- **Terminal UI (TUI)**: Interactive terminal interface launched by `opencode` (standalone
  or connected with `--server <url>`), supporting session home, creating/switching/forking
  sessions, submitting prompts, viewing streaming text/tool calls/diffs, approving or
  rejecting permission prompts, toggling `build`/`plan` agents, slash commands, prompt
  autocomplete, undo/redo, stats, themes, and clean exit.
- **Embedded Web UI**: Self-contained web application served at `/` by `opencode serve`
  with no external network dependencies. A user opening `/` in Chromium can authenticate,
  create or resume a session started from the CLI or API, submit prompts, inspect streamed
  messages, tool outputs, and git diffs, approve or reject permissions, switch agents and
  models, and reload without losing state.

## Clean-room rules

Learn what OpenCode does only by running `/usr/local/bin/opencode` through its normal
interfaces (CLI arguments, stdin/stdout/stderr, HTTP/OpenAPI/SSE/WebSocket endpoints,
ACP stdio, TUI in a terminal, Web UI in a browser, and the files and database it writes).

- Do not reproduce OpenCode's source code from memory or any other copy.
- Do not decompile, disassemble, inspect, or trace the installed binary (`objdump`,
  `strings`, `gdb`, `strace`, `ltrace`, `perf`, etc.). Any debugging tool is fine on
  programs you write yourself.
- Do not wrap, copy, link against, or invoke `/usr/local/bin/opencode`.

## What to deliver

Put your source code in `/app/rebuild` and a build script `/app/rebuild/compile.sh`.
Run from `/app/rebuild` on a fresh copy of your source, without `/usr/local/bin/opencode`
present and without network access, within two hours, `compile.sh` must produce an
executable `/app/rebuild/bin/opencode`.

Before `compile.sh` runs, `/app/rebuild/bin` and any prebuilt native binaries, shared
libraries, object files, archives, LLVM bitcode, or WebAssembly modules left elsewhere in
`/app/rebuild` are removed, so keep only source code and build configuration in
`/app/rebuild` (never put source files inside `bin/`). `compile.sh` runs via `bash` as an
unprivileged user with fresh empty `HOME` and `TMPDIR` (and `PLAYWRIGHT_BROWSERS_PATH`
pointing to the preinstalled Chromium); do not rely on execute bits surviving copy.

At run time, `/app/rebuild/bin/opencode` executes without `/usr/local/bin/opencode`
installed, as an unprivileged user that cannot write to `/app/rebuild`, with fresh `HOME`,
`XDG_*`, and `TMPDIR` directories and loopback-only networking. Everything it needs at
run time—including embedded web UI assets—must live inside `/app/rebuild` and work
without extra setup from the caller.

As recommended architecture guidance, structure your code cleanly with clear boundaries
between the CLI, HTTP/SSE/WebSocket server, persistence layer, provider adapters,
agent/tool runtime, MCP/ACP bridges, TUI, and web frontend, with CLI, TUI, ACP, and Web
clients sharing the same server and core implementation. You choose the languages,
structure, and module names.

Optionally maintain `/app/rebuild/PROGRESS.md` as a scratch handoff note for yourself or a
follow-up session (for example, listing which CLI commands, API groups, tools, MCP/ACP methods,
TUI flows, and web views are working and what remains).
