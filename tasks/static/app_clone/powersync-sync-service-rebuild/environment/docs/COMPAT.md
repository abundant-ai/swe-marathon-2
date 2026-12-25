# Fieldline: compatibility requirements

Fieldline takes over from PowerSync Service 1.29.1 (Postgres source, Postgres bucket storage) for
apps that are already installed on 4,000 phones and depot laptops. Those apps run the PowerSync
client SDK and will not be re-released, our deployment pipeline and our config editor read the
service's validation output, and our support team reads the sync streams when a technician calls.
Everything below is what those parts of Carrick rely on. "PowerSync" below always means
PowerSync Service 1.29.1, the version we run today; `pslab` (see `LAB.md`) runs it for you.

The PowerSync documentation pages we use are in `/app/docs/powersync/`. Where a page and the
behaviour of 1.29.1 differ, the behaviour of 1.29.1 is what our apps and tools expect.

## 1. Running the service

`/app/fieldline/start.sh` is run with `bash`, in the foreground, with the storage folder as its
working directory and only these settings in its environment (plus `PATH`, `HOME` and the locale):

| Setting | Meaning |
|---|---|
| `FIELDLINE_PORT` | TCP port to serve HTTP on, on 127.0.0.1 |
| `FIELDLINE_SOURCE_URI` | `postgresql://fieldline_sync:<password>@127.0.0.1:<port>/<database>`: the source database. The role has `REPLICATION` and `SELECT` on every table; the publication `powersync` (`FOR ALL TABLES`) exists. |
| `FIELDLINE_STORAGE_URI` | a second database on the same server, owned by the same role and empty at the first start, for the service's own storage if you want one |
| `FIELDLINE_STORAGE_DIR` | an empty folder only the service can write, kept between a start and a `compact` |
| `FIELDLINE_SYNC_CONFIG` | path of the sync config (YAML, read-only) |
| `FIELDLINE_JWT_KID`, `FIELDLINE_JWT_SECRET`, `FIELDLINE_JWT_AUDIENCE` | client token verification (section 4) |
| `FIELDLINE_ADMIN_TOKEN` | the token of the admin routes |

- `GET /probes/liveness` answers 200 within 60 seconds of the start, and while the service runs.
- `start.sh compact`, run with the same environment while the service runs, compacts the
  service's storage (section 8) and exits with status 0 when it is done.
- The service is one process tree, opens no network connection beyond 127.0.0.1, and creates its
  own replication slot on the source database (the name is yours). It is started many times,
  each time on fresh databases, under an account of its own with at most 2,048 processes,
  16,384 open files and 4 GiB per file.
- `/app/fieldline` is read-only while the service runs: it writes only under
  `FIELDLINE_STORAGE_DIR` (and `/tmp`).
- `start.sh` builds nothing and installs nothing: ship what it runs in `/app/fieldline`. Where it
  runs, the runtimes are Node.js 22 (with the packages of `/opt/kit/node/node_modules`) and
  Python 3.11 (`/opt/kit/py/bin/python`, with the packages of that environment); `bash`, the usual
  Debian tools and the Postgres 17 client tools are on `PATH`. Nothing else is installed there.
- `/app/fieldline` is copied to the machines that run it as files, folders and links. A relative
  link that stays inside `/app/fieldline` is kept; an absolute link to a place inside it is
  rewritten as the same link, relative; every other link, and any pipe, socket or device file, is
  dropped. File modes are kept.

## 2. Sync configs

Our app team writes Sync Streams configs, always with `config: edition: 3`
(`/app/docs/powersync/sync/streams/`, `sync/supported-sql.mdx`, `sync/advanced/compatibility.mdx`).
In scope: `streams` with `query` or `queries`, `with` (per stream and global), `auto_subscribe`,
`priority`, `accept_potentially_dangerous_queries`; the `config` options `edition`,
`storage_version`, `timestamp_max_precision` and `fixed_booleans_in_json`; wildcard table names
and wildcard schemas. Out of scope: `event_definitions`, `source_table_options` and
`unstable_sqlite_expression_engine` (a config using them is still validated as in section 3).
Our configs run to 40 streams and 32 KB. A config the service is started with is always valid.

## 3. Validation: `POST /api/admin/v1/validate`

Our pipeline posts every config change here before it deploys it, and our editor underlines what
the answer points at. Request: `Authorization: Bearer <FIELDLINE_ADMIN_TOKEN>` (or `Token`), body
`{"sync_rules": "<the YAML text>"}`. Answer: status 200 and `{"data": {"errors": [...],
"connections": [...]}}`, against the source database's schema at the time of the call.

- Each diagnostic is `{"level": "warning" | "fatal", "message": ..., "location": {"start_offset":
  ..., "end_offset": ...}}`. Offsets count UTF-16 code units of the submitted text (an astral
  character counts 2, CRLF counts 2), from 0, end exclusive. Diagnostics about a source table
  rather than a place in the text have no `location`.
- When the config has a fatal diagnostic, `connections` is empty and `errors` holds all of the
  config's diagnostics, warnings included.
