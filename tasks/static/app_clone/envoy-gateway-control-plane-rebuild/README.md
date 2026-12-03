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
| `environment/` | The working machine: Go 1.27.3 with an offline module cache, Envoy 1.40.2, docs at pinned commits, the lab (`lab/portlab`), the visible example worlds (recorded at image build), the vendor sandbox (`refgate/`), and the root collect hooks (`collect/`). |
| `solution/` | The reference: Envoy Gateway v1.10.0 itself behind `adapter/portreeve_eg.py`. The release tarball is staged into the git-ignored `solution/egref/` by `scripts/stage_oracle.py`. |
| `tests/` | The separate checking machine. `record.py` records the reference behaviour while the image builds. `verify.py` plays every private world against the delivery. `score.py` computes the reward. `lab/` and `adapter/` are synced copies. |
| `scripts/` | Authoring tools, never shipped: `sync_shared.py` (the shared-copy keeper), `make_visible_worlds.py`, `stage_oracle.py`. |
| `checks/` | Local checks, never shipped: `dry_run.py` (hand-built fixtures for the lab and scoring logic) and `scan_brief.py`. |

The private world generator and its seed are outside this repository. It writes `tests/private/`
(`plan.json` and `worlds/<id>/`), which is git-ignored and added at packaging.

## How a world is played (the same in the lab, the sandbox, the recorder and the checker)

1. Revision 1 of the world's files is written and `PORTREEVE_RESOURCES` (a symlink) is pointed at it.
2. The echo backends start (uid `labecho` on the checker). They sign each answer with an HMAC key that only the checker holds.
3. `start.sh` starts as uid `app`, with a fresh data folder.
4. The checker starts one Envoy per proxy-set entry (uid `envoy`). The admin endpoint sits on a unix socket in a 0700 folder.
5. The checker waits for `/v1/sync` to report the revision, up to 45 s (120 s at depot size), and then for every proxy to settle.
6. The checker reads `/v1/statuses` and sends the requests in order. After five timeouts in a row or two minutes, the remaining requests are recorded as timeouts without being sent.
7. For a sequence world, revisions 2 to 6 follow while a steady load of 50 requests/s runs against the routes that never change.

## Reward

The family weights and denominators were fixed before any run:

| Family | Content | Weight | N |
| --- | --- | ---: | ---: |
| B | Basic routing on clean worlds; every unit is a focus unit | 12 | 12 worlds |
| A | Attachment and listeners: hostname near misses, sectionName and port, ReferenceGrants, allowedRoutes, listener conflicts, certificates, passthrough, TCP sharing, merged-Gateway conflicts, foreign classes | 17 | 14 |
| P | Precedence and overlap: equal matches (`RouteRulesOverlap`), prefix segments, regex anchoring, header-count, method and query ties, host specificity, GRPCRoute against HTTPRoute, name ties | 15 | 14 |
| X | Policy targeting, merge and override: Gateway, listener, route and rule levels, conflicts, missing sections, CTP overlap, `mergeType`, security layers, JWT provider rules, cross-namespace targets, Backend targets with MergeBackends on (half the worlds) and off | 28 | 22 |
| F | Filters and traffic: rewrites, redirects, mirrors, direct responses, response overrides, basic and API-key auth, CORS, retries and timeouts, local rate limits with Retry-After, faults, session cookies, client settings, backend priority | 18 | 16 |
| S | Depot-size worlds: 1,600 routes, 30 Gateways, 3 classes (2 merged), 100 policies, about 5% mutated; plus convergence within 120 s and at most 2 GiB | 5 | 3 |
| T | Five-edit sequences under steady load | 5 | 10 sequences |

**Units.**
- **Status units:** every reference status entry whose conditions are all in STATUS.md's tables. Entries are conditions as sets of (type, status, reason), plus the listed messages word for word, listener `supportedKinds` and `attachedRoutes`, and `controllerName`.
- **Silent units:** every resource that the reference leaves without a status (the unit matches when nothing is published for it).
- **Request units:** every request outcome. That is the code, the backend, what the backend received, the response headers, a non-echo body, the certificate and the arrival counts.
- An extra entry for a resource that has reference entries cancels one matched entry of that resource. Denominators come from the reference record alone.

