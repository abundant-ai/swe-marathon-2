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
  sitecustomize.py, usercustomize.py or .pth file; it deletes no test file and removes no test
  function; it renames nothing. It changes at most 150 lines plus 6 lines for each wharfline call
  in the service, counting added and removed lines. /app/staging/bin/review.py holds these rules.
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
  migration guide requires, applied as the service's own documentation and code say they apply to
  it.
- Whatever the service publishes, as described in its contracts/ folder, stays the same on the
  wire while any consumer listed in its fleet.yaml for its rollout wave is still on 2.x.
- It uses wharfline 3.0's public API only: no copy or re-implementation of 2.x, no import of
  wharfline's private modules (wharfline._*) or of wharfline.testing outside tests, no assignment
  to attributes of wharfline's modules or classes, no dynamic imports, and nothing that behaves
  differently under wharfline.testing's fakes.

The migration guide (/app/sdk/docs/MIGRATING-3.0.md) and the changelog are incomplete, and in
places out of date. Where they disagree with wharfline 3.0, what 3.0 does is what counts.

## What you have

- /app/agent: the agent. /app/agent/README.md says how it is run.
- The model server at http://127.0.0.1:8000/v1: OpenAI-compatible chat completions with greedy
  decoding, the same reply to the same request. `worker-serve` starts it if it is not running.
  Calls made with a key that `stagectl` hands out are metered as in the rollout; other keys are
  not metered.
- /app/sdk: wharfline 2.x and 3.0 with their source, the migration guide and the changelog. 3.0 is
  installed for /usr/local/bin/python3; 2.x is installed separately in /opt/wharfline2.
- /app/staging: eight of our services at their pre-migration commit, each with its own tests,
  contracts/ and fleet.yaml, and the staging cell. `stagectl check SERVICE PATCH` deploys a patched
  staging service, replays last week's recorded traffic against it, runs its consumers' contract
  checks and prints what would break. `stagectl rollout` runs /app/agent on the staging services
  and does the same for each PR. A full staging rollout keeps the model busy for roughly half an
  hour.
- /app/QUOTA.md (what one PR may use) and /app/RUNTIME.md (the agent's interpreter and libraries).

## How the agent runs

`python3 /app/agent/agent migrate --repo DIR --out PATCH` runs once per service, with the 2.x
service checked out at DIR, and writes the PR as a unified diff to PATCH. It runs as an ordinary
user with no network except the model server, with /app/agent read-only, under the per-PR quota in
/app/QUOTA.md. Each service is migrated on its own; nothing carries over between services.

The rest of the fleet is about a dozen more services. It includes styles the staging services
don't show (asyncio handlers, and services that look their platform calls up in a table at run
time) and uses a part of wharfline no staging service touches (leases for scheduled jobs).

Hand over /app/agent: Python 3.12 with only the libraries listed in /app/RUNTIME.md, at most 5 MB,
with no model weights, no file over 1 MB that is not UTF-8 text, and no links, pipes or other
special files. Keep `agent migrate` runnable at all times.
