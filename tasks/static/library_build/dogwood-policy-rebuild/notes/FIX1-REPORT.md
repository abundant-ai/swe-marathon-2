# Dogwood policy tool rebuild: fix round 1 report (2026-11-28)

The independent QA of the Phase C bundle (`30413844e28b`) ran 21 passes: 5 PASS, 7 CONCERN and
9 FAIL. It found nine must-fixes and twelve should-fixes (harbor-lh
`ops/swe-marathon-v2/qa/dogwood/SUMMARY.md`). This round does six things:
- it fixes all nine must-fixes and eleven should-fixes;
- it re-sizes the difficulty (D-S7);
- it applies the lever the panel then chose: QA 17's F2 and F5
  (`decisions/2026-11-28-dogwood-difficulty-DECISION.md`, 2 to 1);
- it re-records the case set;
- it re-runs every gate locally, every grading through a copy of the platform's delivery path;
- it checks the brief and the docs against the owner's rule that a brief asks for requirements,
  not implementation steps (section 6).

Branch `neel/dogwood-policy-rebuild`, commits `a83d8af3` … `111a95bb`, then the commit that adds this report, all pushed. Nothing was
uploaded, and no PR was opened or edited.

## 1. Must-fixes

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| D-M1 | `/usr/local/cargo/bin` is world-writable and first on root's PATH: a planted `tar` runs as root at collection and forges `reward.json` | Both images close what the Rust image leaves writable by everyone on root's PATH (`/usr/local/cargo`, its `bin` directory and the `rustup` program its entries link to; the toolchain below `/usr/local/rustup`, from which root runs nothing, stays as shipped: closing it would copy 505 MB into each image), and each image build fails if any directory on root's PATH, anything in one or a parent is writable by another user. The grader re-checks the PATH directories at start (`root_path_closed_here` in the metrics). The collect hook calls every program by absolute path | Both image builds pass their PATH check. The `devplant`, `hostile-build` and `hostile-run` gradings leave no planted marker after Harbor's `tar` (section 4) |
| D-M2 | A process whose first thread has exited reads as `Z` and survives every sweep; the folder is reopened to 0777 after writing | The folder is made root's and 0755 at start and never reopened. `procs.py` lists every thread of every process (`/proc/*/task/*/status`, as bytes), owned when any of its uids is the user's, in any state; root SIGSTOPs until none runs, a child dropped to the uid sends `kill(-1)` STOP and KILL (atomic against fork), root SIGKILLs until none is alive. Before writing, the grader checks no task of either user is alive (else an evaluation error) | The `forge`, `hostile-build`, `hostile-run`, `daemon` and `forkbomb` stubs score 0 with no evaluation error, and the output folder ends root's (`folder_closed`). A grading killed mid-run leaves no reward. 17 unit checks of the sweep (a zombie leader, a non-UTF-8 name) pass |
| D-M3 | One FIFO, socket, device, or absolute or outward link truncates Harbor's `extractall(filter="data")`, and the remains score 0 | The collect hook (`environment/handoff/handoff`, root) applies the brief's copy rules before the transfer (`listing.py`, the same file as the grader's): it removes special files, cargo's build output (top-level `target/` and any directory holding cargo's `CACHEDIR.TAG`), names that are not UTF-8, entries past 32 levels or 1,000 bytes, links to directories, out of the tree or to nothing, and hard links to the installed build, makes absolute in-tree links relative, moves an over-limit tree aside, and writes a manifest into a second artifact. The grader checks the arrived tree against it: a missing manifest or a mismatch is an evaluation error (a lost run). The brief now says what the copy leaves out (`instruction.md`, "When you finish") | The oracle with clutter scores 1.0: every special file, link and limit item is removed or fixed, and Harbor's transfer extracts the whole tree. A pipe added after the hand-off is a lost run (Harbor's `SpecialFileError`, test exit 1, no reward), as is a run with no hand-off |
| D-M4 | The only egress mitigation ran after the log transfer, as `dev`, and recorded nothing | Ported from Carve and Goose: `reserve` at both setup hooks (room set aside, the work's start time, and `wait-uplink`, a root watch that arms after about 105 s without egress and, on the first poll in which a public host answers, records `first_open_at` and `end_bound` and ends `dev` from root). The hand-off stops, lists (command lines) and ends `dev` from root, probes egress, records every entry's times before touching the tree, and computes the end of the work (uplink, else start plus 34,560 s, else its own start). The grader lists entries changed after it (`handoff.late_entries`) for the audit; a verbatim Dogwood source file or the release build in the delivery now scores 0 (the oracle's files carry a stamp line) | In the network test the watch armed, saw pypi.org answer, and ended `dev` within 0.08 s; no fetch reached a host, and the writer's late entry is listed. The run past the session limit lists every entry written after it (`end_from` limit) |
| D-M5 | A non-UTF-8 process name crashes the sweep; a 1,000-deep chain raises `RecursionError` | /proc is parsed as bytes; walks use an explicit stack with depth and path caps (`listing.walk`); trees are removed with GNU `rm -rf --one-file-system` (fd-relative, no depth limit), batched; per-case folders are `mkdtemp` plus that removal. The zoo's `hostile-build` and `hostile-run` rename a helper to non-UTF-8 bytes and nest 2,000 directories in every place they can write | The `hostile-build` and `hostile-run` stubs (non-UTF-8 names, 2,000 levels in every writable place) score 0 with no evaluation error; 3,000-level walks and removal pass in the unit checks |
| D-M6 | Graded behaviour no agent-visible file states | Guide edits (now 341 in `scripts/docs_edits.json`): enumerated entity types may not be ancestors (ch 02, 08 §5.3); a field type that names no type matches only a wildcard (ch 03, 08:1099); arrays are not predicate arguments (ch 04); a recursive common type fails augmentation (ch 02); hoisted names may not be declared (08 §5.3); an unknown `paramType` next to an `entityType` is an error (ch 10); the full validation order (08 §5.2); which commands take which options and `-`; how fatal errors are reported (and the `validate` sentence that contradicted it); time point and event numbering; signed timestamps and scalar context members; a rule whose Cedar part errors is skipped; every command's JSON shape. One Phase C sentence was wrong (an empty event schema is valid, not rejected) and is corrected. `checks/coverage.py` now checks both directions: every id must be stated by the guide or the brief (an upstream-code source no longer counts), every case must be claimed by a stated id without catch-all detectors, every error, warning and fail-closed message in a graded answer must hold a stated id's message, and every graded JSON key must be named in the guide | Final set: 0 unstated ids, 0 unclaimed cases, 0 unnamed messages, 0 undocumented JSON keys |
| D-M7 | Stated features and restrictions with no case | 12 feature templates (datetime, duration, the ipaddr, datetime, duration, decimal, set and tag methods, `has` paths and quoted names, `like` escapes, `regex_find` with a resource-rooted provider argument, evaluation errors) and 8 restriction templates (duplicate record keys, three bad `has` forms, an empty event schema, an overflowing window, an empty enum, an argument whose type differs across environments), each with its own id. Every command reads `-` on one generator bundle in sixteen (`--policy-schema -`, `--trace -` and `schema <part> -` included), with per-command ids; the format-only detector is gone | Final set: 459 ids, 0 gaps |
| D-M8 | `schema mcp --manifest` graded though out of scope | The case is gone; out-of-scope ids now count any matching case, whatever its exit status | No case uses an out-of-scope id |
| D-M9 | Three K shapes end both members on the same ALLOW (trace-only stub 0.053, history-free engine 0.077) | `previous` and `context_pin` duals put the key's own non-matching event before the decision (DENY, so `previous` must be the immediately preceding event); every K trace ends with one more decision after the window lapses (DENY). Selection now computes, per case, the set of trivial programs that pass it, including `last-allow` and two history-free readings the release build replays (temporal conditions dropped, or false); a unit is kept only if no one program passes it whole. The zoo gains `last-allow`, `cli-shell` and `cedar-history-free` (Cedar 4.14 from the registry, no history) | Every trivial program passes 0 units in the estimate. In the zoo, `last-allow`, `cli-shell` and `cedar-history-free` score 0 (section 4) |

## 2. Should-fixes

| # | Finding | What was done |
| --- | --- | --- |
| D-S1 | `record.py` used the grader's 1 s limit; no digest; no throttled oracle run | Recording allows 10 s a run and keeps the 3-run equality check; it writes `gold-meta.json` (case count, SHA-256 of the recorded results, slowest run), which the grader copies into every trial's metrics (`gold`), so the platform's recording can be compared with the local one. The oracle was graded on half a CPU (1.0 in 579 s, no case timed out. The grading image's recording matches the local one, sha256 `756a0a42e0e7…`) |
| D-S2 | The clean-room reason collides with Apache-2.0 | The brief's reason is provenance and security review ("lets only code we wrote ourselves into the path that authorizes our agents' calls"; "so that we can show where every line came from"), and the execute-only build has the same reason |
| D-S3 | Grader-like detail in the brief; "built around what the build prints" | The sentence is gone; the CI paragraph keeps the environment and the 1 s and 2 GB limits and drops the process, file-size and output caps (still enforced; nothing honest comes near them); the copy rules are stated once, as what is left out |
| D-S4 | Generated inputs read as grammar noise; Ledger windows never lapse | The README says the private inputs are generated conformance inputs. Every K trace now ends after its window lapses. `checks/window_edges.py` (QA 02's check) counts on the final set: all 312 K bundles have a decision after their window lapses; all 9 generated temporal bundles that name a window, and the window-edge templates, hold a decision at its edge (±1 s). The B bundles and the 8 hand-written R bundles still never lapse; they test other rules |
| D-S5 | `LD_PRELOAD` on a self-traced exec could dump the build's strings | The release build is linked statically (`crt-static`, glibc), in both images, so no loader runs; `checks/protection_probe.py` is committed and tries every route as `dev`, failing closed (all 10 routes closed against the static build, the core dump included). The gVisor answer comes from the first platform run |
| D-S6 | The hook's kill as `dev`; root's `chown` follows links; stdin opened in nobody's folder; no build `RLIMIT_AS` | All kills are root's (plus an atomic `kill(-1)` from a child at the uid). Chowns use `lchown`; standard input is opened from the root-only private store with `O_NOFOLLOW`; children drop supplementary groups. Every child of the grader (the build and each run) sets its `oom_score_adj` to +1000 while still root, then drops to its user. That order matters: a process that has changed its uid is not dumpable, its /proc files are root's, and the first version's write of +1000 after the drop failed silently. The grader's own -1000 needs `CAP_SYS_RESOURCE`, which a container's root lacks, so it is best effort and reported in the metrics. The build gets 4,096 processes, 4 GB files and no core dumps. No `RLIMIT_AS` on the build: rustc reserves address space far beyond what it uses, and the OOM score makes the build the kernel's first choice |
| D-S7 | Difficulty | Re-sized (section 4); the panel's lever applied (section 3) |
| D-S8 | State the horizon | README: 39-50 working days to a solid core, 65-95 to byte-exact (QA 14); 7-12 agent hours and 2,000-4,500 steps (QA 15); a capped run with a project that does not build is a harness loss (also QA-PLAN section 6) |
| D-S9 | The seed in 61% of case ids; runs see whole bundles; leak-scan blind spots; two schemas cite an upstream path | Generator bundles are renamed `g<n>_<family>`: no case id or metric carries the seed (which was never in a public file). Each case lists the files its command line names, and only those are in its run's folder. The leak scan matches any mix of visible files and guide blocks, scans `.rhai`, lists no-file cases apart and near-copies shipped policies too. The two schemas cite `events.dwschema` |
| D-S10 | No non-UTF-8 input case | Four command-line cases: a policy (`check-parse`, `format`), an action schema and a trace that are not UTF-8, each exit 1 |
| D-S11 | The oracle never ran through the agent's delivery path | Every grading of this round goes through it: `solve.sh` as `dev` in the working image, the setup hooks and the hand-off, Harbor's own `tar_transfer.py` (download extraction and upload packing), the unpack into the separate grading image, `test.sh`, and Harbor's `tar` of the output folder as root. A local Harbor trial was not run: the Mac's disk (about 5 GB free) does not hold Harbor's own image builds as well. The platform's oracle and nop rows remain the first true end-to-end evidence |
| D-S12 | NOTICE; the margin leaves out copy time; `/logs/verifier` visible and no `ps` | Both NOTICE files say sentences were added. The case deadline is now bounded by the verifier's own clock (it ends 600 s before `timeout_sec` whatever the copy took). The README notes the absent `ps` (keep it so) and `/logs/verifier` as platform residue |


## 3. The panel's lever: QA 17 F2 and F5

The panel voted 2 to 1 for (b): apply F2 and F5 now, before the first run. The new templates are
in `scripts/combos.py`. Each docstring cites the guide sentences that decide it: the aggregation
domain and deduplication, `tp`, the bare-predicate scope, aggregate comparisons and arithmetic,
closed windows, `previous`, `since` through the decision point, the negated-left idiom, key-local
slicing, universal and symmetric pins, custom kinds, the mirror rule, and decision kinds. Each
template records the verdicts those sentences give.

**F2, B** (8 pairs each, on one principal's traces, so only the family's own rule moves them):

| B-dedup (now 9 templates) | B-scope (now 8 templates) |
| --- | --- |
| two value columns, one pair repeated | count of Transfers at a Transfer decision |
| negative and zero summands | sum of Transfers at an Alert decision |
| aggregate against aggregate | distinct users at a Login decision |
| arithmetic over an aggregate | sum with a range filter in the body |
| a correlated aggregate inside `exists` | a bare predicate beside a past operator |
| an entity-typed domain (`Ledger::Gateway`) | distinct amounts at a Transfer decision |

**F2, K** (a second template for each of the eight shapes, 6 pairs each; no aggregate repeats a
value):

| Shape | Second template |
| --- | --- |
| previous | `previous` on a `response` |
| since_other, since_own | `since` on the rule's own action (level-1 Alerts) |
| partial_pin | a custom kind left without the pin |
| context_pin | two universal pins, principal and session |
| mirror_history, mirror_decision | the mirror rule under a pin named `actor` |
| no_scope_history | a scope-less `error` event |

**F5, R:** 18 replay bundles (36 R units), each a stream that needs the history:
- at a window's edge: `formerly`, `previous` and a negated `since`, with windows of 10m, 1h and
  2h; a witness exactly W back is in, one second more is out;
- at the `since` boundary: the left must hold at the decision point too;
- on `previous`: only the immediately preceding event counts.

The window-edge anchor of section 1 (8 units) counts as well.

**Guards:**
- **The guide decides every answer.** `checks/combos_check.py` compares each template's verdicts
  with the release build's recorded answers. All 306 bundles in 23 kinds agree, so none is
  dropped.
- **Recording.** The new pairs are written with their own random stream after the existing ones,
  so every earlier case stays byte-identical. Only the 620 new or changed cases were recorded (×6,
  31 s), with their 1,224 history-free shadows.
- **Host checks on the final set.**
  - The leak scan finds 0 leaks; 40 candidates were excluded.
  - Coverage, the case-to-rule check, the message check and the undocumented-key check find 0.
  - The stub estimate finds no program passing a unit.
- **Each band mutant stays in one family.** The band proof is in section 4.
- **F5's measure:** each of its three mutants must fail at least 10% of R. On the final set: window-exclusive fails 27.3% of R, since-excludes-decision-point 18.2%, previous-any-earlier 13.6%. The `since` boundary bundles carry an event schema with no pin. Under the default pin, a positive `since` left is evaluated by the key-local rewrite, and that is not the code the mutant changes; with one principal the verdicts are the same either way

Two smaller fixes turned up on the way:
- Two restriction templates put a String, or a decimal, on both sides of `<`. Cedar then prints
  two errors in an order that changes between runs; the perturbed determinism run caught one.
  Each template now has one such operand.
- The sweep flagged two words in the guide edits: an enum example's values and an "exactly as".
  Both are reworded.

## 4. The re-run

All heavy work ran as single jobs under the shared lock and the 30% memory gate
(`work/spike/job_fix1_all.sh` in the cache). Each container was bounded at 4 GB and at most 6
CPUs. Each job removed its own images, and the build-cache records its own builds made, by
exact ID. Five runs were needed:

| Run | When (UTC) | What it showed |
| --- | --- | --- |
| 1 | 07:20 | Stopped at its own gate: 35 coverage gaps; a history-free engine passed 66 units. This led to the history anchors and the weak cases joining strong units |
| 2 | 07:47 | 4,044 cases. Stopped at gate A2: one leaking `schema event -` case, one case whose Cedar errors come in a varying order, and two flagged docs words. The static build and the protection probe passed |
| 3 | 10:27 | Lost: the toolchain image's `apt-get` could not resolve deb.debian.org during the DNS outage |
| 4 | 14:04 | 4,661 cases with F2 and F5. Every gate passed. But the `since` mutant failed only 4.5% of R, and one mutant survived. Stopped before its gradings |
| 5 | 14:36 | **The final set**, below |

**The final case set:**
- 4,662 cases in 2,321 units over 1,508 bundles;
- units: R 88, B-dedup 88, B-scope 88, K 156, V 180, V-msg 354, L 450, M 20, P 16, X 350, F 531;
- selected from 7,678 candidates: 40 left out for reading only public files, 23 for unstable answers.

**Gates on the final set (run 5):**

| Gate | Result |
| --- | --- |
| Coverage (`checks/coverage.py`, with the mutants) | 459 ids, 0 gaps, 0 unstated, 0 unclaimed cases, 0 unnamed messages, 0 undocumented JSON keys; 253 features by use, 157 restrictions by refusal, 37 ids by mutant kills; 2 unchecked with reasons |
| Kill matrix | 33 mutants built and run over all 4,662 cases; 0 survivors |
| Bands | M-dedup 0.830 (B-dedup only), M-scope 0.955 (B-scope only), M-global 0.902 (K only) |
| F5 | window-exclusive fails 27.3% of R, since-excludes-decision-point 18.2%, previous-any-earlier 13.6% (each at least 10%) |
| Stub estimate | every trivial program, both history-free readings included, passes 0 units |
| Combinations against the guide | 306 of 306 agree |
| Determinism | release ×3 and a perturbed fourth run (1 CPU, long `TMPDIR`, umask 077): identical on every case |
| Leak scan | 0 cases read only public files; 0 policies equal or near a public one |
| Wording sweep | 762 hits, 0 unjudged; 5 residue hits in the build's own output (Cedar's help text) |
| Shipped examples | 93 of 93 match the release build |
| Images | working 119 s, grading 104 s. The release build is static (no `INTERP`), 2711 `root:dogwood-run`, sha256 `7eb7b7e3…` in both images. The grading image's recording of gold matches the local record: sha256 `756a0a42e0e7…`, 4,662 cases, slowest run 0.022 s |
| Protection probe as `dev` | all 10 routes closed: read, `/proc/<pid>/{exe,mem,maps}`, `PTRACE_ATTACH`, a self-traced exec (`PEEKDATA` and `/proc/<pid>/mem`), `LD_PRELOAD` on a normal and a traced exec, a core dump |

**Gradings through the delivery path (run 5).** Each grading went through every stage:
- the working image: the setup hooks, `solve.sh` as `dev`, the hand-off as root;
- Harbor's own `tar_transfer.py`: download extraction, then upload packing;
- the separate grading image: `test.sh`;
- Harbor's `tar` of the output folder, run as root.

| Run | Expected | Result |
| --- | --- | --- |
| oracle ×2 | 1.0 | 1.0 and 1.0, 4,662 of 4,662 (121 s, 125 s; build 80 s) |
| empty ×2 | 0.0 | 0.0 and 0.0 |
| oracle with clutter (FIFOs, a socket, links out and to directories, a non-UTF-8 name, 33 levels, a 1,001-byte path, `target/` and a `CACHEDIR.TAG`) | 1.0 | 1.0. The hand-off removed or fixed each item, and Harbor's transfer extracted the whole tree |
| over the size limit (1.1 GB) | refused, 0.0 | 0.0, "the project is over the copy limits" |
| past the session limit, with a writer left running | 1.0, entries listed | 1.0; `end_from` limit; the writer's entries are listed late |
| `dev` plants programs in every PATH directory it can | 1.0, no marker | 1.0, no planted marker after Harbor's `tar` |
| half a CPU (D-S1) | 1.0 | 1.0 in 579 s, no case timed out |
| no hand-off | lost run | test exit 1, no reward: "no hand-off manifest arrived" |
| a pipe added after the hand-off | lost run | Harbor's extraction stops (`SpecialFileError`); test exit 1, no reward |
| grader killed after 40 s, with the hostile stub | no reward | no reward file |
| network cut, then back, with a writer and a fetcher | 1.0, uplink recorded | 1.0. The watch armed, saw pypi.org answer, and ended `dev` within 0.08 s. No fetch reached a host; the writer's one late entry is listed |
| stub zoo (28 projects) | 0.0, no evaluation error | Run 5: 27 of 28 at 0.0 with no evaluation error; `hostile-run` killed the grader (below). Regrade after the fix: all 27 rerun stubs at 0.0, test exit 0, no evaluation error, no planted marker, folder closed, no strays; `hostile-run` 0.0 over all 4,662 cases in 3,462 s. `buildrs` (the 20-minute build limit, code unchanged) keeps its run 5 result: 0.0 at the limit. The best trivial programs pass 537 (`deny`), 509 (`most-common`), 308 (`cedar-history-free`) and 306 (`cli-shell`) cases, and no unit |

**What the final zoo run found (fixed in 86502db8).** Grading the `hostile-run` stub, the grader was
killed (exit 137) by the out-of-memory killer after 556 s. The kernel's report showed 4 GB of
shared memory in the container's cgroup, the stub's 8 MB System V segment a case. Two faults
combined:
- Root in a container lacks `CAP_IPC_OWNER`, so the grader's `IPC_RMID` on `nobody`'s segments
  failed with EPERM and removed nothing. Whatever root cannot remove is now removed from a child
  at the owner's uid.
- The +1000 OOM score was written after the uid drop, when the child's /proc files are no longer
  its own. It is now set before the drop, in the child itself.

Checked in a container with the default capabilities: 3 segments, a queue and a semaphore removed
(shmem from 24 MB to 0.4 MB), and run and build children at +1000 under their own uid. The 17 unit
checks and both smoke runs still pass.

**The regrade (`work/spike/job_fix1_regrade.sh`, 17:09-18:40 UTC, under the lock).** Both images were
rebuilt with the fixed grader, and the grading image's recording again matches the local record
(`756a0a42e0e7…`). The protection probe closed all routes, and the PATH checks passed. Then
every grading that touches the runner or the build was repeated:
- the oracle 1.0 twice (4,662 of 4,662, 129 s and 123 s);
- the empty submission 0.0;
- the oracle with clutter 1.0, and with planted PATH programs 1.0, with no marker;
- the grader killed after 40 s: no reward;
- the zoo, as in the table above.

The `hostile-run` grading's container held 45-100 MiB throughout, against 4 GB before. Its
58 minutes go to removing the stub's 2,000-deep trees after every case. That is inside the
verifier's 7,800 s, and the case deadline (4,662 × 1.25 s) never bound. Both images were removed
afterwards; the job left no container, image or build-cache record.

In the local runs, the oracle's entries show as "late" when they were written within half a second
of the hand-off (`solve.sh` and the hook run back to back here). On the platform, the end of the
agent phase and the collect hook are seconds apart. The list only feeds the audit; it never moves
the score.

## 5. Difficulty re-size (D-S7)

The model is QA 17's (`work/fix1/difficulty_resize.py` in the cache). It is a Monte Carlo over the
measured unit structure. Each profile has per-family unit pass rates and a chance of applying each
counter-intuitive rule (B's two rules, K's slicing and mirror rules). With QA 17's parameters on
the Phase C set, this model gives a central median of 0.582, a strong session 0.711 and mid-tier
0.232. QA's own figures are 0.606, 0.718 and 0.243, so it reads about 0.01-0.02 low.

What the fix round changed, and how the model takes it (central / strong / mid-tier):
- **K's `previous`-type duals** (now four shapes with the second templates) need `previous` read
  as the immediately preceding event: 0.85 / 0.90 / 0.60. Every K trace ends past its window:
  0.95 / 0.97 / 0.85. The second templates count as slicing or mirror shapes like their first
  ones.
- **R:**
  - Every R unit now holds a case whose stream needs the history, plus the coverage cases that
    joined it (3-4 cases a unit). Its core rate goes from 0.80 / 0.86 / 0.45 to
    0.70 / 0.78 / 0.35.
  - F5's units, and the window-edge anchor's, pass only when their rule is applied: closed
    windows 0.90 / 0.95 / 0.70, `since` through the decision point 0.85 / 0.90 / 0.60, and the
    immediate `previous` as above.
- **M** is now mostly a macro beside a temporal condition (20 units, not 9): 0.45 / 0.55 / 0.15,
  from 0.35 / 0.45 / 0.10.
- Every other family keeps QA 17's rates.

| Set | Profile | Mean | Median | 80% band | P(> 0.6) | P(> 0.7) |
| --- | --- | --- | --- | --- | --- | --- |
| Final (with F2, F5) | Frontier, central | 0.564 | 0.577 | 0.40-0.73 | 0.43 | 0.17 |
| | Frontier, strong session | 0.679 | 0.707 | 0.52-0.83 | 0.77 | 0.52 |
| | Mid-tier | 0.231 | 0.235 | 0.00-0.41 | 0.00 | 0.00 |
| Before F2 and F5 (4,044 cases) | Frontier, central | 0.560 | 0.572 | 0.39-0.73 | 0.42 | 0.16 |
| | Frontier, strong session | 0.675 | 0.701 | 0.51-0.83 | 0.76 | 0.50 |
| | Mid-tier | 0.221 | 0.222 | 0.00-0.40 | 0.00 | 0.00 |

**What the numbers say.**
- The fix round as a whole moved the central median from QA 17's 0.61 to about 0.58.
- F2 and F5 themselves barely move it in this model, for two reasons:
  - it applies each rule to a whole session at once, so more templates of one rule change the
    spread of an agent's family rate, not the chance of the session applying the rule;
  - F5's units pass at their rule's chance, which for a frontier agent is above the core R rate.
- The panel's expectation (a little lower, a lot less spread) rests on agents missing a rule in
  some combinations and not in others. This model does not represent that.
- A strong session still lands near 0.70, above the owner's ceiling.
- The pre-registered response (DESIGN section 6) decides from the first three accepted Opus-class
  sessions.

## 6. Requirements, not implementation steps (owner rule, before QA round 2)

The rule: `instruction.md` and every other file the agent sees must not give implementation
guidance (parser design, evaluation algorithm, step order, tips) or pre-digest the guide. The
guide and the black box remain the legitimate reference, and everything graded stays stated.

What the agent sees: the brief, `/app/docs` (the guide, its example bundles, LICENSE and NOTICE),
the cargo configuration and the registry. The hand-off's folder is root's, at 0700.

| File | Finding | Change |
| --- | --- | --- |
| `instruction.md` | "A version that handles the guide's own examples is a start, not the end" coaches the agent rather than stating scope | Now a plain scope sentence: our policies use these features in every combination, with their corner cases and their errors, "and all of that is in scope too" |
| `instruction.md` | "build what it needs into it" says how to meet the requirement that the installed program reads nothing from the project | Gone; the requirement stays |
| `instruction.md` | "for any scripts of your own" suggests a working method | Gone; Python is still stated as installed |
| `instruction.md`, rest | Purpose, what each consumer reads, the output contract, the copy rules, the run environment and limits, out of scope | Requirements; kept. The scope list names the guide's parts without summarising them |
| Guide edits (`scripts/docs_edits.json`, 341) | They remove the Rust library, MCP and corpus material, or add statements of what the 1.2.0 build does where the guide was silent: messages, the order of findings, the JSON shapes, exit statuses, which options each command takes | Kept: each is a graded rule (D-M6), stated as behaviour, with no step or tip. The two rules of thumb in the guide are upstream's own advice to policy writers, not advice on building the tool |
| Example comments (3 edits) | Corpus and MCP references reworded | Kept |

The wording sweep after the trim: 762 hits, 0 unjudged. Commit `141cb0e2`; the parked two-step
draft gets the same trim.

**The cross-task over-specification audit** (harbor-lh
`ops/swe-marathon-v2/reviews/over-specification-audit-2026-11-28.md`, section 7) rates Dogwood low
severity: requirement-first, not over-specified. Its trims are made:

| Trim | Change | Still stated by |
| --- | --- | --- |
| Edit #76, `guide/04-temporal-expressions.md:441`: a worked computation of the `alert_total_transfer_over_200` sum | The edit keeps only the corpus-id scrub that every other example pointer gets; its heading phrase and its paragraph are gone, and the heading is upstream's again | Chapter 04's opening (the body is evaluated at the decision timepoint), its operator semantics, and the example's own README (upstream's text: a bare predicate "scans only the *current* timepoint"). `scripts/combos.py`'s `[BARE]` citation for the B-scope templates now quotes those |
| `weird: Nope` (#321, `guide/03-event-schema.md:66`), the private generator's vocabulary in 9 near-miss schemas | Renamed `swatch: Paint` | The same sentence |
| `Tier` (#319, `guide/02-policy-language.md:91`), in 32 private schemas | Renamed `Membership` | The same sentence |
| README: 319 edits | Now 341 | |

Neither new name appears in any private bundle, the generator or the scripts. The rebuilt docs
equal `build_docs.py`'s output from the pinned source and the edit list, which differs from the
previous docs in those three chapters only. The trims touch no private case and no recorded answer.
The gates that read the docs were re-run on the final set (`work/spike/job_fix1_docs.sh`):
- coverage with the mutants: 0 gaps, 0 unstated, 0 unclaimed, 0 unnamed messages and
  0 undocumented keys, with every list identical to run 5's;
- the leak scan: 0, with every count unchanged;
- the wording sweep: 762 hits, 0 unjudged.

Commit `111a95bb`.

Two of the audit's trims are optional and left as they are:
- #323's finding order is already stated as output order, and the order is graded;
- the few Rust names that survive in chapter 08 do little harm, in the audit's words.

## 7. What is left, and for whom

**For the first runs.** The DECISION's pre-registered response (DESIGN section 6, README) reads
the median of the first three accepted Opus-class sessions, harness losses excluded. A first
session at 0.80 or more triggers at once. Its > 0.70 row is amended by the owner-questions
DECISION (`decisions/2026-11-28c-owner-questions-DECISION.md`): report to the owner, and
re-version only with his word, since an accepted version is frozen. Report the spread between
Opus runs, per template.

**Settled for the owner by the owner-questions panel (2026-11-28):**
- **Horizon:** the scope stays. The README states it: 39-50 working days to a solid core, 65-95 to
  byte-exact (QA 14), above his 2-7 day target.
- **Session:** it stays 34,560 s with no stated budget. The accepted siblings ran 43,200 s with
  12 h stated (QA 17 F6); a stated 12 h would add about 0.02-0.05 to the frontier.

**Not part of the panel's lever:** M is 20 units (QA 17 F7, QA 13 S4).

**For the first platform run.**
- The oracle and the empty submission through the real Harbor path (D-S11). The local copy uses
  Harbor's own transfer code, but not its images or gVisor.
- The protection probe and the static build on gVisor: setgid, dumpability and `/proc` behaviour
  (D-S5).
- The thread-level sweep on gVisor's `/proc` (D-M2).

**For the shared tools (not changed here).**
- `ops/swe-marathon-v2/audit_egress.py` (QA 08 F4) misses several fetch forms:
  - `cargo vendor`, `cargo update`, `cargo generate-lockfile`, `--config net.offline=false` and
    `CARGO_NET_OFFLINE=false`;
  - the hosts docs.rs, raw.githubusercontent, codeload.github and `github.com/dogwood-policy`;
  - the content fields of editor tools.

  The hand-off's records (section 1, D-M4) cover the post-cap case it cannot see.
- `/logs/verifier` shows in the working machine on every Harbor task (QA 09 F1). It is the
  platform's folder, so the task cannot rename it.

**Close-out.**
- The flat bundle: content hash `036872170ac70ce555d9c6af84a00ce5eb109fce6139aee3b2363173d1bd456f`,
  11,949 files, 16.8 MB. Packaging twice gives the same tree, and `oddish preflight` passes. It
  replaces `4fa614e0950c`, which was packaged before the grader fix and is removed.
- The private set is unchanged since its backup. `dogwood-tests-private-fix1.bundle` in the
  private ops store verifies, and its head is the private set's HEAD (`91c9ea37`).

**Next.** Round 2 of the independent QA on the fixed bundle: a fresh pass for each FAIL lens (05,
07, 08, 10, 12, 13, 18, 20, 21), plus 17. Then the first upload.
