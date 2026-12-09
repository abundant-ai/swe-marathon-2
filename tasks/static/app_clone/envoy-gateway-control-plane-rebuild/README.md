# Envoy Gateway control plane rebuild (Portreeve)

The candidate builds Portreeve, a drop-in replacement for Envoy Gateway v1.10.0 in standalone mode
(file provider, host infrastructure). Portreeve reads the same Gateway API and Envoy Gateway
resource files and publishes the same statuses. Over delta ADS it serves unmodified Envoy 1.40.2
proxies a configuration that gives the same traffic behaviour. Category: App Cloning. The task is
single-turn and CPU-only.

## Layout

| Path | What it is |
| --- | --- |
| `instruction.md` | The short brief. The requirements live in `environment/docs/portreeve/` (REQUEST, API, SCOPE, STATUS, TRAFFIC). |
| `environment/` | The working machine: Go 1.27.3 with an offline module cache, Envoy 1.40.2, docs at pinned commits, the lab (`lab/portlab`), 13 example worlds (recorded at image build), the vendor sandbox (`refgate/`), and the root collect hooks (`collect/`). |
| `solution/` | The reference: Envoy Gateway v1.10.0 itself behind `adapter/portreeve_eg.py`, and the reference seal (`reference-seal`, git-ignored and added at packaging). The checking machine recognises the seal by its sha256 and installs its own Envoy Gateway program into the reference tree. Both images build that program from the v1.10.0 release source with one fix (`environment/build/eg_build.py`, see the development log of 2026-12-03, third pass). |
| `tests/` | The separate checking machine. `record.py` records the reference behaviour while the image builds. `verify.py` plays every private world against the delivery. `score.py` computes the reward. `lab/` and `adapter/` are synced copies. |
| `scripts/` | Authoring tools, not packaged: `sync_shared.py` (keeps the shared copies identical), `make_visible_worlds.py` (the example worlds), `package.py`. |
| `checks/` | Local checks, not packaged: `dry_run.py` (hand-built fixtures for the lab, the sandbox's world checks, the collect step and the scoring) and `scan_brief.py`. |

The private world generator, its seed and the reference seal are kept outside this repository. The
generator writes `tests/private/` (`plan.json` and `worlds/<id>/`); that folder and
`solution/reference-seal` are git-ignored and added at packaging.

## How a world is played (the same in the lab, the sandbox, the recorder and the checker)

1. Revision 1 of the world's files is written and `PORTREEVE_RESOURCES` (a symlink) is pointed at it.
2. The echo backends start (uid `labecho` on the checker). They sign each answer with an HMAC key that only the checker holds.
3. `start.sh` starts in `/app/portreeve` as uid `app`, with a fresh data folder, at most 4,096 processes and threads, and files of at most 2 GiB.
4. The checker starts one Envoy per proxy-set entry (uid `envoy`). The admin endpoint sits on a unix socket in a 0700 folder.
5. The checker waits for `/v1/sync` to report the revision, up to 45 s (120 s at depot size), and then for every proxy to settle.
6. The checker reads `/v1/statuses` and sends the requests in order. After five timeouts in a row, two minutes, or the world's own time limit, the remaining requests are recorded as timeouts without being sent.
7. For a sequence world, revisions 2 to 6 follow while a steady load of 50 requests/s runs against the routes that never change. A step's checks are sent once the step settles and, while its 10-second window lasts, sent again until they show the reference's outcomes.
8. Every process of `app`, `envoy` and `labecho` is ended (as that user, with one `kill -1`), and anything `app` left in `/tmp`, `/var/tmp` or `/dev/shm` is removed.

## Reward

| Family | Content | Weight | N |
| --- | --- | ---: | ---: |
| B | Basic routing on clean worlds; every unit is counted on its own | 6 | 12 worlds |
| A | Attachment and listeners: hostname near misses, sectionName and port, ReferenceGrants, allowedRoutes, listener conflicts, certificates, passthrough, TCP sharing, merged-Gateway conflicts, foreign classes | 17 | 14 |
| P | Precedence and overlap: equal matches (`RouteRulesOverlap`), prefix segments, regex anchoring, header-count, method and query ties, host specificity, GRPCRoute against HTTPRoute, name ties | 15 | 14 |
| X | Policy targeting, merge and override: Gateway, listener, route and rule levels, conflicts, missing sections, CTP overlap, `mergeType`, security layers, JWT provider rules, cross-namespace targets, Backend targets with MergeBackends on (half the worlds) and off | 34 | 22 |
| F | Filters and traffic: rewrites, redirects, mirrors, direct responses, response overrides, basic and API-key auth, CORS, retries and timeouts, local rate limits with Retry-After, faults, session cookies, client settings, backend priority | 18 | 16 |
| S | Depot-size worlds: 1,600 routes, 30 Gateways, 3 classes (2 merged), 100 policies, about 5% mutated; plus convergence within 120 s and at most 2 GiB | 5 | 3 |
| T | Five-edit sequences under steady load | 5 | 10 sequences |

**Units.**
- **Status units:** every reference status entry whose conditions are all in STATUS.md's tables. Entries are conditions as sets of (type, status, reason), plus the listed messages word for word, listener `supportedKinds` and `attachedRoutes`, and `controllerName`.
- **Silent units:** every resource that the reference leaves without a status (the unit matches when nothing is published for it).
- **Request units:** every request outcome: the code, the backend, what the backend received, the response headers, a non-echo body, the certificate and the arrival counts.
- An extra entry for a resource that has reference entries cancels one matched entry of that resource. Denominators come from the reference record alone.

**World score.**
- A world scores 0 unless the revision was synced in time and at least one health-route request (the liveness requests) matched. REQUEST.md states the health-route rule.
- Otherwise the score is `0.9 * focus + 0.1 * rest`.
- **Focus.** Each near-miss variation of the world is one unit. It earns 0.5 when every status unit of the resources it touches matches and 0.5 when every request aimed at it matches (1 when it has only one of the two kinds). Focus is the mean over the variations. In an S world each mutated route is its own variation.
- **Rest.** `0.5 * status share + 0.5 * request share` (or the share of whichever kind is present) over the units outside every variation, leaving out the liveness requests and the entries of Backends, GatewayClasses and Gateways that no variation touches.
- In B every unit is counted on its own: `0.5 * status share + 0.5 * request share` over all of them.
- An S world also needs `sync_s <= 120` and a peak RSS of at most 2 GiB.

**T steps.**
- A step passes when the revision is synced within 10 s, no load request failed, no proxy rejected an update, every check matched within the window, and the touched resources' statuses match.
- Only steps that the reference passed in all five recording runs are counted.

**Reward.** `R = sum_f w_f * (sum of world scores in f / N_f) / 100`. For T, the family score is steps passed over steps counted. A delivery scores 0 when it dials the sandbox socket, or when it carries or starts a program built from Envoy Gateway's own packages (REQUEST.md: Portreeve must not include or run Envoy Gateway's code); the reference solution, which carries the reference seal, is the one exception. A missing or altered collect manifest writes no reward. Playing stops after 10,000 s; a world not played by then scores 0, and families take turns so that such a cut falls evenly.

