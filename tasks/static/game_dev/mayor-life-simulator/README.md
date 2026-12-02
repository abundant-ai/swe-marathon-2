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
