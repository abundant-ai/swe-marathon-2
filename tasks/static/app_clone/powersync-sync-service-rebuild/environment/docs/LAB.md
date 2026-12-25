# The compatibility lab (`pslab`)

The lab is our staging copy of PowerSync Service 1.29.1, the version our apps use today: it runs
PowerSync on inputs you give it and shows you exactly what it answers. Staging is shared with the
rest of the platform team, so the change board has granted the Fieldline project a fixed quota of
runs, for the whole project, never reset. Under our clean-room policy for Fieldline, PowerSync's
code is not to be read, copied, traced or taken apart: the lab only answers calls.

- **300 query units.** Each config the lab runs costs the larger of two counts, and at least 1:
  1 per stream `query`, per entry of a stream's `queries`, per common table expression (`with`,
  global or per stream) and per `bucket_definitions` or event query, counted on the parsed config;
  and 1 per `query`, `queries` or `with` key written in the text. A config whose YAML the lab
  cannot read costs at least 4 units. A config inside a session costs the same as a validation of
  it.
- **40 sessions.**

A call is charged before it runs and stays charged whatever PowerSync or Postgres does with your
input: a schema or rows Postgres refuses, a config PowerSync will not start with, an answer that
is an error, a session that stops early. Only a call the lab itself fails to carry out is not
charged.

## `pslab validate SCHEMA.sql SYNC.yaml`

Loads `SCHEMA.sql` (at most 64 KB) into a fresh source database, starts PowerSync on it, and posts
`SYNC.yaml` (at most 32 KB) to `POST /api/admin/v1/validate`. You get the `data` of the answer,
without `ts` and with only `id`, `tag` and `tables` of the connection entry.

## `pslab allowance`

What is left. Free.

## `pslab run SESSION.json`

Runs one session (at most 120 seconds of wall time) and returns every line each connection
received, exactly as PowerSync sent it (up to 20,000 lines per connection). `SESSION.json`:

```json
{
  "schema": "CREATE TABLE lists (id text PRIMARY KEY, owner_id text, name text);",
  "rows": "INSERT INTO lists VALUES ('l1', 'ann', 'Groceries');",
  "config": "config:\n  edition: 3\n\nstreams:\n  my_lists:\n    auto_subscribe: true\n    query: SELECT * FROM lists WHERE owner_id = auth.user_id()\n",
  "identities": {"ann": {"sub": "ann", "claims": {"team_ids": ["t1"]}}},
  "checkpoints": "write-checkpoint2",
  "timeline": [
    {"op": "connect", "conn": "phone", "identity": "ann", "client_id": "phone-1",
     "parameters": {}, "streams": {"include_defaults": true, "subscriptions": []}},
    {"op": "barrier"},
    {"op": "sql", "statements": ["UPDATE lists SET name = 'Food' WHERE id = 'l1'"]},
    {"op": "barrier"}
  ]
}
```

`schema` and `rows` (each at most 64 KB) are run before the service starts, in a fresh source
database whose publication `powersync` is created after `schema`. Your SQL runs as the owner of
that database, not as a superuser. At most 6 identities, 300 transactions, and 24 `connect` and
`token` steps together. The steps:

| Step | What it does |
|---|---|
| `connect` | opens `conn` (or reopens it, resuming from the buckets that client holds) with a token for `identity` (`sub` and `claims`, signed by the lab), the client parameters and the stream subscriptions given |
| `disconnect` | closes `conn`; its client keeps what it holds |
| `token` | gives `identity` new `claims`; its open connections reconnect with a new token |
| `sql` | runs `statements` as one committed transaction on writer session `writer` (default `w`) |
| `begin` / `commit` | runs `statements` on writer session `writer` without committing, then commits it later |
| `upload` | one committed transaction (`statements`), then a checkpoint request for `conn`'s user and client |
| `barrier` | a checkpoint request for every open connection, then a wait until each has completed a checkpoint acknowledging it |
| `compact` | runs PowerSync's compaction to the end |
| `pause` | waits `ms` milliseconds |

`checkpoints` picks the checkpoint request route the lab's clients use: `write-checkpoint2`
(`GET /write-checkpoint2.json`) or `checkpoint-request` (`POST /sync/checkpoint-request`).

The answer holds, per connection, `lines` (the raw lines, in arrival order, across reconnects),
plus `uploads` (each upload's step and the checkpoint number it got), `stopped_at_step` and
`stop_reason` when a step failed (a barrier that did not complete within 30 seconds, a
connection that never got a checkpoint, a statement Postgres refused), and the allowance left.