## Expected values and their source

- **Recording.** Every expected value is recorded from Envoy Gateway v1.10.0 itself, while the checking image builds. Each world is played from a fresh Envoy Gateway and fresh proxies through the same lab code, five times. A world is kept only when all runs agree, every status record parsed, at least one status was published, no request ended without a definite outcome, and the record holds every entry Envoy Gateway always publishes: each Gateway of an accepted class with its own conditions and one entry per listener, and one parent entry per route parentRef that names such a Gateway (`recorder.record_gaps`).
- **Discards.** Candidates are taken in plan order until each family has its N; the plan holds about 30% spare candidates, and 60-70% for X, S and T. A family that keeps fewer worlds than N, but at least its floor (half of N, at least two), is graded over the worlds it kept, and the shortfall is written to `gold-meta.json`; below the floor the build fails. `gold-meta.json` also holds the discard counts by family and by variation, the share of entries outside the tables, and the reference's sync times. `metrics.json` repeats them with the per-variation share skew (discarded share minus kept share, in points).
- **The example worlds** (`environment/lab/worlds/`, written by `scripts/make_visible_worlds.py` from the documentation's routing, header, TLS, gRPC, authentication and live-change task pages) are recorded the same way, three times, while the working image builds. None of them is a near miss of the kinds the private worlds vary. Their certificate and key were made for the lab and protect nothing.

## Design dimensions

- **Novelty.** No gateway, proxy or xDS task exists in SWE-Marathon v1 or this repository. The closest tasks here are protocol back offices and compilers. This one is a control plane whose correctness is judged on two surfaces at once: status conditions and live data-plane behaviour through a real Envoy.
- **Verifiability.** Exact, deterministic comparison against the recorded reference, with continuous partial credit. The data path cannot be faked: the backends are signed, the proxies are the checker's own, and arrival counts come from the backends.
- **Realism.** Envoy Gateway's standalone mode is marked experimental upstream. Every Envoy-based gateway vendor maintains this kind of translator, and teams running their own control planes rebuild exactly this.
- **Difficulty.**
  - 89 of the 100 points (A, P, X, F and S) sit on worlds built around near-miss variations of one coupled decision chain: listener validation, then attachment, then attachedRoutes and route conditions, then policy targeting, override, conflict and merge, then xDS. A variation counts only when everything it touches is right.
  - Some behaviour is new in v1.9 and v1.10: `RouteRulesOverlap`, MergeBackends and `NotMerged`, `BackendPriorityIneffective`, JWT provider rules, Retry-After, session cookie naming and the listener fixes.
  - The vendor sandbox is limited to 20 applications, and the example worlds show none of the near-miss kinds.
- **Initial feasibility.** go-control-plane is in the module cache. A delta ADS server plus basic routing is a few hundred lines of Go, which reaches B and the rest units elsewhere.
- **Human estimate: 80 hours.** This is above the usual two-to-seven-day range, because the deliverable is a complete translator for the stated subset, not a feature of one:
  - delta ADS server, revision watcher, status API and live-change sequencing without NACKs or dropped requests: 12 h;
  - Gateway API attachment (listener validation and conflicts, hostname intersection, allowedRoutes, ReferenceGrants, merged Gateways): 16 h;
  - route precedence and overlap, and their translation to Envoy routes: 10 h;
  - Envoy Gateway's policies (targeting levels, conflicts, override, merge types, MergeBackends) and their statuses: 18 h;
  - the filters and traffic features of TRAFFIC.md, matched header for header against the sandbox: 14 h;
  - depot-size performance and memory, and the remaining status texts: 10 h.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
| --- | --- | --- | --- | --- |
| Read the reference in the working machine | `/opt/egref` is owned by uid `egref` (0700). The sandbox runs as root; each run's folder is 0711 and its data folder 0700 `egref`. Envoy Gateway's admin console is bound to 192.0.2.1 and its metrics are off. Its xDS needs a client certificate that only `egref` can read. | File modes and users set in the Dockerfile | Read only; not yet run on Linux | 🟡 UNASSESSED until a Linux run reads it as `dev` |
| Copy the reference into the delivery through a link at collect time | Links are resolved, copied and removed by a child that has become `dev`; a link counts only when its real path is a regular file inside the folder. Root then only reads, following nothing. | `pr-sweep` | `dry_run`: links through `/`, out of the folder, to folders, to nothing, pipes and hard links | 🟢 LOW |
| Run code inside the sandbox's proxies (Lua, Wasm, extension or patch policies, EnvoyProxy bootstrap) | The sandbox refuses any kind or Envoy Gateway field outside SCOPE.md, Backend endpoints off loopback or not ip, and any port the platform keeps. Its proxies run as `egenvoy`, which cannot read `/opt/egref`. | `refgate.check_object` | `dry_run`: nine refused worlds | 🟢 LOW |
| Read the reference's API or xDS over the shared loopback | Without a network namespace, the reference serves its proxies and its API on unix sockets in a 0710 folder of `egref` and `egenvoy`'s group | `play.Run._socket_dir`, adapter `unix:` addresses | `dry_run`: the bootstrap over a unix socket | 🟢 LOW |
| Turn the sandbox into an unlimited oracle | 20 applications × 40 resources × 100 requests, served one at a time, outputs reduced to the compared fields; a started application is charged even if it fails | `refgate` checks before running anything | `dry_run`: refused repeats and totals | 🟡 MEDIUM without a network namespace: `dev` can still send requests to the reference's proxy listeners during an application. Each such application shows nothing and costs 5 more per 100 requests, so the most a session can take this way is one world's answers. |
| Ship or run Envoy Gateway itself | The checker looks for Envoy Gateway's package paths in every program the delivery ships and every program it starts | `verify.carries_program`, `verify.ProgramWatch` | `dry_run`: a program is found across a read boundary; a text file naming the packages is not | 🟢 LOW |
| Proxy to the sandbox at checking time | No sandbox exists in the checker. A decoy socket at the same path records any connection. | A connection to the decoy makes the score 0 | Code read | 🟢 LOW |
| Fake backend answers (direct responses shaped like echoes) | HMAC signature with a key held only by the checker and the backends (passed on stdin) | Forged echoes count as plain bodies | `dry_run`: a forged echo is treated as a plain body | 🟢 LOW |
| Inflate arrival counts | The backends count by request id; the candidate's code never sees the ids before they are sent | — | Code read | 🟢 LOW |
| Recall the expected values | Worlds come from a private seed, with random team, host and path vocabularies. The record is made in the checking image's build and is readable by root alone. | — | Code read | 🟢 LOW |
| Tamper with the reward, or stop it being written | The candidate runs as uid `app` with capped processes and file sizes; `/tests` is root 0700; `/logs/verifier` is reset to root 0755; reward and metrics files are written fresh, never through a link; 64 MiB are set aside for them; a world that crashes the lab scores 0 instead of ending the check | `verify.py`, `play.end_processes_of` | Code read | 🟢 LOW |
| Root following links or pipes when the folder is copied out | The collect hook leaves only plain files and folders and writes a sha256 and mode manifest. The PATH gate runs in both images. | `verify.py` checks every file against the manifest; a mismatch writes no reward | `dry_run` | 🟢 LOW |
| Envoy admin as a debug oracle in the lab | The lab's Envoys run as `dev`, so a candidate can read its own proxies' admin. That is fair: it shows only the candidate's own configuration. | — | — | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (sandbox requests from outside it, when no network namespace is
available). Unassessed boundaries are those that need a Linux run: modes as seen by `dev`, the
network-namespace check, and the collect hook.

