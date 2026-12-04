# Rebuild the server behind our back office

Build a replacement for Stockwell's backend so our existing web client and API
integrations can keep working. You have up to 12 hours to build and test it.

## What you have

The old server runs at `http://127.0.0.1:8080`. Its API is under `/api`, with
endpoint descriptions at `/api/openapi.json`. You may query it freely, but you
may not read, copy or modify its implementation. Use its behavior to determine
how your replacement should work.

The web client's source is in `/app/client`, and example attachments are in
`/app/samples`. Your work covers the API, including attachments and generated
documents. Our proxy serves the client, so you do not need to change or serve it.

You can create a fresh demo company with `POST /api/workspaces`. Workspaces are
independent, and each has a calendar that advances only when you move it.
Requests within a workspace identify the acting user through the `X-User`
header set by our proxy. Reproduce the demo company's behavior. Migrating our
company's records is outside this task.

The environment is offline. Use the installed tools and packages.

## Required behavior

For every API request the old server accepts or refuses, return the same status
code and JSON body. Preserve list order, message text and value types, including
the difference between `1`, `1.0` and `true`. JSON object keys may appear in
any order. A sequence of requests must leave the workspace in the same state
as it would on the old server.

For file responses, return exactly the same bytes and `Content-Type`. Support
JSON request bodies up to 6 MB and file uploads up to 64 MiB.

The responses for password sign-in, sessions, API keys, password creation and
changes, the request log and `/metrics` may differ. We do not use those features.
Workspace IDs may also differ, provided they contain only letters, digits and
underscores and have at most 40 characters.

One server must support thousands of independent workspaces. Store their data
in `DATA_DIR`. Every acknowledged change must survive a restart using the same
directory, including after the process is killed without warning.

Support up to 8 requests at a time. Our proxy gives up after 30 seconds, and each
response should take no more than about three times as long as the old server's.

## What to deliver

Put your server in `/app/server`, with an executable `/app/server/run` that takes
no arguments. It must listen on `127.0.0.1` at the port given by `PORT`, answer
`GET /api/health` within 60 seconds of each start, and keep running until stopped.
It should exit promptly on SIGTERM. Keep `/app/server/run` working at all times.

The deployment machine has 4 cores and 8 GB of memory, with the same Python
runtime and packages, Node.js and Go. Everything else your server needs must be
inside `/app/server`. Links pointing outside that directory are replaced by
copies of their targets.

Including those copies, `/app/server` may contain at most 100,000 files and
directories and use at most 1 GB. Paths inside it may be at most 1,000 bytes long,
and a file may have at most 1,000 hard links. Leave enough free disk space for
another copy of the directory. A directory that exceeds these limits or lacks
space for its copy cannot be deployed.

The server runs as an unprivileged user. It can read `/app/server` and write only
to `DATA_DIR`. It may use at most 4,096 threads, and each file it writes may be
at most 4 GB. Each process has at most 6 GB of address space. All server processes
together may use at most 6 GB of memory, including shared memory.