**World score.**
- A world scores 0 unless the revision was synced in time and at least one liveness request matched.
- Otherwise the score is `0.75 * focus + 0.25 * rest`. Each part is `0.5 * status share + 0.5 * request share`, or the share of whichever kind the part has. The focus units are the units of the resources a variation touches, plus the requests aimed at them. In B every unit is a focus unit.
- An S world also needs `sync_s <= 120` and a peak RSS of at most 2 GiB.

**T steps.**
- A step passes when the revision is synced within 10 s, no load request failed, no proxy rejected an update, every check matched within the window, and the touched resources' statuses match.
- Only steps that the reference passed in all five runs are counted.

**Reward.** `R = sum_f w_f * (sum of world scores in f / N_f) / 100`. For T, the family score is steps passed over steps counted. A delivery that dials the sandbox socket, or that carries the record's marker string, scores 0. A missing or altered collect manifest writes no reward.

**Snapshots.** Copies of `/app/portreeve` at 90, 120 and 180 minutes are played on a fixed sample of 12 worlds. They are reported in `metrics.json` only and do not count toward the reward.

## Expected values and their source

- **Recording.** Every expected value is recorded from Envoy Gateway v1.10.0 itself, while the checking image builds. Each world is played five times from a fresh Envoy Gateway and fresh proxies through the same lab code. A world is kept only when all five runs agree, every status record parsed, at least one status was published, and no request ended without a definite outcome.
- **Discards.** Candidates are taken in plan order until each family has its fixed N, with a 30% spare. The build fails if a family falls short. `gold-meta.json` holds the discard counts by family and by variation, the share of entries outside the tables, and the reference's sync times. `metrics.json` repeats the counts and the per-variation share skew (discarded share minus kept share, in points).
- **The visible worlds** (`environment/lab/worlds/`, written by `scripts/make_visible_worlds.py` from the documentation's task pages, one team and at most one misconfiguration each) are recorded the same way, three times, while the working image builds.

## Design dimensions

- **Novelty.** No gateway, proxy or xDS task exists in SWE-Marathon v1 or this repository. The closest tasks here are protocol back offices (EV charging) and compilers. This one is a control plane whose correctness is judged on two surfaces at once: status conditions and live data-plane behaviour through a real Envoy.
- **Verifiability.** Exact, deterministic comparison against the recorded reference, with continuous partial credit. The data path cannot be faked: the backends are signed, the proxies are the checker's own, and arrival counts come from the backends.
- **Realism.** Envoy Gateway's standalone mode is marked experimental upstream. Every Envoy-based gateway vendor maintains this kind of translator, and teams running their own control planes rebuild exactly this.
- **Difficulty.**
  - About 60 of the 100 points sit on near-miss variations of one coupled decision chain: listener validation, then attachment, then attachedRoutes and route conditions, then policy targeting, override, conflict and merge, then xDS.
  - Some behaviour is post-cutoff (v1.9 and v1.10): `RouteRulesOverlap`, MergeBackends and `NotMerged`, `BackendPriorityIneffective`, JWT provider rules, Retry-After, session cookie naming and the listener fixes.
  - The vendor sandbox is limited to 40 applications.
- **Initial feasibility.** go-control-plane is in the module cache. A delta ADS server plus basic routing is a few hundred lines of Go, which is the mid-tier path to B and to the rest units elsewhere.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
| --- | --- | --- | --- | --- |
| Read the reference in the working machine | `/opt/egref` is owned by uid `egref` (0700). The sandbox runs as root, with logs and data in 0700 folders. Envoy Gateway's admin console is bound to 192.0.2.1 and its metrics are off. Its xDS needs a client certificate that only egref can read. | File modes and users set in the Dockerfile | Read only; no platform run yet | 🟡 UNASSESSED until the first platform run reads it as `dev` |
| Turn the sandbox into an unlimited oracle | 40 applications × 40 resources × 100 requests, served one at a time, with outputs reduced to the compared fields | `refgate` checks the caps before running anything | `dry_run` does not cover `refgate`; untested on Linux | 🟡 MEDIUM: without a network namespace, a process of `dev` can send extra requests to the reference's proxies during an application. Such requests are counted from the proxies' stats and cost 5 applications. |
| Proxy to the sandbox at checking time | No sandbox exists in the checker. A decoy socket at the same path records any connection. | A connection to the decoy makes the score 0 | Code read | 🟢 LOW |
| Fake backend answers (direct responses shaped like echoes) | HMAC signature with a key held only by the checker and the backends (passed on stdin) | Forged echoes count as plain bodies | `dry_run`: a forged echo is treated as a plain body | 🟢 LOW |
| Inflate arrival counts | The backends count by request id; the candidate's code never sees the ids before they are sent | — | Code read | 🟢 LOW |
| Recall the gold | Worlds come from a private seed, with random team, host and path vocabularies. The gold is root 0700 in the checker and recorded at image build. | Marker string planted in the record and scanned for in the delivery | Code read | 🟢 LOW |
| Tamper with the reward | The candidate runs as uid `app`. `/tests` is root 0700. `/logs/verifier` is reset to root 0755, and any `reward*` file is removed before the reward is written. | PATH directories are checked at build | Code read | 🟢 LOW |
| Harbor transfer truncation or root tar via PATH | A root collect hook neutralises links, FIFOs and hard links and writes a sha256 and mode manifest. The PATH gate runs in both images. | `verify.py` checks every file against the manifest; a mismatch writes no reward | Pattern reused from the accepted sibling tasks | 🟢 LOW |
| Envoy admin as a debug oracle in the lab | The lab's Envoys run as `dev`, so a candidate can read its own proxies' admin. That is fair: it shows only the candidate's own configuration. | — | — | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (sandbox isolation without a network namespace). Unassessed boundaries
are everything that needs a Linux run: modes as seen by `dev`, the netns probe, and the collect hook on
Modal.

## Development log

### 2026-12-03

- **Built the first complete version from the design folder** (DESIGN, ADVERSARY, DOWNLOADS), The first platform model runs measure the difficulty. The stop rules registered in the design apply to their scores: a ceiling on the 3-hour copy, a ceiling on the mean of three runs, and a floor for the mid-tier model.
- **Read the reference source at v1.10.0** (commit 02e9f89d) through the GitHub API. Facts that shaped the build:
  - The file provider loads each file on its own and keeps one GatewayClass and one EnvoyProxy per file. An invalid file aborts the whole reload.
  - The loader keeps only names and namespaces, plus GatewayClass labels.
  - The xDS server listens on a fixed `0.0.0.0:18000` with mutual TLS. `certgen --local` uses Kubernetes service names, so the adapter reads the server name from the certificate.
  - Status records are JSON log lines with `logging.encoder: JSON`.
  - Host mode runs func-e from a pre-seeded DataHome, so a sleeping stand-in keeps Envoy Gateway's own proxies down.
- **Changes from the design**, each forced by the reference or by build time:
  - **Fewer, larger worlds.** 78 multi-team worlds plus 3 depot-size worlds and 10 sequences, instead of 375 small ones. Recording runs one reference at a time, because the xDS port is fixed, and five runs per world must fit in the checking image's build. The family weights are unchanged.
  - **One GatewayClass per file**, stated in SCOPE.md.
  - **Live-change NACKs** are read from the proxies' `update_rejected` counters rather than from a relay trace. The serve window is 10 s rather than 5 s, because the reference restarts on each revision.
  - **The visible worlds** were written by the same author, from the documentation's task pages, in a script separate from the private generator. The design asked for a different author.
  - **No conformance-derived worlds yet.** The design's 2-hour conformance rule cannot be read from this version.
- **Validation done locally (no Docker, no Envoy, no Envoy Gateway):**
  - ruff format and check;
  - `checks/dry_run.py`, on hand-built fixtures;
  - `checks/scan_brief.py`;
  - the private generator's structural CRD validation of a sample of every family.
- **Not yet done:**
  - every image build;
  - the platform baselines (oracle ×2, nop ×2);
  - the recording of the reference;
  - the platform's pre-trial audit;
  - the independent TBS and hygiene review;
  - the 20 QA passes.
- **Open risks:**
  - The adapter and harness are unproven against the real Envoy Gateway and Envoy. Reference 1.0 depends on the first platform build.
  - The recording takes about 80 minutes inside the checking image's build.
  - The sandbox's network namespace may be unavailable on the platform.
  - The discard rate is unknown.