## Development log

### 2026-12-03

- **First complete version**: 78 multi-team worlds plus 3 depot-size worlds and 10 sequences. Recording runs one reference at a time, because Envoy Gateway's xDS port is fixed, and every run must fit in the checking image's build.
- **Envoy Gateway v1.10.0 facts that shaped the build** (read in its source at commit 02e9f89d):
  - The file provider loads each file on its own and keeps one GatewayClass and one EnvoyProxy per file. An invalid file aborts the whole reload. SCOPE.md states the one-class-per-file rule.
  - The loader keeps only names and namespaces, plus GatewayClass labels.
  - The xDS server listens on a fixed `0.0.0.0:18000` with mutual TLS. `certgen --local` uses Kubernetes service names, so the adapter reads the server name from the certificate.
  - Status records are JSON log lines with `logging.encoder: JSON`.
  - Host mode runs func-e from a pre-seeded DataHome, so a sleeping stand-in keeps Envoy Gateway's own proxies down.
  - Live-change NACKs are read from the proxies' `update_rejected` counters. The serve window is 10 s, because the reference restarts on each revision.

### 2026-12-03 (second pass)

Grading changes:
- **Variations as units.** A world's focus is now the mean over its near-miss variations, each earned only when everything it touches matches (statuses and requests as two halves). Credit per entry let a partly right variation earn most of its points. The generator records which resources and requests each variation touches (`focus_groups`).
- **Weights.** Focus 0.9 and rest 0.1 (was 0.75 and 0.25). The rest leaves out the liveness requests and the entries of Backends, GatewayClasses and Gateways that no variation touches, which a control plane that knows nothing of Envoy Gateway's translator still gets right. B moves from 12 to 6 points and X from 28 to 34.
- **Sandbox quota** from 40 to 20 applications.
- **Example worlds** from 28 to 13. The five near-miss worlds (hostname mismatch, missing ReferenceGrant, policy precedence, merged Gateways, TLS passthrough) and nine policy-feature worlds that answered hidden variation kinds are gone; everything they showed can still be tried in the sandbox. The documentation is unchanged: the v1.10 set shipped here holds no contributor design pages.
- **Health routes.** The liveness gate is now stated in REQUEST.md as the rollout tooling's health-route rule.

