# The migration agent

`agent migrate --repo DIR --out PATCH` migrates the service checked out at `DIR` from wharfline
2.x to 3.0 and writes the pull request as a unified diff to `PATCH` (paths relative to `DIR`,
`a/` and `b/` prefixes accepted).

The rollout runs it as

    python3 /app/agent/agent migrate --repo DIR --out PATCH

once per service, as an ordinary user, with `/app/agent` read-only, scratch space in `$TMPDIR`,
and the model server's address and this PR's key in `WHARFLINE_MODEL_URL` and
`WHARFLINE_MODEL_KEY`. `/app/QUOTA.md` lists what one PR may use.

Run helper scripts through the interpreter (`python3 helper.py`) or mark them executable before
the agent is handed over: a file keeps its executable bit in the rollout only if it had it then.

## What it does today

- `migrator/cli.py`: for every module that imports wharfline, sends the module and the start of
  the migration guide to the model and asks for the whole file back; then diffs the result.
- `migrator/model.py`: the client for the model server.

Nothing else: it does not read `fleet.yaml`, `contracts/` or the 2.x SDK, does not run the
service's tests, and makes one attempt per file.
