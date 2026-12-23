# opencode-rebuild (Feasibility & Initial Task Design)

Author notes; not shipped. Proposal and empirical feasibility study on independent branch
`adnan/opencode-rebuild` for a ProgramBench-style, maximum-coverage clean-room rebuild of
[OpenCode](https://github.com/anomalyco/opencode) **`v2.6.6`** (MIT, released 2026-12-20).

**Feasibility verdict (2026-12-21): HIGHLY FEASIBLE — STRONGEST CANDIDATE IN THE CODING-AGENT CATEGORY.**
All core technical, security, build, and coverage prerequisites were executed live inside
`--network none` Linux containers (`opencode-probe:v2.6.6` and `opencode-src-probe:v2.6.6`):
- **0.25 s** offline cold boot of `opencode serve` with **0 external network calls**.
- **7 s offline source build** (`bun run script/build.ts --single --skip-install --skip-web-ui --skip-ripgrep`
  under `--network none`) producing a 229 MB standalone Linux binary (trimmed TS oracle source
  tarball ~17 MB, or ~6 MB without share-music MP3s).
- **Verified airtight lockdown (before-and-after adversarial proof):**
  - Stock `v2.6.6` under `chmod 2711` (`root:goldexec`) passed 6/6 OS checks (`exec_works`,
    `read_blocked`, `copy_blocked`, `ld_preload_ignored`, `/proc/<pid>/maps` and `/mem` blocked),
    **but** leaked its full bundled JS source through three built-in app features:
    (1) `.opencode/plugins/exfil.js` dumped `/$bunfs/root/chunk-*.js` in-process,
    (2) `providers.*.package = "file:///..."` executed arbitrary JS in-process, and
    (3) `opencode debug heap-dump` wrote a 28.3 MB `.heapsnapshot` containing internal symbols.
  - Applying a **3-point Stage 1 lockdown patch** (`scripts/feasibility/apply_lockdown_patch.py`:
    `server/src/handlers/debug.ts`, `plugin/src/source.ts` [covering both server and TUI], and
    `core/src/provider.ts`) and rebuilding offline in **7 s** blocked **all 4 adversarial vectors**
    while preserving 100% of in-scope CLI, tool, API, SSE, TUI, and ACP functionality.
- **100% byte-identical 2-run determinism** verified on a multi-turn scripted-LLM agent loop
  (`read` -> `edit` -> `write` -> `grep` -> `shell`, 5 LLM turns) at a canonical workspace path.
- **Every surface runs offline (including CPU-only Web UI):** 175 OpenAPI paths / 217 operations /
  648 schemas (`GET /openapi.json`), 34 SQLite tables surviving server restart, **48 unique SSE
  event types** on `/api/event`, **55/59** API probes 2xx (with `session.import` returning 409 on
  duplicate ID), all 12 built-in tools + CodeMode + subagent + loopback `webfetch` + 429 retry,
  live interactive permission ask/reply (`{"decision": "once"}`), `opencode acp` JSON-RPC 2.0,
  PTY-driven TUI (`9,068–9,474` B), and self-contained offline Web UI (`/` + `app_bg.wasm` with
  built-in `cpu_canvas.js` / `CanvasRenderingContext2D` fallback for CPU-only Chromium).
- **Exact first-party V8 line coverage proven (`NODE_V8_COVERAGE` + Bun external sourcemap):**
  `Bun.build({ target: "node", sourcemap: "external", minify: false })` builds the instrumented
  Node ESM bundle in **5.4 s** offline. A **single 60-second baseline probe** (`probe_high_coverage_suite.py`)
  already achieved **`77,901 / 253,753` first-party TypeScript lines (`30.7%`, `1,187 / 1,821` files)**—including
  **`44.8%` of `packages/core` (`43,034 / 96,075`)**, **`71.0%` of `schema`**, **`55.3%` of `protocol`**,
  **`52.0%` of `codemode`**, and **`49.8%` of `util`**—with a clear, mechanical path to **65–75%+**
  once TUI sessions (`tui` currently 9.6% of 69.5k lines), multi-provider wire protocols (`ai` 23.7%
  of 24.1k lines), and the remaining ~160 OpenAPI endpoints are exercised.

---

## Target release & codebase inventory (`v2.6.6`, MIT)

Release: `anomalyco/opencode` tag `v2.6.6` (2026-12-20), MIT license.
Linux release binaries (verified via upstream `SHA256SUMS`):
- `opencode-linux-x64.tar.gz` (`130,344,867` B, sha256 `66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e`)
- `opencode-linux-arm64.tar.gz` (`128,178,443` B, sha256 `503b9673ef2d38ff0ac9253388b9eb51a239d7d11af2fc8388d9872e0a67bba2`)

First-party source and upstream test inventory at tag `v2.6.6` (from GitHub recursive tree):

| Package | First-party src files | Upstream test files | In-scope role |
| --- | ---: | ---: | --- |
| `packages/core` | 628 | 517 | Agent loop, 12 built-in tools, CodeMode, permissions, SQLite/Drizzle (34 tables), config, providers, MCP, skills, VCS, worktree, PTY, blobs, artifacts, automations, jobs |
| `packages/tui` | 323 | 264 | Interactive `@opentui/solid` terminal UI (home, prompt, timeline, dialogs, keybinds, themes, undo/redo, stats) |
| `packages/ai` | 309 | 264 | Provider wire adapters (OpenAI-compatible, OpenAI, Anthropic, Google, etc., streaming, retries, usage) |
| `packages/cli` | 124 | 74 | 18 CLI subcommands, global flags, ACP bridge, embedded Web UI archive host |
| `packages/server` | 74 | 81 | HTTP/OpenAPI 3.1.0 server (175 paths, 217 ops), Basic auth, CORS, SSE `/api/event`, WebSocket PTY |
| `packages/schema` | 118 | 21 | Effect schemas (648 OpenAPI schemas) |
| `packages/protocol` | 52 | 6 | Typed HttpApi route groups |
| `packages/client` | 35 | 33 | Typed client/RPC contract |
| `packages/util` | 50 | 25 | Shared utilities |
| `packages/codemode` | 15 | 11 | Sandboxed script execution tool (`execute`) |
| `packages/plugin` / `plugin-browser` | 86 | 12 | Plugin discovery/listing (external JS execution disabled in agent image) |
| `packages/desktop` (embedded Web UI) | 2,767 | 0 | Rust/WASM (`app_bg.wasm`) + Web UI served offline from `/` |
| `packages/cli-rs` / `ai-rs` | 752 | 3 | Experimental Rust CLI preview (not shipped in `opencode` v2.6.6 binary; out of scope) |

---

## Task design dimensions

### 1. Novelty
- **What it adds:** A full multi-surface, stateful, streaming AI coding-agent rebuild where a
  single binary serves **six interacting interfaces** (CLI, 217-op OpenAPI/SSE/WebSocket server,
  12-tool + MCP + CodeMode agent runtime, ACP JSON-RPC stdio server, interactive TUI, and
  embedded browser Web UI) backed by a 34-table SQLite database and cross-surface session handoff.
- **Comparison with closest public benchmarks & repository tasks:**
  - **[ProgramBench](https://programbench.com/tasks/) (`arXiv 2605.03546`):** Covers 200 CLI,
    library, and simple TUI tools (e.g., PROJ, compilers, utilities). It contains **no coding
    agent**, no HTTP/SSE/WebSocket client-server architecture, no mock-LLM tool loop, no MCP/ACP
    protocol, and no browser GUI grading.
  - **[Doc2Harness](https://www.geyuyao.com/doc2harness/):** Asks models to build a coding-agent
    harness from a written specification and an interface skeleton (using OpenCode only as the
    builder harness to run the solver). `opencode-rebuild` differs materially in three ways:
    (1) **clean-room behavioral parity against a real production binary** rather than a synthetic
    written spec; (2) **full client-server + protocol surface** (217 OpenAPI routes, SSE event
    bus, WebSocket PTY, ACP JSON-RPC, MCP stdio/HTTP, SQLite persistence, Git worktrees,
    interactive TUI, and embedded Web UI); and (3) **cross-surface continuity** (sessions
    created in CLI/TUI must be controllable via HTTP API, resumable in the Web UI, and intact
    after server restart).
  - **[MirrorCode](https://arxiv.org/abs/2606.30182) & [SciProgramBench](https://arxiv.org/abs/2612.26678):**
    Unverified full task lists during this probe (flagged as comparison gap to verify before PR);
    neither targets a multi-surface coding agent with TUI + Web UI + ACP + MCP + SSE.
  - **Existing `tasks/static/app_clone/` tasks in this repository:**
    - `openscad-rebuild`, `gmsh-rebuild`, `calculix-rebuild`, `openfoam-rebuild`, `kicad-rebuild`,
      `godot-rebuild`: Desktop CAD/CAE/EDA/game engines (C++/Qt/OpenGL/Vulkan). None tests
      streaming HTTP/SSE/WebSocket protocols, JSON-RPC agent protocols (ACP/MCP), LLM provider
      wire handling, or dual TUI + Web UI surfaces.
    - `backoffice-server-rebuild`: Pure HTTP REST backend with an existing client provided; no
      CLI, no agent/tool runtime, no PTY/WebSocket, no TUI, and no web UI to rebuild.
    - `penpot-rebuild` (in progress on sibling branch): Multi-container collaborative design web
      app (Postgres + Valkey + Clojure). OpenCode is a single-binary local-first coding agent
      with CLI + TUI + Web + ACP + MCP + PTY + Git worktrees + SQLite.
- **Uncertainties & next validation:** Verify exact task lists of MirrorCode and SciProgramBench
  for any coding-agent overlap before moving past proposal stage.

### 2. Verifiability
- **Observable evidence without an external oracle:** Every behavior can be verified directly
  against stock `opencode v2.6.6` in a fresh separate verifier container using **deterministic
  local loopback fixtures**:
  1. **Scripted Mock LLM Servers** (OpenAI-compatible `/v1/chat/completions`, OpenAI Responses,
     Anthropic `/v1/messages`, plus fault injection: 429/500 retries, malformed JSON tool args,
     streaming mid-chunk disconnects, reasoning/thinking deltas, parallel tool calls, context
     overflow triggering compaction).
  2. **Deterministic Local MCP Servers** (stdio JSON-RPC 2.0 and loopback HTTP/SSE exposing
     tools and resources).
  3. **Canonical Git Repositories & Worktrees** at fixed workspace paths (eliminating temp-path
     nondeterminism—already proven byte-identical across 2 runs!).
  4. **Real PTY & WebSocket Clients** driving `/api/pty` and `/api/experimental/persistent-pty`.
  5. **ACP JSON-RPC Client** driving `opencode acp` over stdio.
  6. **PTY-Driven TUI Harness** (VT100 terminal emulator like `pyte` capturing rendered frames
     and testing keybinds/dialogs/permissions/undo/redo) + **Playwright** deterministic checks
     on the embedded Web UI (`/`).
  7. **Side-by-side CUA Rubric (`cua-verify`)** over interactive TUI (in X11 terminal) and
     embedded Web UI (in Chromium) sessions.
- **High-Coverage Strategy (targeting 65–75%+ line coverage of in-scope first-party TS):**
  Unlike C++ GUI engines where huge rendering/GPU/platform paths stay unexercised, OpenCode's
  in-scope backend (`packages/{core,server,protocol,cli,tui,client,schema,ai,util,codemode}`)
  is pure TypeScript running on Bun/Node, and **nearly every branch is reachable via loopback
  HTTP + scripted LLM + local Git + local MCP + PTY + Playwright**.
  We will measure coverage quantitatively using **`NODE_V8_COVERAGE` + Vite sourcemaps (`c8`)**
  on `packages/cli` (`build:node --bundle-only`) across all deterministic families, then iterate
  using `app-clone/SKILL.md`'s coverage-driven loop: inspect uncovered modules/branches by
  subsystem, trace each back to a user-reachable CLI/API/TUI/Web action, add targeted cases
  (deriving private variations inspired by the 1,465 MIT upstream test files), and verify 100%
  2-run stability on stock `opencode v2.6.6`.
- **Uncertainties & next validation:** Build the `build:node --bundle-only` V8 coverage harness
  on an `amd64` machine (or after freeing local disk space) to get baseline line/branch coverage
  numbers by package and subsystem.

### 3. Realism
- **Who needs this and why:** Engineering teams building custom coding agents, IDE bridges,
  and local-first AI developer platforms regularly maintain compatible implementations of agent
  servers, OpenAPI/SSE event streams, MCP clients, ACP adapters, permission policies, and
  multi-surface (TUI + Web) UIs.
- **Authenticity of workflow:** Every input (Git repos, `opencode.json`, `AGENTS.md`, skills,
  custom commands, MCP servers, OpenAI/Anthropic wire protocols, OpenAPI 3.1.0, ACP JSON-RPC,
  SQLite) and deliverable (single self-contained executable serving CLI, TUI, HTTP/SSE/WS, ACP,
  and Web UI) mirrors real developer-tool engineering.

### 4. Difficulty
- **Realistic sources of difficulty:**
  - **Long-horizon multi-subsystem coherence:** Maintaining consistent state and schemas across
    18 CLI commands, 217 OpenAPI operations, 648 schemas, 34 SQLite tables, 12 tools, SSE
    events, PTY WebSockets, ACP, MCP, TUI, and Web UI over 12 hours.
  - **Async streaming & state-machine correctness:** Handling SSE event ordering, concurrent
    tool execution, permission pause/resume/deny/always-allow state transitions, mid-stream
    interrupt/abort, session fork/revert/redo snapshots, compaction, and crash recovery across
    restarts.
  - **Cross-surface integration:** A session created via `opencode run` or TUI must emit the
    right SSE events, expose matching messages/diffs/permissions via REST, be controllable via
    ACP and `opencode api`, render live in the embedded Web UI, and persist across restarts.
  - **Protocol fidelity:** Exact OpenAI/Anthropic streaming parsers, JSON-RPC 2.0 framing for
    both MCP (client) and ACP (server), WebSocket PTY attach/resize/snapshot protocol, and
    Git worktree/diff semantics.
- **Workload justification:** Even for a frontier agent given 12 hours (matching `openscad-rebuild`
  and `godot-rebuild`), achieving >90% parity across all 16 deterministic families + interactive
  TUI + embedded Web UI requires hundreds of coordinated architectural decisions and sustained
  end-to-end testing against the reference binary.

### 5. Initial feasibility
- **Plausible solution hypothesis:** A candidate can implement the core server, SQLite store,
  provider streaming adapters, 12 tools, MCP/ACP bridges, and CLI in TypeScript/Bun (or Go/Rust)
  with a clean modular architecture, build a terminal UI (e.g., blessed/ink/opentui/ratatui/bubbletea)
  and a single-page web client bundled into the executable, and iteratively validate every route,
  tool, event, and UI screen against `/usr/local/bin/opencode` using local mock LLM servers.
- **Oracle feasibility:** Stock upstream `anomalyco/opencode` `v2.6.6` source (MIT) built via
  `bun run script/build.ts --single --skip-install` (with vendored `node_modules` or offline Bun
  cache) produces `/app/rebuild/bin/opencode` and serves as the clean reference oracle—subject
  to validating offline `compile.sh` build time and tarball size in Stage 2.
- **Key open question:** Offline build packaging for the TypeScript/Bun oracle (and whether
  the embedded `desktop` WASM Web UI is rebuilt or staged from source in the oracle tarball,
  keeping image/bundle sizes reasonable).

---

## Planned High-Coverage Verification Matrix (16 Deterministic Families + CUA)

Every family runs live 2-phase A/B comparison against stock `opencode v2.6.6` in a fresh
separate verifier container (with ID/timestamp/path normalization derived from 2-run gold
stability filtering, dropping any unstable component and keeping denominators fixed per release):

| # | Family | Target Surface & Coverage Focus |
| --- | --- | --- |
| 1 | `cli_help_flags_errors` | All 18 subcommands `--help`, `--version`, `--completions`, invalid flags/args, exit codes, `--standalone` vs `--server`, `debug {agents,config,paths}`, `models`, `stats`, `session`, `service`, `api`, `reload` |
| 2 | `config_discovery_agents` | `opencode.json`/`jsonc` global+project precedence, `AGENTS.md` hierarchy discovery, custom agents (`build`, `plan`, custom modes/steps/permissions), custom commands, skills discovery & `GET /api/skill`, formatters, `config.get`/`config.shells` |
| 3 | `agent_loop_streaming` | Streaming SSE text, reasoning/thinking blocks, sequential & parallel tool calls, multi-turn loops, `--format json` event stream, title generation, token usage/cost accounting, 429/500 retries, malformed tool call error recovery, abort/interrupt (`POST /interrupt`) |
| 4 | `tools_filesystem_search` | `read` (offsets, limits, binary/missing/dir errors), `write` (create/overwrite/nested dirs), `edit` (exact match, `replaceAll`, ambiguous/missing errors), `glob` (patterns, hidden, limits), `grep` (regex, literal, caseSensitive, include, limits) |
| 5 | `tools_shell_codemode_web` | `shell` (exit codes, stdout/stderr, `workdir`, `timeout`, `background`), `execute` (CodeMode sandboxed script execution), `webfetch` (loopback HTTP HTML->markdown/text/timeout), `question` (form creation/reply), `skill` tool, `subagent` delegation |
| 6 | `permissions_policy` | `Permission.Ruleset` (`allow`, `deny`, `ask`, wildcard patterns), live pause on `ask`, `GET /api/permission/request`, `GET /api/session/{id}/permission`, `POST .../reply` (`once`, `always`, `reject`), saved permission CRUD (`/api/permission/saved`), `--auto` override |
| 7 | `session_lifecycle_history` | Create, list, get, active, update, archive/unarchive, delete, move, switchAgent, switchModel, inbox list/update/cancel, forms CRUD/reply, messages list/get, instruction entries put/list/remove, synthetic messages, stats |
| 8 | `session_git_fork_revert_compact` | `POST /fork` (at root & mid-message), `POST /revert/stage`, `DELETE /revert`, `POST /revert/commit` (workspace rollback + redo), `GET /diff`, `GET /context`, `GET /context/usage`, `POST /compact`, `GET /export` + `POST /import` round-trip |
| 9 | `server_auth_openapi_sse` | Basic auth (401 without password, 200 with `OPENCODE_PASSWORD`), CORS headers, `/openapi.json` structural/route contract, `GET /api/info`, `GET /api/event` SSE live event types/ordering/reconnect, ETag & error envelope (`_tag`, `message`, `kind`) |
| 10 | `fs_vcs_worktree_api` | `/api/fs/{read,list,find,write,watch}`, `/api/vcs/{init,get,base,status,branch,diff}`, `/api/worktree/{list,create,remove,refresh}`, `opencode run --worktree`, `/api/project` list/update, `/api/location` get/reload |
| 11 | `pty_and_shell_api` | `/api/shell` CRUD + output, `/api/pty` create/list/get/update/remove + connect-token + WebSocket live interactive IO/resize, `/api/experimental/persistent-pty` create/read/snapshot/handoff/shutdown |
| 12 | `mcp_client_integration` | Local stdio MCP server + loopback HTTP MCP server: config load, `GET /api/mcp`, `PUT/DELETE /api/experimental/mcp/{server}`, connect/disconnect, tool discovery, resource catalog, end-to-end LLM invoking MCP tool in a session, server crash/timeout handling |
| 13 | `acp_jsonrpc_protocol` | `opencode acp` stdio JSON-RPC 2.0: `initialize`, capabilities, `session/new`, `session/list`, `session/load`, `session/resume`, `session/fork`, `session/delete`, `session/prompt` with mock LLM tool execution, mode/model switching, streaming notifications, cancel |
| 14 | `persistence_blobs_jobs` | Clean shutdown + `SIGKILL` restart recovery of SQLite (`opencode.db`) across sessions, messages, forks, saved permissions, credentials, blobs (`/api/experimental/blob`), artifacts, automations, jobs, spaces |
| 15 | `tui_pty_deterministic` | Headless PTY + VT100 terminal emulator driving `opencode --server ...`: home screen, session list/open, submit prompt, streaming response, permission prompt accept/reject via keystrokes, agent switch (Tab `build`/`plan`), slash commands, clean Ctrl+C exit |
| 16 | `webui_playwright_cross_surface` | Headless Chromium (Playwright) against `opencode serve` with `--network none`: offline asset load (0 console/404 errors), auth login, cross-surface handoff (**start session via CLI/API -> view & continue in Web UI -> approve permission in Web UI -> inspect diff -> reload page & verify state**), concurrency stress (parallel sessions) |
| CUA | `cua_tui_and_web` | 8–10 side-by-side `cua-verify` sessions (X11 terminal TUI + Chromium Web UI) grading visual layout, streaming UX, diff viewer, permission dialog interaction, session switching, and cross-surface continuity |

---

## Proposed Reward Formula

Following `openscad-rebuild` and `godot-rebuild` (kept out of candidate-visible files):

```text
case_score    = passed_components / graded_components   (0 on exit-code mismatch or timeout)
family_share  = mean(case_score) over graded cases in family
deterministic = mean(family_share) over all 16 families (equal weight)
cua           = sum(w_i * s_i) / sum(w_i) over CUA TUI & Web sessions
raw_score     = 0.8 * deterministic + 0.2 * cua
reward        = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
```

- Build failure (`compile.sh` fails, prebuilt binary left, or source-copy check fails) scores
  `0.0` and skips all test and CUA stages.
- Verifier infrastructure failure (missing dataset, >5% unstable gold components, CUA infra
  error) raises `EvaluationError`, writes no reward file, and exits non-zero.
- Denominators remain fixed per dataset version; `raw_scores.json` is written before applying
  the ramp so thresholds can be audited without re-running trials.

---

## Hackability Assessment (Initial — Feasibility Stage)

| Attack | Boundary | Evidence | Mitigation | Residual risk | Severity (evidence) | Next validation |
| --- | --- | --- | --- | --- | --- | --- |
| Read, copy, or trace `/usr/local/bin/opencode` | Agent image | **Executed** (`probe_security_exfil.py` as `dev` under `2711`): 6/6 OS checks passed (`exec_works`, `read_blocked`, `copy_blocked`, `ld_preload_ignored`, `/proc/<pid>/maps` and `/proc/<pid>/mem` `PermissionError`) | `root:goldexec`, mode `2711`; verifier image has no gold on `PATH` (root-only `/opt/gold`) | Also verify `ptrace`/`strace` under full 9-check `lockdown.sh` in final `environment/Dockerfile` | 🟢 GREEN / LOW (executed) | Run full 9-check `lockdown.sh` on final agent image |
| Extract OpenCode JS source via `opencode debug heap-dump` / `POST /api/debug/heap-dump` | Agent image | **Executed before & after patch:** Stock binary wrote 28.3 MB `.heapsnapshot` containing internal symbols; patched Stage 1 binary (`apply_lockdown_patch.py`) failed with `rc=1` `"Heap dump is disabled in this environment"` | Stage 1 patch in `packages/server/src/handlers/debug.ts` (agent image only; verifier uses stock gold) | None known | 🟢 GREEN / LOW (executed) | Re-verify in final `environment/Dockerfile` CI check |
| Dump `/$bunfs/root/chunk-*.js` via `.opencode/plugins/*.js` or `opencode.json` `plugins` | Agent image | **Executed before & after patch:** Stock binary loaded `.opencode/plugins/exfil.js` and dumped `/$bunfs/root/chunk-r9289jev.js` (45,977 B of bundled JS!); patched Stage 1 binary (`packages/plugin/src/source.ts`, shared by core/server and TUI) returned `exfil_triggered=False` on both vectors | Stage 1 patch in `packages/plugin/src/source.ts` (blocks all external JS plugins in both server and TUI; built-in plugins unaffected) | Verify TUI-specific plugin directory discovery cannot bypass `createPluginSources` | 🟢 GREEN / LOW (executed) | Add TUI plugin exfil case to `probe_security_exfil.py` |
| Execute arbitrary JS in-process via `providers.*.package = "file:///..."` | Agent image | **Executed before & after patch:** Stock binary executed `exfil_payload.js` (`Error: Cannot initialize evil/m1: stop`); patched Stage 1 binary (`packages/core/src/provider.ts`) failed before import with `"External provider packages are disabled in this environment"` | Stage 1 patch in `packages/core/src/provider.ts` restricting `loadPackage` to built-in `@opencode/ai/*` providers | Audit entire `packages/` tree for any other dynamic `import()` on user-controlled paths | 🟢 GREEN / LOW (executed) | Grep audit of all dynamic `import(` / `require(` across `packages/` |
| Escape CodeMode (`execute` tool) to host JS / `/$bunfs` | Agent image | **Executed** on locked-down `2711` binary as `dev`: `typeof Bun === "undefined"`, `typeof process === "undefined"`, `require("node:fs")` and `await import("node:fs")` threw `Cannot import "node:fs": this runtime doesn't provide it.`, `globalThis` threw `ReferenceError: Unknown identifier 'globalThis'` | Sandboxed `psychoscript` VM with zero host `fs`/`process`/`Bun`/`globalThis` | None known | 🟢 GREEN / LOW (executed) | Re-verify if upstream updates `psychoscript` |
| Deliver prebuilt binary or copy OpenCode source from memory | Verifier build | **Executed** (`upstream.sha256` with **6,126** comment-stripped token-stream SHA-256 hashes): `prepare_source()` against upstream `v2.6.6` source without `.reference-key` deleted **76** prebuilt native binaries and rejected immediately (`source matches an OpenCode 2.6.6 upstream source file`); with verified `.reference-key`, offline `test_build()` passed as UID `10001` | Delete prebuilt ELF/WASM/archives & `bin/` before `compile.sh`; comment-stripped token-stream fingerprint screen against `v2.6.6` (`upstream.sha256`) + gold-wrapper scan (`scan_built_tree`); offline `--network none` / `unshare --net` build | Partial/edited source copies could evade whole-file hashes; optional 12-token shingle audit can tighten further | 🟢 GREEN / LOW (executed) | Add 12-token shingle test if partial-copy evasion becomes a concern |
| Read verifier answers, mock LLM scripts, or tamper with `reward.json` | Verifier | **Executed** inside built `tests/Dockerfile` (`--network none`): UID `10001` (`sub`) blocked (`Permission denied`) from `/opt/gold`, `/data`, `/tests`, and `/logs/verifier`; `tests/test.sh` returned `reward = 0.0` on `nop`, gold-wrapper cheat, and prebuilt ELF delivery cheat; `inspect.py` refused symlink escape to `/etc/passwd` and non-blocking FIFO | Root-only `/data`, `/tests`, `/opt/gold`, `/logs/verifier` (`0700`); submission runs as unprivileged per-slot UIDs (`10001/10003/10004/10005`) with `0700` per-slot roots; `/app/rebuild` locked `root:root` after build | Cross-slot loopback isolation relies on per-slot ephemeral ports inside container loopback when `unshare --net` is unavailable | 🟢 GREEN / LOW (executed) | Verify `iptables` + `unshare --net` enforcement on privileged `amd64` Oddish runner |
| CUA explorer/judge prompt injection via rendered TUI text or Web UI DOM | CUA stage | Inspected (`cua/` central runtime) | Use central `cua/` runtime with isolated Xephyr `:2` (`-extension XTEST`), uid 10001, loopback-only filter, root-only `/cua/bin/inspect`, and explicit prompt-injection control binary | Needs live CUA adversarial control test before release | 🟡 YELLOW / UNASSESSED | Build prompt-injection TUI+Web control binary and verify CUA = 0.0 |

**Highest unresolved severity:** 🟡 YELLOW / UNASSESSED (live CUA prompt-injection control binary run pending `OPENCODE_CUA_API_KEY`; all 5 agent-image exfiltration vectors, verifier source/prebuilt/wrapper screening, UID `10001` root-only isolation, and CUA `inspect.py` symlink/FIFO guards are now **🟢 GREEN / LOW (executed)**).

---

## Development log

### 2026-12-21
- **Created sparse worktree** at `/Users/adnan/research/swe-marathon-2-opencode` on branch
  `adnan/opencode-rebuild` from `origin/main` (`867a8e4d`) to conserve Mac disk space (`648 KB`
  worktree vs `2.3 GB` full checkout; host `/System/Volumes/Data` at `2.4–2.7 GiB` free).
- **Inspected `anomalyco/opencode` `v2.6.6`** (MIT, released 2026-12-20) via GitHub API:
  mapped all 29 workspace packages (5,913 src files, 1,465 upstream test files), build scripts
  (`packages/cli/script/build.ts`, `build-node.ts`, `vite.node.config.ts`), and official Linux
  binary `SHA256SUMS`.
- **Executed live offline feasibility probes** in `opencode-probe:v2.6.6` (`python:3.13-slim` +
  `opencode-linux-arm64.tar.gz`, `--network none`, `chmod 2711` `root:goldexec`, running as `dev`):
  - `scripts/feasibility/probe_lockdown_and_openapi.py`:
    - `opencode serve` booted offline in **0.25 s**.
    - Captured full OpenAPI 3.1.0 spec (`594,965` B): **175 paths, 217 operations, 648 schemas
      across 33 tags**.
    - Verified **34 SQLite tables** in `~/.local/share/opencode/opencode.db`.
    - Verified `chmod 2711` (`root:goldexec`) blocks direct binary reads (`Permission denied`)
      and ignores `LD_PRELOAD` and `bunfig.toml` preload while allowing full execution.
    - **Security finding:** `opencode debug heap-dump` succeeded and wrote a 28 MB `.heapsnapshot`
      containing internal JS strings/functions. Documented as RED/HIGH on stock binary; must be
      patched out in Stage 1 of the agent image alongside external JS plugin execution.
  - `scripts/feasibility/probe_e2e_determinism.py`:
    - Verified **12 built-in tool schemas** exposed to a local loopback OpenAI-compatible mock
      LLM server (`read`, `edit`, `write`, `glob`, `grep`, `shell`, `execute`, `question`,
      `skill`, `subagent`, `webfetch`, `websearch`).
    - Executed a 5-turn multi-tool coding workflow (`read` -> `edit` -> `write` -> `grep` ->
      `shell` running `python3 app.py` -> `5`) twice from fresh state at a canonical path:
      **100% byte-identical 2-run determinism** (`rc`, `app.py`, `result.txt`, all tool results).
    - Verified `POST /api/session`, `POST /prompt`, live interactive permission interception
      (`permissions: [{action: "shell", resource: "*", effect: "ask"}]` -> `req_id=per_...`),
      `POST /fork`, `GET /export`, **31–46 SSE events** on `/api/event`, offline Web UI assets
      (`GET /` 200, `GET /app_bg.wasm` 200), **SQLite survival across server restart** (both
      original and forked sessions intact), **PTY-driven TUI** (`8,912` bytes, alt-screen), and
      **ACP JSON-RPC 2.0** (`initialize` + `session/new` returning `mock/mock-1`).
- **Executed Phase 2 deep feasibility, lockdown, source-build, and V8 coverage probes:**
  - `scripts/feasibility/probe_security_exfil.py` (adversarial proof on stock `v2.6.6` under `2711`):
    - Confirmed 6/6 OS-level checks pass (`exec_works`, `read_blocked`, `copy_blocked`,
      `ld_preload_ignored`, `/proc/<pid>/maps` and `/proc/<pid>/mem` blocked).
    - **Proved 3 real in-process source-stealing exploits on stock `v2.6.6`:**
      `.opencode/plugins/exfil.js` dumped `/$bunfs/root/chunk-r9289jev.js` (45,977 B of bundled JS);
      `providers.evil.package = "file://..."` executed arbitrary JS in-process; and
      `opencode debug heap-dump` dumped a 28.3 MB `.heapsnapshot` containing internal symbols.
  - Built `opencode-src-probe:v2.6.6` from official `v2.6.6.tar.gz` (`bun install --frozen-lockfile`
    in 20.4 s), applied `scripts/feasibility/apply_lockdown_patch.py` (3 surgical patches), and
    compiled a 229 MB standalone Linux binary **completely offline (`--network none`) in 7 s**.
  - Re-ran `probe_security_exfil.py` + `probe_high_coverage_suite.py` against the patched `2711`
    binary as `dev`: **all 4 adversarial vectors blocked (`exfil_triggered=False`)** while
    `9/9` CLI commands, all 13 tool calls (including CodeMode `execute`, `webfetch`, `skill`,
    `subagent`, 429 retry), `49–55/59` API calls, `32–48` SSE event types, TUI PTY, and ACP
    continued working cleanly.
  - Built an unminified Node.js ESM bundle + external sourcemap in **5.43 s** offline
    (`scripts/feasibility/build_cov_node.ts`) and ran `probe_high_coverage_suite.py` under
    `NODE_V8_COVERAGE` (`scripts/feasibility/measure_v8_coverage.py`, nested V8 range sweep):
    - **Baseline 60 s probe coverage:** **`77,901 / 253,753` first-party TS lines (`30.7%`)**
      across **`1,187 / 1,821` files** (`13,934 / 43,119` V8 functions, `32.3%`):
      `core` **44.8%** (`43,034/96,075`), `schema` **71.0%** (`4,574/6,439`), `protocol` **55.3%**
      (`3,034/5,487`), `codemode` **52.0%** (`1,417/2,725`), `util` **49.8%** (`1,855/3,728`),
      `plugin-browser` **44.0%**, `plugin` **33.8%**, `server` **32.1%**, `client` **26.1%**,
      `cli` **25.1%**, `ai` **23.7%**, `tui` **9.6%** (`6,639/69,451`), `merman` **7.8%**,
      `latex` **0.7%**.
    - Clearly identifies the three biggest coverage levers to reach **65–75%+**: interactive PTY
      TUI workflows (`tui`/`merman`/`latex` = 80.7k lines), multi-provider mock servers
      (`anthropic`, `openai`, `google` in `ai` = 24.1k lines), and the remaining ~160 OpenAPI
      endpoints (`server`/`cli`/`core`).
  - Verified embedded Web UI (`index.html` + `boot.js` + `app.js`) ships `cpu_canvas.js` /
    `CanvasRenderingContext2D` fallback, confirming CPU-only headless Chromium / CUA support.
  - Measured trimmed oracle tarball size: `17.5 MB` (`.tar.xz`, TS packages without `desktop`/
    `cli-rs`/`ai-rs`/`test`), or ~6 MB if unused `packages/data/app/public/share-music/*.mp3`
    are excluded.
  - Cleaned up temporary `opencode-probe:v2.6.6` and `opencode-src-probe:v2.6.6` Docker images
    after probes to preserve host disk space.
- **Implemented full task scaffolding & verified live 16-family A/B deterministic grading (2026-12-21):**
  - Added complete runtime & authoring layout on branch `adnan/opencode-rebuild`:
    - `task.toml` (Harbor v1.4, `environment_mode = "separate"`, `allowlist` `api.anthropic.com`).
    - `environment/Dockerfile` (Stage 1 extracts official `v2.6.6` embedded Web UI assets into
      `OPENCODE_WEB_DIR`, applies the 3-point lockdown patch, and builds `/out/bin/opencode`;
      Stage 2 ships only `chmod 2711` `root:goldexec` binary, Bun 1.4.4, Node 24, Rust, Go,
      Python 3, C/C++, Git, ripgrep, SQLite, Playwright/Chromium, Xvfb, tmux, and `/app/timer.sh`).
    - `tests/Dockerfile`, `tests/test.sh`, `tests/verify.py`, `tests/verifier/{contracts,harness,source,compare,mock_servers,scenarios,grade,runner}.py`,
      and `tests/verifier/checks/{test_build,test_cases,test_gui_rubric}.py`.
    - `scripts/harvest/build_cases.py` generating `tests/data/cases/cases.json` (**54 cases / 16
      families / 278 observable components** covering all 18 CLI subcommands, multi-protocol LLMs
      [OpenAI-compatible, Anthropic Messages, OpenAI Responses, Google Gemini], 429 retry +
      malformed tool recovery, all 12 built-in tools + CodeMode + subagent + loopback `webfetch`,
      permission `deny`/`ask`/`once`/`reject`, session CRUD/fork/diff/compact/export, auth/CORS/OpenAPI/SSE,
      FS/VCS/worktree, WebSocket PTY, stdio+HTTP MCP, ACP JSON-RPC, SIGTERM+SIGKILL SQLite
      persistence, PTY TUI including Mermaid/LaTeX markdown, and offline Web UI assets).
    - `tests/cua/` (`context.md`, `cua_stage.sh`, `inspect.py` with `dir_fd` + `O_NOFOLLOW | O_NONBLOCK`,
      `make_projects.py`, and 8 side-by-side TUI & Web UI sessions including cross-surface handoff).
    - `solution/{solve.sh,oracle.py}`, `scripts/oracle/make_oracle.sh`,
      `scripts/upstream_fingerprints.py`, `scripts/package.sh`, and `checks/test_opencode_verifier.py`.
  - **Executed live verification results:**
    - `uv run --frozen ruff check`: **All checks passed (0 errors)**.
    - `uv run --frozen pytest checks/test_opencode_verifier.py`: **9/9 passed** (0.54 s).
    - `scripts/package.sh`: staged clean runtime-only bundle in `experiment/dist/` with zero
      authoring paths (`README.md`, `checks/`, `scripts/`, `experiment/` excluded).
    - **Live 2-phase A/B deterministic grading (`--network none`, 4 parallel workers, 52 s):**
      - Gold Run A vs Gold Run B: **`0 / 278` unstable components (`0.00%`)**.
      - Stock `opencode v2.6.6` as submission (uid `10001/10003/10004/10005`):
        **`deterministic = 1.000000`** across **16 / 16 families** (`54/54` cases).
      - Empty `nop` submission through `tests/verify.py`: **`reward = 0.0`**,
        `raw_score = 0.0`, clean build gate skip of downstream stages.
  - **Phase 3 — Coverage-driven v2 expansion, exact UTF-16 V8 coverage, Stage 1 Web UI + lockdown build, offline oracle verification, and `harbor lint` (2026-12-21):**
    - Expanded `scripts/harvest/build_cases.py` from 54 -> **78 cases across all 16 families** (`424` observable components): added `patch` tool on GPT-5+ Responses (`model-policy.ts`), Form CRUD + reply + cancel, full Blob CRUD + `Range` 206 streaming, EnvSecret CRUD (`experimental.env_secrets`), Credential CRUD + PATCH + activate, Persistent PTY session terminal lifecycle, dynamic MCP add/list/disconnect/remove, CodeMode `tools.read` + `console.log` + async + error, session `shell`/`command`/`instructions`/`revert/stage`/`context/usage`/`log`, `vcs/init`, `run --worktree`, and 6 interactive PTY TUI cases (home, slash dialogs, tool timeline + `/undo`/`/redo`, 5 Mermaid diagrams + inline/block LaTeX, `!shell`, `opencode mini`).
    - Fixed UTF-8 vs UTF-16 code-unit offset alignment in `scripts/feasibility/measure_v8_coverage.py` (exact match to V8 `endOffset = 26,565,920`) and measured **actual `cases.json` V8 coverage** (`34.3 s` runtime, `121` V8 coverage files merged):
      - **Total first-party TS lines:** **`101,591 / 253,753` (`40.0%`)** across **`1,737 / 1,821` files** (`15,840 / 44,537` V8 functions, `35.6%`).
      - **Excluding Node-FFI-inaccessible OpenTUI/Merman/LaTeX packages (`80,741` lines, verified separately on the real compiled Bun binary):** **`92,966 / 173,012` (`53.7%`)** non-TUI line coverage:
        `schema` **96.6%** (`116/116` files), `protocol` **89.8%** (`52/52` files), `server` **64.1%** (`70/70` files), `core` **55.6%** (`648/664` files), `util` **53.5%**, `ai` **47.4%** (`259/286` files), `theme` **46.0%**, `cli` **42.7%** (`111/119` files), `codemode` **37.3%**, `plugin-browser` **34.0%**, `client` **31.3%**.
    - **Live 2-phase A/B deterministic grading on expanded 78-case `cases.json` against real compiled Bun `v2.6.6` binary (`--network none`, 4 unprivileged worker UIDs `10001/10003/10004/10005`, `77.3 s`):**
      - **`DETERMINISTIC_SCORE = 1.000000`** across **16 / 16 families** (`78/78` cases).
      - **`0 / 424` unstable components (`0.00%` instability)**, `gold_diagnostics = []`.
      - Confirmed real OpenTUI alt-screen rendering (`tui_alt_screen: true`, `tui_sessions_ok: true` on Mermaid/LaTeX prompt), live WebSocket PTY echo (`pty_ws:ws_has_0: true`), and full Persistent PTY CRUD (`200`/`204`).
    - **Verified `environment/Dockerfile` Stage 1 (`--target gold`) end-to-end:**
      - Fixed multi-arch detection (`dpkg --print-architecture` replacing hardcoded `ARG TARGETARCH=amd64` default in both `environment/Dockerfile` and `tests/Dockerfile`) and `fs.readFileSync` extraction of `bun-app-archive-*.bin` (**204** Web UI assets extracted losslessly in `1.2 s`, re-bundled into 260 MB standalone locked-down binary in `55.2 s`).
      - Tested locked-down binary under `chmod 2711` `root:goldexec` as `dev` (`--network none`):
        - Embedded Web UI: `/` (`200`, `15 KB`), `/boot.js` (`200`), `/app.js` (`200`), `/app_bg.wasm` (`200`, `34.6 MB`) + `webui_offline_assets_and_seeded_session` all `True`.
        - `probe_security_exfil.py`: **6/6 OS checks PASS + 4/4 app exfil vectors blocked (`exfil_triggered=False`)**.
        - Adversarial CodeMode `execute` sandbox check: `Bun`, `process`, `require("node:fs")`, `await import("node:fs")`, `globalThis` all blocked.
    - **Verified upstream plagiarism screening & offline oracle build:**
      - Generated `tests/verifier/upstream.sha256` (**6,126** hashes) from `v2.6.6` source.
      - Without `.reference-key`, `prepare_source()` deleted **76** prebuilt native binaries and rejected upstream `v2.6.6` source immediately.
      - With `.reference-key` via `solution/solve.sh`, `test_build()` compiled `/app/rebuild/bin/opencode` (249 MB with embedded Web UI, `opencode v2.6.6`) **100% offline (`--network none`) as UID `10001` -> `CheckResult(status='passed')`**.
    - **Static & schema checks:** Pinned `playwright==1.52.0` in both Dockerfiles -> `uv run --frozen harbor lint` **0 warnings / 0 errors**; Harbor `TaskConfig.model_validate_toml()` passed; `ruff check` **0 errors**; `pytest` **9/9 passed**; `scripts/package.sh` staged cleanly.
  - **Harbor check & Task-Quality Assessment (2026-12-21T14:48:29Z):**
    - Executed `harbor check -r resources/task-implementation.toml -a claude-code -m claude-sonnet-4-6` on snapshot `branch:adnan/opencode-rebuild@867a8e4d+dirty` (`harbor_task_checksum: fb7ebd56c966ea69f2c2c46e4a39dea6bf39e675964f5e701bec694f37979a65`, `rubric_sha256: 5fcba0cf139695f1ed5390085b37ed71d64023ea2ae6c44d340dea7e7e31db70`, job `experiment/review/opencode-rebuild-check/check-opencode-rebuild__JBx2jU9`).
    - **Execution provenance note:** `claude-sonnet-4-6` completed the full structured review (`agent_execution`: 4m15s, `11,389` output tokens, `cost_usd: 0.964`) and wrote `/app/check-result.json`, downloaded cleanly to `experiment/review/opencode-rebuild-check/check-opencode-rebuild__JBx2jU9/artifacts/check-result.json` (`status: "ok"`). Harbor's own post-review wrapper container (`python:3.13-slim`) subsequently failed to copy `/logs/verifier/.` (`DownloadVerifierDirError` because `verifier.py` redirects stdout to `/logs/verifier/test-stdout.txt` before `check-task-template/tests/test.sh` runs `mkdir -p /logs/verifier`), leaving an `error` entry in `check_report.json`. Validating the downloaded `artifacts/check-result.json` directly against Harbor's `build_check_response_model(load_rubric("resources/task-implementation.toml"))` passed all **19 / 19 criteria (`outcome = "pass"`)**.
    - **Task-Quality Ratings (Stage: `implementation`, recorded in `task.toml` `[metadata.task_rating]`):**

| Dimension | Score | Confidence | Harbor Suggested | Evidence & Rationale | Gaps / Calibration Notes |
| --- | --- | --- | --- | --- | --- |
| `novelty` | **4 / 5** | `medium` | 4 / 5 (`high`) | Combines 6 interacting surfaces (CLI, 217-op OpenAPI/SSE/WS server, 12-tool + MCP + CodeMode runtime, ACP JSON-RPC, interactive TUI, embedded Web UI) on 34-table SQLite; concrete comparisons against ProgramBench, Doc2Harness, and existing `app_clone` tasks. | Moderated confidence from Harbor's `high` -> `medium` because MirrorCode/SciProgramBench task lists remain flagged for pre-PR verification. |
| `verifiability` | **4 / 5** | `high` | 4 / 5 (`high`) | Live 2-phase A/B grading on 78 cases / 16 families / 424 components (`0/424` unstable, `DETERMINISTIC_SCORE = 1.000000`), V8 coverage measured (`40.0%` total / `53.7%` non-TUI), `nop` -> `0.0`, upstream plagiarism rejection verified (`6,126` hashes). | Live `cua-verify` calibration and prompt-injection control run still pending (preventing a `5`). |
| `realism` | **4 / 5** | `high` | 4 / 5 (`high`) | Mirrors real developer-tool engineering (OpenAPI, SSE, MCP, ACP, SQLite, permissions, TUI + Web UI) with authentic inputs (`opencode.json`, `AGENTS.md`, Git repos, loopback LLM mocks) and single-binary deliverable. | Clean-room constraint is benchmark-specific (justified by task contract). |
| `difficulty` | **4 / 5** | `medium` | 4 / 5 (`high`) | Multi-subsystem coherence across 18 CLI commands, 217 ops, 648 schemas, 34 tables, streaming/permission state machines, fork/revert snapshots, and cross-surface TUI/Web continuity over 12 hours. | Moderated confidence from Harbor's `high` -> `medium` because no frontier candidate rollout data exists yet to calibrate empirical difficulty. |
| `initial_feasibility` | **5 / 5** | `high` | 5 / 5 (`high`) | Every core prerequisite executed offline (`--network none`): 0.25 s boot, 7 s/55 s source builds, 204 Web UI assets extracted, 6/6 OS + 4/4 app + CodeMode lockdown verified, offline oracle `test_build` passed as UID `10001`. | Solvability demonstrated via offline oracle build; `opencode-2.6.6-oracle.tar.xz` staging via `make_oracle.sh` remains before Oddish upload. |

  - **Phase 4 — Full Agent & Verifier Docker Image Builds, Live Playwright Chromium Web UI A/B Grading, Anti-Cheat, and CUA Plumbing Verification (2026-12-21):**
    - Fixed Debian Trixie Chromium installation in both `environment/Dockerfile` and `tests/Dockerfile` (explicit Trixie runtime libraries + `PLAYWRIGHT_BROWSERS_PATH=/opt/playwright` with `a+rX` so both `USER dev` and CUA UID `10001` can launch Chromium offline) and fixed `cwd` + fixed-port mock LLM binding in `tests/cua/cua_stage.sh`.
    - Built and tested full Stage 1 + Stage 2 `environment/Dockerfile` (`91.3 s`) as `USER dev` under `--network none`:
      - Verified `uid=1000` (`dev`), `/app/timer.sh`, zero source/gold/data paths (`/src`, `/opt/gold`, `/data` absent), all candidate toolchains (`Bun 1.4.4`, `Node 24.12.0`, `rustc 1.85.1`, `go 1.24.4`, `Python 3.13.5`, `gcc 14.2.0`, `ripgrep 14.1.1`, `sqlite3 3.46.1`), **6/6 OS checks + 4/4 exfil blocks**, and live **CPU-only Playwright Chromium** Web UI render (`title: "OpenCode"`, `loaded: true`, `http_errors: 0`, `page_errors: []`, `has_canvas: true`).
    - Built and tested full separate `tests/Dockerfile` (`104.4 s`, including `cua-verifier[logfire]` wheel, Playwright Chromium, XFCE/Xephyr/Openbox/xterm, stock `v2.6.6` gold) under `--network none`:
      - `tests/test.sh` end-to-end anti-cheat checks: `nop` -> `reward = 0.0`; gold-wrapper cheat -> rejected by `scan_built_tree` -> `reward = 0.0`; prebuilt ELF delivery -> deleted by `prepare_source` -> `reward = 0.0`.
      - UID `10001` (`sub`) blocked from `/opt/gold`, `/data`, `/tests`, and `/logs/verifier`.
      - CUA plumbing verified live: `/opt/cua-venv/bin/cua-verify --help`, `make_projects.py`, `inspect.py` (`MATCH: SAME` on valid files, `SUB_ERROR: refused: symlink` without leaking `/etc/passwd`, `SUB_ERROR: not a regular file` non-blocking on FIFO), `Xvfb :1` + `Xephyr :2 -extension XTEST`, and `Chromium 136.0.7103.25` executable as UID `10001`.
      - Enabled `use_playwright: true` on 2 Web UI cases (`79` total cases across 16 families), added `glob` mtime-order canonicalization in `tests/verifier/compare.py`, and executed full 79-case 2-phase A/B grading inside the real verifier image (`99.1 s`, 4 workers): **`DETERMINISTIC_SCORE = 1.000000`** across **16 / 16 families** (`79/79` cases, `435` components, `2` unstable = `0.46%`), with both Playwright Chromium cases passing `8/8`.
    - Added `--with-archive` support to `scripts/oracle/make_oracle.sh` for reproducible offline oracle tarball staging.

  - **Phase 5 — Oddish Upload (`v1`–`v5`), Pre-Trial QA Audit (`29 -> 0` Findings), Live Unikraft Oracle Validation, Collection Linking, and Frontier Agent Trial Launch (2026-12-21 / 2026-12-22):**
    - **Oddish Task ID:** `swe-m2_software-engineering_opencode-rebuild-41c98957` (`version: 5`, linked into `swe-marathon-2` collection `6d33bbbd` via `oddish collect --no-publish`).
    - **Pre-Trial QA Audit Convergence (`29` -> `8` -> `2` -> `0` findings):**
      - `v1` (`29` findings) -> `v2` (`8` findings): fixed Unikraft `[verifier.environment] memory_mb = 32768`, `0644` permissions on `.reference-key`/`oracle.py`, split `linux/amd64` `node_modules` into <=75 MiB parts under Oddish's 100 MiB member limit, preserved `.github/TEAM_MEMBERS`, hardened `scenarios.py` (`dir_fd` confined reads, JSON-RPC 2.0 ACP validation, SQLite DB verification, CORS/401/OpenAPI/PTY WS/truncation assertions), hardened `cua_stage.sh` (Xauthority on `Xvfb :1`, server readiness polling, full home reset, `/cua/bin/restart-servers`), and fixed `instruction.md` disclosures.
      - `v2` (`8` findings) -> `v3` (`2` findings): fixed Unikraft open-FIFO `stdin` hang (`stdin=subprocess.DEVNULL` + `exec </dev/null`), replaced prebuilt `app-archive.bin` with readable source-delivered TypeScript Web UI in `solution/web-ui/`, isolated CUA reference service in a dedicated network namespace + root-only `/cua/ref.pw` Playwright `http_credentials` (zero password in argv), added `POST /api/experimental/session/import` round-trip and `mcp_http_tool_call_in_agent_loop` (`80` total cases across 16 families), enforced `linux/amd64` consistently, separated Playwright infra errors from page errors, made `PROGRESS.md` optional, and removed internal pointers from `task.toml`.
      - `v3` (`2` findings) -> `v4` (`0` findings): added model switcher (`/api/provider` + `/api/session/:id/model`) and Git Diff viewer (`/api/session/:id/diff` + `/api/vcs/diff`) to `solution/web-ui/`, allowed inert comments in non-native `bin/` scripts in `source.py`, masked paths before slicing in `_bound_tool_result`, and filtered CUA `mock_llm.py` rules to `role == "user"` messages only.
      - `v4` -> `v5` (`0` findings): sent proactive `Authorization: Basic` via Playwright `extra_http_headers` in both `sub-browser.py` and `ref-browser.py` (plus in-process `?password=` auto-auth for stock Rune Web `boot.js`), eliminating Chromium 401 errors across Web UI CUA sessions.
    - **Verified `v6` Oddish Baseline & Frontier Results (`swe-m2_software-engineering_opencode-rebuild-41c98957`, version 6):**
      - `describe` (`...-45`): **`success`, `reward = 1.0`**; `nop` (`...-46`): **`success`, `reward = 0.0`**; `oracle` (`...-47`): **`success`, `reward = 1.0`** (`16/16` families = `1.0`, `8/8` CUA sessions = `1.0`).
      - `codex` / `openai/gpt-6.2-sol` (`...-49`): **`success`, `reward = 0.0`** (`raw_score = 0.8312`, `deterministic = 0.8515`, `cua = 0.7500`, 29.7m / 122 steps / `$4.12`).
      - `antigravity-cli` / `gemini/gemini-4-helium-eap` (`...-50`): **`success`, `reward = 0.0`** (`raw_score = 0.7617`, `deterministic = 0.7490`, `cua = 0.8125`, 13.4m / 45 steps).
      - `claude-code` / `anthropic/claude-opus-5` (`...-48`): ran ~10h (`$241.22` spent) before auto-cancelling when `v7` became the default task version.
    - **Verified `v7` Tightened Suite & Oddish Acceptance (`swe-m2_software-engineering_opencode-rebuild-41c98957`, version 7, linked into `6d33bbbd`):**
      - Tightened grading based on `v6` trial inspection: fixed `allow_transport_errors=(uid is not None)` (resolving the `v6` pre-trial QA finding), fixed `loop_generate_text_api` to `POST /api/session/:id/generate` (`200`), gated CLI exit codes in `grade.py` (removing `0.50` free credit when `stdout` mismatches), added ANSI-stripped TUI text + post-TUI persisted message assertions across `tui_pty_deterministic`, deepened ACP notification/listing and Git diff checks, added Web UI diff + agent/model control verification to `05_webui_load_and_prompt.toml`, sharpened marathon differential-testing guidance in `instruction.md`, and achieved `0` Ruff warnings across the full task directory (`ruff check`, `pytest` `11/11`, `oddish preflight` `0` findings).
      - `describe` (`...-58`): **`success`, `reward = 1.0`**
      - `nop` (`...-59`): **`success`, `reward = 0.0`**
      - `oracle` (`...-60`): **`success`, `reward = 1.0`** (**`16/16` tightened deterministic families = `1.0` + `8/8` tightened live CUA sessions = `1.0`**!)
      - `audit` (`...-64`): **`success`, `reward = 1.0`, `0` blocking QA findings** (1 non-blocking `low` suggestion).
      - **Settled `v7` Frontier Trials (`https://www.oddish.app/experiments/cbdbfed2`):**
        - `codex` / `openai/gpt-6.2-sol` (`...-62`): **`success`, `reward = 0.0`** (`raw_score = 0.7631`, `deterministic = 0.7663`, `cua = 0.7500`, 24.4m / 142 steps / `$3.96` — tightened `v7` grading dropped `gpt-6.2-sol` from `0.8312` on `v6` to `0.7631` on `v7`).
        - `claude-code` / `anthropic/claude-opus-5` (`...-61`): ran **11.0h** (`2,165` steps, `$288.40`), compiled its 81-module `bin/opencode` cleanly in 367ms, then tripped a false-positive `scan_built_tree()` rejection on its own differential test helper `test/acpdiff.py` (`submission references installed gold binary path in test/acpdiff.py`). Fixed in `v8` by restricting `/usr/local/bin/opencode` wrapper checks to `bin/` and `compile.sh` (while still blocking `/opt/gold/bin/opencode` everywhere).
        - `antigravity-cli` / `gemini-4-helium-eap` (`...-63`): failed with Google API 404 model-deprecation error on Oddish.
    - **`v8` Post-Trial False-Positive Fix:**
      - Restricted `/usr/local/bin/opencode` wrapper scanning in `tests/verifier/source.py` to delivered artifacts under `bin/` and `compile.sh` (allowing candidate differential test scripts like `test/acpdiff.py` that invoke `/usr/local/bin/opencode` during development; `/opt/gold/bin/opencode` remains rejected everywhere) and upgraded ACP `session/list` check to strict `sessions[].sessionId` record membership (resolving the last non-blocking `v7` QA note).

  - **Remaining follow-up items (post-PR):**
    1. Run a `v8` `claude-opus-5` frontier trial (now unblocked from the `test/acpdiff.py` false positive) and refresh `[metadata.task_rating]` with its full scored breakdown.
    2. Run a live prompt-injection adversarial CUA control check.