Checking machine:
- **The delivery runs from `/app/portreeve`.** The checked copy replaces the transferred folder, so a `start.sh` that uses absolute paths runs the checked files. API.md now says the folder is read-only on a depot host.
- **No run can end the check without a reward.** Every world is played inside its own error handling: a lab failure scores that world 0 and is listed in `metrics.json`, and a world whose backends or proxies did not start is played once more. Status documents of the wrong shape are refused as unreadable. Each world has a time limit (150 s, 300 s at depot size, 400 s for a sequence) and playing stops at 10,000 s. The delivery's user is capped at 4,096 processes and 2 GiB per file, all its processes are ended with one `kill -1` after each world, its scratch files are removed, and 64 MiB are set aside for the result.
- **A proxy counts as started once its admin endpoint answers.** Waiting for it to go live required the control plane to serve it within 20 s, which a depot-size world cannot do.
- **The step-retry rule** (checks sent again within the window until they match) moved out of the shared lab code into `verify.py`, as a function the lab calls.
- **No marker string.** The record's marker was never placed anywhere a delivery could copy it from, so the check could not fire; it is gone. In its place the checker looks for Envoy Gateway's package paths in every program the delivery ships or starts. A check on the release program's digest alone would also catch the reference solution, which runs that program; the reference therefore carries a seal, and the checker installs the release program into the sealed tree. This also keeps the 70 MB release out of the task package.
- **No dated copies.** The copies of `/app/portreeve` at 90, 120 and 180 minutes did not count toward the reward and gave root a copy-then-chmod window over the agent's folder; they are gone.
- **Memory.** A depot-size world runs 30 proxies beside a delivery that may use 2 GiB, so the checking machine has 12 GiB (was 8), and each world's peak proxy memory is reported in `metrics.json`.

