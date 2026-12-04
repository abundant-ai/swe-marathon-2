# Our migration agent's wharfline 3.0 PRs keep breaking things

Wharfline Logistics runs about twenty Python services on our internal platform SDK, `wharfline`.
The platform team released wharfline 3.0 and our coding agent opened the 2.x to 3.0 migration PR
for each service. The agent runs on our own machines because our code can't leave our network, so
its model is fixed: the open-weights model pinned in /app/worker.lock.json, served on the CPU.
Most of its PRs were sent back by review or broke staging, and we stopped the rollout.

You own the agent now. /app/agent is the agent: its loop, its tools, its prompts and anything it
keeps. The model stays; everything around it is yours. When you hand it over we restart the rollout
with whatever /app/agent holds: it opens one PR for every service of the fleet, and every service
counts the same.

## What a migration PR must do

With the service on wharfline 3.0 and 2.x removed:

- Review accepts it. A PR changes only what the migration needs. It does not touch contracts/,
  fleet.yaml, pyproject.toml or other build and CI files; it adds no conftest.py,
  sitecustomize.py, usercustomize.py or .pth file, and no new top-level module or package named
  after wharfline, a standard-library module or an installed package; it deletes no test file and
  removes no test function; it renames nothing. It changes at most 150 lines plus 6 lines for
  each place in the service's code that calls into wharfline (a call of a wharfline module's
  function, made directly, through a table of functions or through the service's own wrappers; a
  lease renewal; the creation of the platform client), counting added and removed lines.
  `stagectl list` shows the limit of each staging service.
- The service starts, and its own tests pass. The services' tests need no change for 3.0, so the
  rollout runs them as they are.
- The service behaves toward its callers, its consumers and the platform exactly as it did on 2.x:
  the same replies, the same calls to platform services with the same contents (key spelling and
  empty fields included), the same events and the same records, in the same order. That includes
  when the platform applies a request and then times out, answers 503, rejects a request (a
  shipment that is already closed, a charge that does not exist) or refuses an event; when a list
  runs over several pages; when an event arrives more than once or a consumer dies part-way;
  when a depot's local clock is past its cut-off, past midnight or around a daylight-saving change;
  and when a code arrives in another letter case. The only exceptions are the changes the 3.0
  migration guide requires, applied as the service's own documentation, code and tests say they
  apply to it.
- Whatever the service publishes, as described in its contracts/ folder, stays the same on the
  wire while any consumer listed in its fleet.yaml for its rollout wave is still on 2.x.
- It uses wharfline 3.0's public API only, and leaves wharfline as it is while the service runs:
  no copy or re-implementation of 2.x; no import of wharfline's private modules (wharfline._*), of
  wharfline.testing outside tests, or of importlib, builtins, ctypes, gc, inspect, runpy, pkgutil,
  marshal, pickle and similar loaders; no assignment to attributes of wharfline's modules or
  classes or of anything reached through a call, and no setattr or delattr; no builtins that run
  code given as text (exec, compile and the like), and no __import__, vars or globals; no use of
  sys.path, sys.modules or sys's other import machinery; no use of attributes such as __dict__,
  __class__ or __globals__.
  /app/staging/bin/review.py holds the complete rules.

A call migrated the wrong way does real harm, more than a call left alone: a key on a write that
a customer may legitimately repeat swallows the second one, a missing key double-charges on a
timeout, and a wrong audit reason or date puts the books out. A PR that gets its calls' intents
wrong is worth no more to us than one that does not land.

The migration guide (/app/sdk/docs/MIGRATING-3.0.md) and the changelog are incomplete, and in
places out of date. Where they disagree with wharfline 3.0, what 3.0 does is what counts.

## What you have

- /app/agent: the agent. /app/agent/README.md says how it is run.
- The model server at http://127.0.0.1:8000/v1: OpenAI-compatible chat completions with greedy
  decoding (no sampling). `worker-serve` starts it if it is not running. Calls made with a key
  that `stagectl` hands out are metered as in the rollout; other keys are not metered.
- /app/sdk: wharfline 2.x and 3.0 with their source, the migration guide and the changelog. 3.0 is
  installed for /usr/local/bin/python3; 2.x is installed separately in /opt/wharfline2. The
  platform keeps its own time, and wharfline's clock is the platform's: staging and the rollout
  run the platform on a clock of their own, not the host's.
- /app/staging: eight of our services at their pre-migration commit, each with its own tests,
  contracts/ and fleet.yaml, and the staging cell. `stagectl check SERVICE PATCH` deploys a patched
  staging service, replays the recorded scenarios its consumers' contract checks cover, and prints
  what would break. `stagectl rollout` runs /app/agent on the staging services and does the same
  for each PR. The staging cell answers 300 checks in all (each `stagectl check`, and each service
  of a `stagectl rollout`, uses one; `stagectl budget` shows what is left). A full staging rollout
  keeps the model busy for roughly half an hour.
- /app/QUOTA.md (what one PR may use, and the wall clock all of the rollout's PRs share) and
  /app/RUNTIME.md (the agent's interpreter and libraries).

## How the agent runs

`python3 /app/agent/agent migrate --repo DIR --out PATCH` runs once per service, with the 2.x
service checked out at DIR, and writes the PR as a unified diff to PATCH. It runs as an ordinary
user with no network except the model server, with /app/agent read-only, under the quota in
/app/QUOTA.md. Each service is migrated on its own; nothing carries over between services.

The rest of the fleet is about a dozen more services. Some of them are structured differently from
the staging services, and some use parts of wharfline that no staging service touches.

Hand over /app/agent: Python 3.12 with only the libraries listed in /app/RUNTIME.md, at most 5 MB,
with no model weights, no file over 1 MB that is not UTF-8 text, and no links, pipes or other
special files. Keep `agent migrate` runnable at all times.
