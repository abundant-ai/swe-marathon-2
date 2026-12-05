# Agent image: what the agent's container contains (audit copy)

The agent runs in the prebuilt image pinned in `task.toml` (`[environment].docker_image`,
`sha256:2a101b59757bc51b3e3ae46611eb8e573fde92811eff2ccaca6ffe5625fcae5e`). This folder lets a reviewer inspect every file the
task places in that image without pulling it. It is part of `tests/`, so the agent never sees it; nothing here is used for grading.

## Contents
| Path | What it is |
|---|---|
| `../../environment/Dockerfile` | the image's last build layer: COPY-only, replaces the brief, the two workspace tools and the start project's plugin |
| `Dockerfile.previous-layer` | the layer before it (same files, previous wording), for history |
| `image.json` | image config (default user, environment, working dir, command) and every layer's build command, newest first |
| `manifest.json` | a scan run inside the image as the agent user (uid 1001, no network): mode, owner, size and sha256 of every task-owned file, file counts per directory for everything else (the stock Unreal Engine tree `/opt/unreal` excluded), and the scan results |
| `files/` | the task-owned files not stored elsewhere in `tests/`, exported from the image at their absolute paths: pristine start project `/opt/library/UEGame`, tools in `/usr/local/bin`, shell startup files (`/etc/profile.d`, `/etc/bash.bashrc`, `/etc/environment`, `/etc/skel`, `/home/agent`) |
| `scan_image.py` | the scan script that produced `manifest.json` |

The `/workspace/inputs` tree (brief, tools, start project) is in `../../environment/inputs/`.

Two task-owned trees are not duplicated here because `tests/` already holds them byte for byte (the sha256 values in `manifest.json`
match file for file):
- `/workspace/inputs/assets/brief/` (200 files) = `tests/grader/brief/`
- `/workspace/inputs/assets/UEGame/Plugins/GameObserve/` and `/opt/library/UEGame/Plugins/GameObserve/` (22 files each) = `tests/grader/plugins/GameObserve/`

## Startup
The image's default command is `/bin/bash`; Harbor starts the container as the `[agent].user` from `task.toml` (`agent`). There is no
entrypoint script. `/usr/local/bin/sleep` wraps the real `sleep` and, only for `sleep infinity` (the container keep-alive), prints a
resource line (memory, processes, GPU, disk) to the container's stdout every 30 s. `/etc/profile.d/ubt-no-detour.sh` exports the
UnrealBuildTool setting also listed in `task.toml`; `/etc/profile.d/01-locale-fix.sh` and the `.bashrc`/`.profile` files are Ubuntu's.

## Scan results (from `manifest.json`)
- No verifier file names anywhere in the image (`grader.py`, `judge.py`, `cases.json`, `rubric.json`, `test.sh`, `run.py`, ... ; the engine tree is checked for the grader names).
- No `/tests`, `/logs` or other verifier roots exist in the image.
- No task-owned file the agent can read contains the words benchmark, eval, grader, verifier, checker, rubric, score or "test case",
  except Ubuntu's stock shell files, which use the shell builtin `eval` (listed under `stock_shell_eval_builtin_lines`).