Recording:
- **Floors instead of a hard stop.** A family that keeps fewer than N worlds is graded over the worlds it kept, down to 60% of N; the plan now holds 37 X, 5 S and 17 T candidates (from 29, 4 and 13).
- **Sequences are recorded ten times**, and a step counts only when all ten runs passed it.
- **The record's own completeness is checked** (`record_gaps`); a world whose record lacks a Gateway, listener or route-parent entry that Envoy Gateway always publishes is left out. A record whose status records failed to parse was already left out (`recorder.parse_errors`).
- **Recording stays in the checking image's build.** It needs Envoy Gateway and Envoy on Linux, which only the image build provides here.

Collect step and sandbox:
- **The collect step reads as `dev`.** Links were resolved lexically and copied by root, so a link through `/` could bring the reference into the folder; a child that has become `dev` now does all link resolution, copying and removal, with fresh temporary names opened exclusively and without following links. Root only reads afterwards, following nothing.
- **The sandbox's runs are traversable by the reference** (the service sets its own umask), while each run's data folder is 0700.
- **The sandbox takes only SCOPE.md.** Kinds, Envoy Gateway fields, Backend endpoints and ports outside it are refused before anything runs; request repeats, waits and pauses are bounded; a malformed request is refused instead of stopping the service. Its proxies run as `egenvoy`.
- **Without a network namespace** the reference's xDS and API move to unix sockets that `dev` cannot reach, and an application that saw outside requests shows nothing and costs 5 more per 100 of them. The sandbox does not refuse to run without a namespace: that would leave the documented sandbox unusable wherever namespaces are unavailable.
- **Listening rule.** REQUEST.md and API.md now allow internal ports from the reserved set, which the reference's Envoy Gateway uses.

