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