- Otherwise `connections` holds one entry for the source connection, whose `tables` lists every
  table the config reads: one entry per table pattern, and for a wildcard pattern one per matching
  table. Each entry has `schema`, `name`, `pattern` (wildcard patterns only), `replication_id`
  (the columns the source identifies the table's rows by), `data_queries` and `parameter_queries`
  (whether the config syncs the table's rows, and whether it looks rows of the table up to
  resolve buckets) and `errors` (problems with the table itself, as `{level, message}`). The
  top-level `errors` then hold the config's warnings and every table's problems.
- Our tools rely on: the set of diagnostics (each one's level, its message word for word after
  Unicode NFC and collapsing runs of whitespace, and its offsets), and the table listing
  (schema, name, pattern, replication_id, data_queries, parameter_queries, and each table's
  problems). They ignore the order of diagnostics and of tables, `ts`, `slot_name` and the other
  fields of the connection entry. A config with one problem usually has others: every one of them
  counts, and a diagnostic PowerSync would not give counts against the answer.
- A diagnostic that reports YAML, or SQL, that does not parse is used by our editor for its level
  and start offset only: its message and its end offset are yours. Every other diagnostic of the
  same config is used in full.

## 4. Client tokens

Clients send `Authorization: Token <jwt>` (or `Bearer`). A token is accepted when it is HS256
with header `kid` equal to `FIELDLINE_JWT_KID`, signed with the bytes of the base64url (unpadded)
`FIELDLINE_JWT_SECRET`; has `sub`, `iat`, `exp` and an `aud` (string or array) that includes
`FIELDLINE_JWT_AUDIENCE`; has not expired; and lives at most 86,400 s (`exp - iat`). Other tokens
get 401. `auth.user_id()` is `sub`; `auth.parameter(name)` is the claim `name` (JSON arrays and
objects included, some of them with hundreds of entries); `auth.parameters()` is the whole payload
as JSON.

## 5. The sync stream: `POST /sync/stream`

HTTP only, answering `application/x-ndjson` (one JSON object per line), unless the client asks for
something else. The request body is the one the shipped client sends (`/opt/client`;
`/app/docs/powersync/architecture/powersync-protocol.mdx`):

- `buckets`: `[{"name", "after"}]`, the buckets the client already holds and the last op_id it
  has of each; the client resumes from there.
- `include_checksum`, `raw_data` (true: each operation's `data` is the row as JSON text),
  `client_id`, `parameters` (the client parameters, read by `connection.parameter(name)`),
  `streams`: `{"include_defaults": bool, "subscriptions": [{"stream", "parameters",
  "override_priority"}]}`.

The service answers with the six kinds of line of the protocol: `checkpoint`, `checkpoint_diff`,
`data`, `partial_checkpoint_complete`, `checkpoint_complete` and the `token_expires_in`
keepalive, as PowerSync sends them (the protocol page lists their fields).

### 5.1 Buckets

- Which buckets a connection gets, under its token's claims, its client parameters and its
  subscriptions, and what each bucket holds, is what PowerSync gives it, including when a
  connection asks for more buckets than PowerSync serves one connection.
- Each bucket entry of a checkpoint carries `checksum`, `count`, `priority` (the stream's, or the
  subscription's `override_priority`) and `subscriptions`: why the connection has the bucket, as
  `{"default": i}` (index into the checkpoint's `streams`) or `{"sub": i}` (index into the
  request's `subscriptions`). `count` is the number of operations the bucket holds up to the
  checkpoint: every PUT, REMOVE, MOVE and CLEAR still in its history, as compaction (section 8)
  leaves it.
- A full `checkpoint` line carries `streams`: every stream the connection is subscribed to, with
  `name`, `is_default` and `errors` (`[{"subscription": "default" | index, "message"}]` for
  subscriptions that could not be resolved, as PowerSync words them).
- Bucket names are yours, but stable: two connections share a bucket name exactly when PowerSync
  would give them the same bucket, and a bucket keeps its name for the life of the service.

### 5.2 Operations

- Per bucket, operations arrive in the order and of the kind PowerSync sends (`PUT`, `REMOVE`,
  `MOVE`, `CLEAR`). A row that leaves a bucket in a transaction gets a `REMOVE` there, and a
  row that enters one gets a `PUT`, in the checkpoint that carries the transaction.
- `object_type` is the stream's output table name, `object_id` its `id` column, and `data` the
  row's result columns as one JSON object, written exactly as PowerSync writes it (column order,
  number and text formats; section 9).
- A PUT's `checksum` is the first four bytes, read as an unsigned little-endian integer, of
  `sha256("put." + object_type + "." + object_id + "." + data)`. The checksums of REMOVE, MOVE and
  CLEAR operations are yours, but a bucket's checksum in a checkpoint is always the sum modulo
  2^32 of the checksums of every operation in the bucket up to the checkpoint.
- `op_id` values (decimal 64-bit strings, increasing within a bucket), `subkey`, and how
  operations are split over `data` lines are yours.

### 5.3 Checkpoints

- A connection first gets a full `checkpoint`, then `checkpoint_diff` lines for what changed:
  updated buckets with their new entries, and `removed_buckets`.
- Data is sent in priority order, with a `partial_checkpoint_complete` between priorities, as
  PowerSync does (`sync/streams/prioritized-sync.mdx`); a checkpoint of priority-0 buckets only
  gets no partial complete. Every checkpoint the client completes ends with `checkpoint_complete`.
- A checkpoint never holds part of a source transaction, and a client never completes a
  checkpoint older than one it completed before.
- Every checkpoint a connection completes holds at least everything committed in the source
  before the connection was opened, and, once a checkpoint request of that user and client has
  been acknowledged (5.4), everything committed before the request.
- A change of claims (a new token) or of the rows the config looks up to decide buckets takes the
  data away at the first checkpoint after it.

### 5.4 Checkpoint requests

The client asks for a checkpoint after every upload and waits for it before it shows the server's
data again: either `GET /write-checkpoint2.json?client_id=...` (answer `{"data":
{"write_checkpoint": "<n>"}}`) or `POST /sync/checkpoint-request` with `{"client_id",
"checkpoint_request_id"}` (answer `{"data": {"checkpoint_request_id": "<n>"}}`, the larger of the
stored and the requested id). The stream acknowledges a request by sending, on the user's
connections, a checkpoint (or diff) whose `write_checkpoint` is that number or a later one, and
only once replication has passed everything committed in the source before the request; then a
`checkpoint_complete`. Numbers are decimal and grow per user and client.

## 6. Replication

From the source by logical replication (`pgoutput` over the `powersync` publication), with an
initial snapshot of every table the config reads, in commit order afterwards, primary-key changes,
`TRUNCATE`, transactions of thousands of rows, and `TOAST` values that an update leaves unchanged
(they keep their value). Tables use their replica identity as PowerSync does.

## 7. Areas, as our sign-off weighs them

| Area | Share |
|---|---:|
| Config diagnostics (section 3): verdict, offsets and table listing | 34% |
| Config diagnostics: message wording | 7% |
| Bucket assignment (5.1), per user | 21% |
| Client consistency through whole sessions: what each installed client holds at every checkpoint it completes, acknowledgements, revocations | 8% |
| Operation streams (5.2, 5.3, 8): the lines each client gets after each change | 16% |
| Type conversion (9) | 9% |
| Scale (10) | 5% |

Each area counts our real configs and sessions at their real size: configs of up to 40 streams
with several problems each, users whose tokens and subscriptions carry hundreds of values, long
sessions with several writers, every combination.

## 8. Compaction

`start.sh compact` rewrites history as PowerSync's compaction does, without defragmenting:

1. An operation on a row (same `object_type`, `object_id` and `subkey`) followed later in the
   same bucket by a PUT or REMOVE of that row becomes a MOVE: same op_id and checksum, no row.
2. The longest run of REMOVE, MOVE and CLEAR operations at the start of a bucket becomes one CLEAR
   with the run's last op_id and the sum modulo 2^32 of its checksums.

A client resuming from before a compaction then gets the compacted operations after its `after`
position. A client must never complete a checkpoint that compaction has made inconsistent with
what it holds.

## 9. Values

Row values are converted from Postgres as PowerSync converts them under edition 3
(`sync/types.mdx`, `sync/advanced/compatibility.mdx`): per type family (integers, numeric, floats
with NaN and infinities, booleans, text, uuid, bytea, dates, times and timestamps under
`timestamp_max_precision`, intervals, JSON and JSONB, arrays, enums, domains, network types,
ranges and composite types), with booleans inside JSON structures, arrays and composites as
`fixed_booleans_in_json` says.

## 10. Scale

A source of about 1,000,000 rows in 8 tables, with a config whose streams serve 10,000 people in
1,000 teams by membership. 150 of them connect at once as soon as the service answers its
liveness probe: within 600 seconds of the service's start, each of them has completed a
checkpoint holding all of its rows. Then, while 50 transactions of 10 rows are committed per
second for 120 seconds, the 95th percentile, over every (transaction, connected member of its
team) pair, of the time from the commit to the first `checkpoint_complete` holding all of the
transaction's rows is at most 5 seconds; and the memory of the service's process tree (shared
pages counted once) stays at or under 2 GiB from the start to the end.

## 11. How our sign-off runs

Our sign-off runs each area's configs and sessions back to back, on four machines at once, each
with its own Postgres and its own start of the service. Every area has a time window, and what a
slow service has not reached when its window closes counts as not done:

| Area | Window |
|---|---:|
| Config diagnostics | 1,500 s |
| Bucket assignment | 1,200 s |
| Client consistency | 1,200 s |
| Operation streams | 1,500 s |
| Type conversion | 600 s |

Within a session: a validation answer within 20 s; a connection's first checkpoint within 120 s
of opening it; a checkpoint request acknowledged within 60 s; `start.sh compact` done within
180 s; a whole session within 600 s.

## 12. Not needed

Sources other than Postgres; MongoDB storage; RSocket and WebSocket transports and BSON lines;
editions below 3 and `bucket_definitions` (beyond the diagnostics section 3 gives for them);
`jwks_uri` and Supabase keys; the admin routes other than validation; metrics and logs.