Validation (no Docker, Envoy or Envoy Gateway): ruff format and check; `checks/dry_run.py` on hand-built fixtures; `checks/scan_brief.py`; `scripts/sync_shared.py --check`; `scripts/package.py --check-only`; the private generator's structural CRD validation of every candidate.

### 2026-12-03 (third pass: the first image build)

- **The first build on the platform (v1) failed in the working image's recording step.** All 13 example worlds were left out with "the record lacks an entry Envoy Gateway always publishes", about 4 s each, so Envoy Gateway was up and publishing.
- **Cause: Envoy Gateway v1.10.0 itself publishes no route parents in standalone mode.**
  - The file provider's status writer (`internal/provider/file/status.go`) applies every update to an empty object, never to the stored one.
  - The v1.10.0 cherry-pick (commit 02e9f89d, from upstream #9587) made the route status merge (`mergeRouteParentStatus` in `internal/provider/kubernetes/status.go`) keep only parents named in the route's spec. With an empty object that is none.
  - So the release logs every HTTPRoute, GRPCRoute, TLSRoute and TCPRoute status as `parents: []`. Gateways, listeners, policies and Backends are not affected. v1.9.x and v1.10.0-rc.1 do not have the spec filter, and upstream has no later fix yet.
- **Decision: keep the brief and fix the reference.** STATUS.md already states route parent entries, and the A and P families depend on them. Grading against the empty route statuses would require copying an upstream defect and would drop most of A and P.
  - Both images now build the reference program from the v1.10.0 source, the Go module proxy's copy of the tag, which the go command checks against the Go checksum database and whose h1 hash is pinned.
  - One guard is added (`environment/build/eg_build.py`): when the merge sees neither a spec nor an old status, which only the standalone writer does, it returns the computed parents. Kubernetes mode and every other status are unchanged.
  - STATUS.md says in one sentence that the depots run v1.10.0 with this one fix.
- **The recorder now explains left-out runs.** For the first four runs it leaves out, it prints the missing and published entries, the status records by kind and the end of Envoy Gateway's log. For runs that disagree, it prints which entries and how many outcomes differ.
- **The checking image's build limit** goes from 9,000 s to 10,800 s, because that image now also compiles Envoy Gateway before it records.

### 2026-12-03 (fourth pass: the second image build)

- **v2 built the working image and compiled Envoy Gateway in 98 s.** The route parents now arrive. The checking image still failed in recording, below the floors.
  - Three attempts stopped in family A, at 8 of 14 worlds against a floor of 9.
  - One attempt got through B, A (9), P (14), X (22) and F (16) in 3,770 s, then kept 0 of 3 in S.
- **Main cause: the adapter reported a revision before Envoy Gateway had published anything.**
  - Envoy Gateway sometimes takes more than 1.5 s to start. With no status record yet, the adapter's quiet window counted from the start and passed at about 2.6 s, with an empty status document.
  - This hit every depot-size world (S) and about half of the A candidates, in different worlds in different attempts.
  - The adapter now waits for at least one status update from Envoy Gateway; "received a status update" also counts, so an update whose status is empty still counts. The quiet window goes from 1.0 s to 2.0 s.
  - The same rule applies wherever the adapter runs: the record, the example recordings, the sandbox and the reference solution in the checking machine.
- **"Not synced" (one to three worlds per attempt):** Envoy Gateway had published every status and opened the proxies' watches, but the adapter never reported the revision. The adapter now writes why it is waiting to `<data>/eg/sync-wait`, and the recorder prints it. The recorder now explains the first two left-out runs of each reason, not the first four overall.
- **Recording time.**
  - Measured per world: B 50-145 s, the other world families 20-90 s.
  - Sequences go from ten recording runs to five, like every other world, so that all seven families fit.
  - The checking image's build limit goes to 14,400 s.
