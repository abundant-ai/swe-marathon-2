# Mayor Life Simulator

An Unreal Engine 5 from-scratch game build that Erik Quintanilla wrote for the
`erik-game-dev` Oddish experiment. This folder holds the task source exactly as
Oddish stores it. Nothing has been changed yet to fit this repository's layout
or the rules in `resources/requirement.md`.

- Oddish task: [`mayor-life-simulator-scratch-32868d4a`](https://www.oddish.app/orgs/abundant/tasks/mayor-life-simulator-scratch-32868d4a), version v19
- Experiment: [erik-game-dev](https://www.oddish.app/orgs/abundant/experiments/fdc539b7)

## Development log

### 2026-12-01

Copied the current Oddish version (v19) of `mayor-life-simulator-scratch-32868d4a` into this folder. The
`oddish pull --package` route returned HTTP 409, so only the task source
files were downloaded, through the same task-file endpoint that `oddish pull`
uses. No image archives and no trial artifacts were pulled.

Erik chose this task on Slack (2026-12-01) as one of the three most complex
tasks in the experiment. Erik worked on it extensively for Linux, but it was not shared with anyone, mainly because the verifier took too long.

Solver results on Oddish for version v19 (mean reward over 3 trials per model):
gpt-6.1-sol 0.51, gpt-6-astra 0.48, Opus 5.5 0.46, qwen3p8-max 0.30.

None of these trials passed outright. Every strong model landed between 0.45
and 0.60.

Remaining work: check the task against `resources/requirement.md`, fill in
the `author_email = "TODO"` field in `task.toml`, and review the open
Oddish findings before reworking anything.

### 2026-12-02

Moved the task to `tasks/static/game_dev/ue5/mayor-life-simulator/` when `game_dev` was split by engine.

Checked the folder against Oddish's file listing (400 files) and against `tests/agent_image/manifest.json`: every
task-owned file in the agent image is present here with a matching sha256. The 114 GB engine image itself is not local.

All 400 files of the Oddish package are here byte for byte. `tests/grader/grader.py`, `judge.py`, `run.py` and
`tests/agent_image/scan_image.py` had been reformatted locally on 2026-12-02; they were restored from the original
download the same day.

Agent's view: the package kept the agent's brief and the GameObserve plugin only under `tests/grader/`. They are now
also copied into `tests/agent_image/files/` at their image paths (244 files, each matching its sha256 in
`manifest.json`), so that folder mirrors everything the agent sees: `workspace/inputs/assets/` with the brief, 180
reference screenshots, tools and start project; `opt/library/UEGame`; `usr/local/bin`. Every path named in
`instruction.md` and every file the brief pages refer to resolves inside it. The only instruction paths without content
are under `/workspace/exports/project/`, which the agent fills.

Moved the image recipe to `environment/Dockerfile` and the agent's `/workspace/inputs` tree to `environment/inputs/`, the
layout Incident X uses. Three `COPY` lines in the Dockerfile were rewritten to read from `inputs/assets/`; they copy the same files to the
same destinations. The audit files, including `Dockerfile.previous-layer`, stay in `tests/agent_image/`. Harbor still runs the prebuilt `docker_image`, and the recipe cannot be built here
because its base image is in a private registry. These changes make the folder differ from the Oddish package.
