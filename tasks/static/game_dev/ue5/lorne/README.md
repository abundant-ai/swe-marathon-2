# Lorne

An Unreal Engine 5 from-scratch game build that Erik Quintanilla wrote for the
`erik-game-dev` Oddish experiment. This folder holds the task source exactly as
Oddish stores it. Nothing has been changed yet to fit this repository's layout
or the rules in `resources/requirement.md`.

- Oddish task: [`lorne-scratch-86a263d5`](https://www.oddish.app/orgs/abundant/tasks/lorne-scratch-86a263d5), version v28
- Experiment: [erik-game-dev](https://www.oddish.app/orgs/abundant/experiments/fdc539b7)

## Development log

### 2026-12-01

Copied the current Oddish version (v28) of `lorne-scratch-86a263d5` into this folder. The
`oddish pull --package` route returned HTTP 409, so only the task source
files were downloaded, through the same task-file endpoint that `oddish pull`
uses. No image archives and no trial artifacts were pulled.

Erik chose this task on Slack (2026-12-01) as one of the three most complex
tasks in the experiment. It was shared with a customer, and the team has scrutinised it closely. A Windows variant (`lorne-windows-0368fd4d`, v6) also exists on Oddish and is not included here. Oddish's QA rejected v28 over a `should_fix` info-leakage finding in `task.toml`.

Solver results on Oddish for version v28 (mean reward over 3 trials per model):
gpt-6.1-sol 0.50, gpt-6-astra 0.47, Opus 5.5 0.49, kimi-k3p1-pro 0.30 (2 scored), qwen3p8-max 0.07.

None of these trials passed outright. Every strong model landed between 0.45
and 0.60.

Remaining work: check the task against `resources/requirement.md`, fill in
the `author_email = "TODO"` field in `task.toml`, and review the open
Oddish findings before reworking anything.

### 2026-12-02

Moved the task to `tasks/static/game_dev/ue5/lorne/` when `game_dev` was split by engine.

Filled in the files that the Oddish package leaves out. `tests/agent-image/README.md` says the 209 reference
screenshots the agent sees are not copied into the package and exist only in the Docker image. They are now under
`tests/agent-image/files/workspace/inputs/assets/brief/`, at the paths they have in the image:

- 82 came from the `lorne-windows-0368fd4d` upload on Oddish.
- 127 were copied from `tests/grader/`, which already held the same images.
- Four stock shell startup files (`/etc/profile.d/01-locale-fix.sh` and three in `/home/agent`) came from the Mayor Life
  Simulator package.

Every restored file matches its sha256 in `tests/agent-image/image-contents.txt`. Two stock Ubuntu files listed there
are still absent: `/usr/local/sbin/unminimize` and `/usr/local/share/fonts/.uuid`. The 114 GB engine image itself is
not local.

All 279 files of the Oddish package are here byte for byte. `tests/grader/grader.py`, `judge.py` and `run.py` had been
reformatted locally on 2026-12-02; they were restored from the original download the same day.

Agent's view: `tests/agent-image/files/` now mirrors what the agent sees in the image, at the same absolute paths
(`workspace/inputs/assets/` with the brief, 209 reference screenshots, tools and start project; `opt/library/UEGame`;
`usr/local/bin`). Every path named in `instruction.md` and every file the brief pages refer to resolves inside it. The
only instruction paths without content are under `/workspace/exports/project/`, which the agent fills.

Moved the image recipe to `environment/Dockerfile` and the agent's `/workspace/inputs` tree to `environment/inputs/`, the
layout Incident X uses. `environment/extra/` holds the `sleep` shim the Dockerfile installs. `task.toml` has one comment line updated to name
the new paths. The image inventory and its README stay in `tests/agent-image/`. Harbor still runs the prebuilt `docker_image`, and the recipe cannot be built here
because its base image is in a private registry. These changes make the folder differ from the Oddish package.
