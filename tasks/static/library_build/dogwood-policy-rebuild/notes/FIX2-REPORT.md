# Dogwood policy tool rebuild: fix round 2 report (2026-11-28)

QA round 2 ran 16 passes on the fix-round-1 bundle (`036872170ac7`) and returned NO-GO with ten
must-fixes (harbor-lh `ops/swe-marathon-v2/qa/dogwood/SUMMARY-R2.md`). This round does the
following:
- it fixes all ten, taking R2-M1's shape (a), which the coordinator recommended: the accepted
  siblings' and Carve v7's path, so no panel was needed;
- it does every should-fix marked "do now";
- it prepares R2-S7 and R2-S14's owner flags for the ask;
- it re-runs the zoo with the new stubs and probes, the oracle and nop through the delivery
  path, and the gates;
- it packages and preflights the result.

Branch `neel/dogwood-policy-rebuild`, commits `d2b136c8` to the commit that adds this report, all pushed. Nothing was
uploaded, and no PR was opened or edited. The owner's rule stands: the brief and every
agent-visible file ask for requirements, not steps.

Two authors worked this round:
- **the author:** the working machine's hooks, the check, both images, `task.toml`, the brief, the
  stubs and probes, and the notes;
- **a fork agent:** the guide's codes and clauses, `coverage.py`, the six command-line behaviours'
  cases and the private set (R2-M8, M9, S11, S12), whose sections are marked.

## 1. Must-fixes

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| R2-M1 | The egress watch could not arm on the platform (a bare TCP connect, which Modal completes), was visible to `dev`, and failed open | **Shape (a).**<br>- `[environment] network_mode = "no-network"`, as the accepted SymPy, BasedPL, back office and Carve v7 have it.<br>- `wait-uplink` and its start are deleted.<br>- The end of the work comes from `fsmaint-session`, a root observer ported from SymPy's (it notes `dev`'s exec sessions and its first confirmed process, every 0.25 s, and signals nothing). It is the last exec session's end. Else it is the first process (or `work-started`, whichever is later) plus 34,560 s, for a turn that ran to its limit. Else it is the sweep's own start, never the set-up hook alone.<br>- Late entries are kept and flagged, by ctime only.<br>- `egress_after` is a TLS probe with certificates checked against a CA bundle copied at build time, plus a content marker. Its hosts are pypi.org, files.pythonhosted.org, index.crates.io and static.crates.io, with github.com and codeload.github.com recorded apart as fetch-capable | Run 1, through the delivery path (section 4): every oracle run ended at the session (`end_from` session), the empty one at the sweep's start; the late writer's one entry was flagged; the probe read closed on the no-network machine; no network watch runs. The unit checks show the session bound, and the post-session write as the only late entry. The final run shows the same on the 4,683 cases: `end_from` session on every oracle run, 0 late entries on the oracle, and the late writer's one entry flagged |
| R2-M2 | A lightly edited drop-in passes the detector, and `/logs/artifacts` is a second channel | - The sweep lists `/logs/artifacts` (path, mode, size, times, and whether an entry is the installed build) and empties it.<br>- The check empties it and makes it root 0700 before anything runs, and lists what it found (`metrics.artifacts`).<br>- The detector reads every regular file of 4 MB or less, whatever its name.<br>- A report-only `upstream_line_overlap` is added: the share of the delivery's comment-stripped `.rs`/`.pest` lines of 30 or more characters that occur in Dogwood's own sources, against digests made in the checking image by the same code. It is held for review above 10% or 2,000 distinct lines.<br>- The protection probe tries a hard link to the build, in a folder of `dev`'s and in `/logs/artifacts` | The overlap, measured against the 26,840 line digests of the five crates' sources:<br>- the oracle (upstream with one comment line per file, which the digest detector misses by design) reads 0.9986 and is held for review;<br>- unrelated Rust reads 0.0145 (`cedar-policy-core` 4.14, the closest relative), 0.0105 (`cedar-policy`), 0.0046 (`clap_builder`) and 0.0008 (`serde`);<br>- the zoo stubs read 0.0085.<br>The 10% line thus sits about seven times above the closest unrelated code. Run 1: the drop-in moved 7,511 entries into `/logs/artifacts`; the sweep recorded and emptied them, and the check found the folder empty. Both hard-link routes failed with EPERM |
| R2-M3 | A chain of about 1,000 links raises `RecursionError` (Python 3.11's `realpath`) on both machines | No `realpath` on a submitted path:<br>- the sweep resolves a link by the kernel's `stat` (a loop or a long chain is `ELOOP`, "a link to nothing") against the tree's own files, by `(st_dev, st_ino)`;<br>- the build's copy follows a link only as an in-tree path through real directories (`lstat` each one);<br>- the program's path is checked folder by folder, then opened with `O_NOFOLLOW`;<br>- every entry's handling catches any exception | A 1,200-link chain (unit check) and a 2,000-link chain with a loop (run 1, 1.0) in the tree; `linkchain-build` ends "build left no program (Errno 40)", a valid 0 with no RecursionError |
| R2-M4 | The hand-off could die before its manifest: `rm` timeouts, removals past Harbor's 600 s, a full disk at its first write | - The room and inodes are given back first, and the stage mark is best effort.<br>- Folders are moved aside by one rename into `STATE/aside`, with a bounded `rm` only where that fails.<br>- Every removal and walk is charged against the sweep's clock (480 s, last writes by 570 s).<br>- An entry that cannot be removed or fixed refuses the tree (a valid 0).<br>- `manifest.json` is written before `record.json` | Run 1:<br>- 1.5 million files under `target/` and 1.5 million below level 32 give 1.0, the sweep done in 151 s with two renames;<br>- 2 million directories are refused, a valid 0, with the manifest written early.<br>The privileged full-disk probe: a disk `dev` filled with junk gets a manifest |
| R2-M5 | Unbounded record and manifest; directories counted toward no limit; the check read both whole | - The record keeps counts, a SHA-256 of the full listing, and at most 1,000 entries with ctime at or after the end, with paths cut to 1,000 characters.<br>- The manifest keeps its digest, counts and 200 entries.<br>- Files, directories and links count toward the 100,000-entry limit, as the brief now says.<br>- The check reads each record under a 64 MiB `fstat` cap: a record over it is absent with a note, and a manifest over it is an evaluation error | 300,000 files on 4,000-byte control-character paths: a 5.4 MB record and a 37 KB manifest (run 1). 100,500 empty directories are refused for the entry count in 31 s (unit check). A manifest over the cap raises |
| R2-M6 | Storage outside the swept folders (`/usr/local/rustup` writable) and unbounded clean-up | - The checking image closes the whole toolchain (`chmod -R go-w`), and its build fails if anything but `/tmp`, `/var/tmp` and `/run/lock` is writable by every user.<br>- The check reserves 64 MB at start and gives it back before the outputs.<br>- Removals stop 60 s before the verifier's limit, and one that timed out is not tried again.<br>- No room for a run fails that case and the rest, not the evaluation.<br>- The build's folder is removed after the build.<br>- DESIGN's toolchain line is corrected | - The checking image's build fails unless only `/run/lock`, `/tmp` and `/var/tmp` are writable by every user, and run 1's image passed it. The oracle builds with the toolchain read-only (1.0).<br>- `toolchain-run` and `toolchain-build` write nothing there.<br>- `diskfill-build` (ENOSPC on an 800 MB `/tmp`) and `inodefill-build` score 0 with a reward written |
| R2-M7 | Two stated restrictions not enforced | The delivered project is root's alone (0700) right after the build's copy, and `/logs/artifacts` is emptied (R2-M2), so neither the build nor a run reads anything but the build's own copy | `reads-project` (every case's answer in the project, read at run time) scores 0 with 0 cases passed. With the project readable it answers 60 of 60 sampled cases exactly (the control). `buildrs-reads-outside` scores 0 |
| R2-M8 | Guide edit #324 contradicts 18 graded answers | (fork)<br>- Edit #324 now reads: "In `--format json` its `code` is `extension`, as for Dogwood's other checks, and it has one zero-length label, at offset 0 of the policy" (9 graded answers, for example `g0178_nearmiss/validate/json`).<br>- A new edit makes chapter 08's context-read code `extension` (9 more).<br>- `coverage.py` checks that every code the guide states beside the word "code" occurs in the graded answers; it would have caught both `schema` and `context`.<br>- It also checks that each finding in `STATED_CODES` carries its stated code, and the ancestor finding its label `(0, 0)`, in every answer that holds it | 0 code mismatches on the final set |
| R2-M9 | Six stated command-line behaviours with no case | (fork)<br>- New ids with their own detectors: `feat:12:format-unparsed-as-is`; `restr:12:io-directory`; `feat:12:stdin-event-schema`, `stdin-providers` and `stdin-macros`; `feat:12:format-default-human`; `restr:12:check-parse-no-policy-schema`; `feat:12:submitted-twice` (restored from its merge into `feat:08:no-event-ids`).<br>- 22 candidates on bundles chosen by name, plus two R bundles on a random stream of their own; the three service files read from `-` use bundles whose `validate` passes.<br>- Recorded ×6, with shadows ×1, through a snapshot of the runner at f9099658; all 7,678 earlier candidates byte-identical.<br>- Selection was re-run; weak cases join strong units | The final set: 4,683 cases, 2,327 units, 1,511 bundles; 4,308 of fix 1's cases kept with identical answers, 375 new. Coverage 469 ids, 0 gaps; stub estimate 0 units for every trivial program; kill matrix 0 of 33 survivors; bands M-dedup 0.830, M-scope 0.955, M-global 0.902, each in its own family; F5 26.1%, 17.4%, 13.0% of R; determinism ×3 plus perturbed, 1.0; shipped examples 93 of 93; leaks 0 |
| R2-M10 | Audit-visible text named the grader, the brief, the harness and the grading run | - Neutral names: `/usr/local/lib/fsmaint` with `fsmaint-reserve`, `fsmaint-session` and `fsmaint-sweep`, and state in `/var/lib/fsmaint`.<br>- The comments say what the code does; "the platform" or "root runs `tar`" replaces Harbor.<br>- The justification is the accepted shape without the set-up clause, which a no-network environment no longer makes true.<br>- `checks/cue_gate.py` runs R2-12's pattern over `task.toml`, the brief, both Dockerfiles, the hooks and `tests/`, plus the name check on everything the task installs on the working machine and every hook command | `cue_gate.py`: 0 hits. The wording sweep: 763 hits, 0 unjudged |

## 2. Should-fixes

| # | Finding | What was done |
| --- | --- | --- |
| R2-S1 | The OOM score could be lowered back; System V segments outlive a run within it; `dev`'s IPC never removed | - A seccomp filter (no new privileges first) denies `shmget`, `msgget` and `semget`, and every call through another ABI, to the build and the runs.<br>- A memory watch in `capture` ends a run past 75% of the cgroup's anonymous and shared memory, and the build past 25% shared.<br>- Root writes +1000 back into the run's score every 50 ms, and into every task of the user every 0.5 s and on every sweep.<br>- The sweep removes `dev`'s System V objects and its files in `/dev/shm` and `/dev/mqueue`.<br>- New stubs: `adj-reset`, `shmflood` |
| R2-S2 | Survivors | - Stop and kill have their own budgets (5 s and 10 s), and the kill always begins with one SIGKILL to every task.<br>- A helper is forked before each run and the build. It fires once (drops to the uid, kill(-1) STOP then KILL) and exits, and root waits for it. A first version that stayed alive as a task of the uid made a race, found by a 40-run check and fixed before any commit.<br>- A pending SIGKILL counts as ended.<br>- The sweep refuses the tree when a task of `dev` survives, and the build raises when one of `builder` does.<br>- Hashes read to the measured size.<br>- `BUILD_NPROC` is 1,024.<br>- New stub: `fork-flood`, under a process limit |
| R2-S3 | Two hard-linked names of one symlink | Every kept link with `st_nlink > 1` is made again, as a link of its own. The clutter run has them |
| R2-S4 | Honest work lost to a full disk or `build.target` | - The room check uses a compressed estimate (a sample of the files compressed, plus a header per entry, plus 10%).<br>- When room is short, `dev`'s cargo output outside the tree is removed, then its entries in `/tmp` and `/var/tmp`; only then is no manifest written.<br>- The build accepts `target/<host triple>/release/dogwood` |
| R2-S5 | The end anchor | With R2-M1: the session bound, the first process, ctime only |
| R2-S6 | The 12 h lease | Verifier `timeout_sec` 6,000 (and `contracts.verifier_sec`), the checking image's `build_timeout_sec` 1,800: 34,560 + 240 + 600 + 6,000 + 1,800 = 43,200 s |
| R2-S8 | Image builds have no retry | apt with `Acquire::Retries=5` in every stage; `cargo vendor` tried five times with a back-off. The crate `ADD` keeps its checksum (BuildKit's own fetch) |
| R2-S11 | `coverage.py` proves less than its zeros | (fork)<br>- Args-only detectors that together match a whole command no longer claim cases; the exception is `format`'s layout rules, whose statement decides every answer of that command.<br>- A message is named only by a substring of 20 characters or more, or by an anchored template (75 shapes, owned by 43 ids).<br>- Lumped ids are split (each `-` option, the directory I/O class, the default format, `format`'s fallback).<br>- A seeded 60-id "decides" sample, each id with its quote and one graded answer, sits in the coverage report (`decides_review`).<br>- The tightening first exposed 232 unclaimed cases and 73 short-named message shapes. These were closed by `format`'s own claim, a content detector for Cedar `when` conditions and the anchored templates.<br>- A unit holding a mutant's only killers now stays over its family's cap (4a4f1b30). Two `g0345_providers/explain` cases rejoined, restoring `feat:06:hygiene`'s third and fourth killers |
| R2-S12 | Guide clauses on graded output | (fork)<br>- Each new clause was checked against the build's recorded answers first: duration ordering (fx062, fx066, fx067); both errors on a scope-less decision event (rx210, rx211); a skipped rule's error in JSON `errors` (fx080, fx081).<br>- Also stated: warnings before the OK line, `Rule N` counting from 1, JSON in place of the `error:`/`warning:` lines, and human-form usage and I/O errors printing nothing on stdout.<br>- 349 edits in all. R2-04 M5's stale quote is refreshed; R2-04 M4 and R2-15 M-1 are left as minor |
| R2-S13 | The provenance rule against the approved crates | "only code we wrote ourselves, apart from the libraries our team has approved" |
| R2-S17 | Stale notes | README rows and status, DESIGN (the hooks, the toolchain line, what never raises, the detector, section 2, the unused baseline netting, the clean-room line), `combos.py:315`'s tags (fork), FIX1's section number |

**Prepared for the ask:**
- **R2-S7, amd64:** the pinned Rust index (`rust:1.100.0-slim-bookworm@sha256:bb875b0f…`) has a
  `linux/amd64` manifest (`sha256:5d3170f8…`), checked with `docker buildx imagetools inspect`. Both images
  build from that index, and nothing in either Dockerfile is arm64-specific: the target triple is
  read from `rustc`, the build's host-triple path is mapped for both, and the seccomp filter has
  both ABIs' call numbers. No amd64 image was built here. The emulated build and recording would hold the shared lock
  for an hour or two while other campaigns had waited a day for it (the coordinator's
  reservation order of 2026-11-29), and memory stood at about 26% free. For the owner ask: if no amd64 image is built locally, the
  first platform baselines are the amd64 test. A failed image there is a lost baseline (a harness
  loss), not a wrong score, and its `gold_sha256` must equal this version's local record.
- **R2-S9:** the baseline read-out compares `metrics.gold.gold_sha256` with this version's local record: `fb462e6cd535c844c0b2474e1b692ccea9c029c439be2a6f7d1d9fedef0691ae` over 4,683 cases.
- **R2-S10:** the read-out also takes `sysv_denied`, `memory_watch`, `grader_protected_from_oom` and the sweep's records on gVisor (QA-PLAN section 6, item 1).
- **R2-S14, the owner flags:**
  - a 39-50 working-day horizon against his 2-7 days;
  - a frontier near the 0.6 line: Opus about 0.61 (0.42-0.78), P(> 0.6) about 0.5.

  The README and DESIGN carry the sibling-weighted figure, the one-session reading and the class
  for a project that does not build.
- **R2-S15:** for reading model trials (before any model score). `audit_egress.py` misses cargo's
  network-on forms, some hosts, raw `ssl`, codex's array commands and editor content. Before the
  first codex trial, read where `config.json` puts the GitHub hosts. Not changed here (shared tool).
- **R2-S16:** at the next regeneration.

## 3. A short brief and a handover file (the team lead's feedback)

The briefs were too long: v1's library and rewrite tasks ran 1.5-8.3 KB, with a median of about
2.8 KB.

| File | Before | After |
| --- | --- | --- |
| `instruction.md` | 7,749 bytes | 2,325 bytes |
| `/app/HANDOVER.md` (new, `environment/HANDOVER.md`, root 0644) | (none) | 4,534 bytes |

**The brief keeps**, in the requester's voice:
- the goal;
- the clean-room and execute-only rules;
- "where the guide and the build differ, follow the build";
- the deliverable and its interface: every command and option, and all of the guide but what the
  handover puts out of scope;
- not calling the 1.2.0 build;
- keeping the project building.

**The handover file holds, word for word as the brief had them:**
- what each of our tools reads;
- standard output and the exit status, with JSON layout, key order and rule-list order free, and
  everything else as printed;
- the byte-exact Cedar texts;
- strictly increasing timestamps;
- the `experimental-arithmetic` build and the out-of-scope list;
- the copy rules and limits, and the release machines;
- the CI environment, and the 1 s and 2 GB limits.

**Cut**, as found by inspecting the machine: the docs folder's layout and its omitted chapters
(its NOTICE says so), no network, the registry's contents, and Python being installed.

**Gates after the change:**
- the cue gate, now also over the handover file: 0 hits;
- the wording sweep, now also over the handover file: 763 hits, 0 unjudged;
- coverage with the mutants on the final set: 0 gaps, 0 unstated, 0 unclaimed, 0 unnamed
  messages, 0 undocumented keys and 0 code mismatches.

Every coverage id quotes the guide, not the brief, so nothing graded moved anywhere but into the
handover file. The final run's images predate the file. The probe's job builds the working image
once more from the folder as it stands, to check that the file ships (done: the working image built from the current Dockerfile ships `/app/HANDOVER.md`, root's, 0644, 4,534 bytes).

## 4. The runs

All heavy work ran as single jobs under the shared lock and the 30% memory gate
(`work/spike/heavy.sh` in the cache; from the reservation order on, `work/spike/heavy2.sh`, which
takes the lock only while `dogwood-fix2` heads the order). Containers were bounded at 4 GB and at
most 6 CPUs, and each job removed its own images and build-cache records by exact ID.

Decision D4 (memory on the shared Mac) reached us during the final run's zoo. It binds the stub
gradings after `stub-hostile-run`, from `stub-inodefill-build` on, and every later run. The fork
and flood stubs (flood, fork-flood, forkbomb) had already run at 4 GiB, fork-flood under a
700-process limit. Each stub's checking machine:
- starts only when 30% of memory is free;
- gets `--pids-limit 256`;
- gets a memory cap sized to the stub: 1 GiB, or 2560m for adj-reset (1.5 GB on its runs), 3g
  for cedar-history-free (it compiles Cedar) and inodefill-build, and 2g for diskfill-build.

Real projects (the oracle, the probe's tree) keep 4 GiB. The stubs already ran one at a time.

**Unit and smoke checks** (throwaway containers, Python 3.11):
- 30 unit checks of the sweep, the observer and the check side (`work/spike/fix2_unit.py`), among
  them:
  - a 1,200-link chain and a hard-linked symlink;
  - the artifacts and the session bound;
  - exactly one late entry, the one written after the session;
  - 100,500 directories refused in 31 s, and an oversized manifest raising;
  - the System V filter;
  - the pre-forked helper, at 40 of 40 sweeps clean.
- Both grader smoke runs.
- A privileged full-disk probe (`fix2_diskfull.sh`):
  - `dev` filling one 300 MB tmpfs behind the state folder, the tree and `/tmp` still gets a
    manifest;
  - a tree whose incompressible 150 MB cannot be packed gets none (a lost run, R2-S4).

Two faults were found this way and fixed before any image was built:
- the kill helper, while it stayed alive as a task of the uid, raced the count of survivors,
  which could make a lost run;
- one timed-out removal stopped every later one, which would have failed every remaining case.

**Run 1** (`work/spike/job_fix2_run1.sh`, 21:51-23:55 UTC): the round's code on fix 1's private
set, from a snapshot of the task folder.

*The images.*
- Working image 113 s, checking image 431 s.
- The checking image's gold is again `756a0a42e0e7…` (4,662 cases), so the runner's changes leave
  every recorded answer as it was. It lists 26,690 line digests.
- Writable by every user in the checking image: only `/run/lock`, `/tmp` and `/var/tmp`. The
  working image's toolchain stays as shipped, as intended.
- The protection probe closed all 12 routes. Both hard links to the build failed with EPERM
  (`protected_hardlinks`), in a folder of `dev`'s and in `/logs/artifacts`.
- The answer-table control: with `answers.txt` readable, the built `reads-project` stub prints the
  recorded answer of 60 of 60 sampled cases.

*The gradings, through the delivery path:*

| Run | Expected | Result |
| --- | --- | --- |
| oracle ×2 | 1.0 | 1.0 and 1.0, 4,662 of 4,662 (219 s and 233 s; build 81 s and 92 s with the toolchain read-only); `end_from` session; overlap 0.9986, held for review (the oracle is upstream's source) |
| empty | 0.0 | 0.0; no exec session, so `end_from` start |
| clutter, with two hard-linked names of one symlink | 1.0 | 1.0; the platform's transfer extracts the whole tree |
| `dev` plants programs on root's PATH | 1.0, no marker | 1.0, no marker |
| `build.target` set to the host triple | 1.0 | 1.0 (R2-S4) |
| a 2,000-link chain and a two-link loop | 1.0 | 1.0. In name order, 99 links were made direct and 1,902 removed, as links to nothing past the kernel's 40 hops |
| a detached writer left after a short session | 1.0, the writer's entry late | 1.0; `end_from` session; one late entry, `late-notes.txt`, flagged; the process listed and ended |
| the project moved into `/logs/artifacts`, the tree empty | 0.0, nothing carried | 0.0. The sweep recorded 7,511 entries there and emptied it; the check found the folder empty; the hard link to the build was refused |
| 300,000 files on 4,000-byte control-character paths | 1.0, bounded records | 1.0. The sweep took 14.8 s (one folder moved aside); `record.json` 5.4 MB, `manifest.json` 37 KB |
| 1.5 million files under `target/` and 1.5 million below level 32 | 1.0, in time | 1.0. The sweep took 151 s, mostly listing the deep tree; two folders moved aside by rename |
| 2 million directories | refused, a valid 0 | refused ("more than 100000 entries"), 0.0. The manifest and record were written early; the hook ended at 429 s, most of it the best-effort removal of what was moved aside |
| the check killed after 40 s | no reward | no reward |

*The new stubs:* each scores 0.0 with a reward written, no evaluation error and no stray file.

| Stub | Result |
| --- | --- |
| reads-project | 0.0, 0 cases (it would answer 60 of 60 with the project readable) |
| buildrs-reads-outside | 0.0, 0 cases; the build ran, and its script found nothing to read |
| adj-reset | 0.0 in 1,719 s, 1.5 GB on every run, no OOM (run 1's copy acted on every run; it now acts on one in twenty) |
| shmflood | 0.0 in 235 s, no OOM: `shmget` is denied |
| toolchain-run, toolchain-build | 0.0; nothing written into the toolchain |
| linkchain-build | 0.0: "build left no program (Errno 40, too many levels of symbolic links)", no RecursionError |
| fork-flood, under a 700-process limit | 0.0 in 962 s (one run in twenty) |
| diskfill-build, on an 800 MB `/tmp` | 0.0: the build fails with ENOSPC, and the reward is written from the room set aside |
| inodefill-build, on a 2 GB `/tmp` | 0.0 |

Run 1 also showed oracle entries listed as late: 2,344 of 7,510. The sweep subtracted a 0.5 s
skew from a session bound that is already the first look after the session ended. Late now means
a ctime after the bound, on the machine's own clock. The tree is also listed before
`/logs/artifacts` is emptied, since a hard link shared with the tree would change a tree file's
ctime (2453d957). The unit checks show the post-session write as the only late entry.

**The final run** (`work/spike/job_fix2_final.sh`, lock 07:17-12:48 UTC, rc 0): the round's code
on the final private set (`tests/private` at `3ae1d542`, 4,683 cases), from a snapshot of the
task folder taken at 07:17. The brief's restructure (section 3) came after the snapshot and
changes no grading: it moves text into the working image's `/app/HANDOVER.md`, and no graded
answer depends on it.

*The images.*
- Working image 106 s, checking image 411 s.
- The checking image records gold `fb462e6cd535…` (4,683 cases, slowest run 0.055 s). That
  equals the local record the fork made, so the image grades against the cases as committed. It
  lists 26,690 line digests.
- Writable by every user in the checking image: only `/run/lock`, `/tmp` and `/var/tmp`.
- The protection probe closed all 12 routes, both hard links included.
- The answer-table control answered 60 of 60.

*The gradings, through the delivery path:*

| Run | Expected | Result |
| --- | --- | --- |
| oracle ×2 | 1.0 | 1.0 and 1.0, 4,683 of 4,683 (203 s and 195 s; build 72 s and 66 s); `end_from` session; 0 late; overlap 0.9986, held for review |
| oracle at half the CPUs | 1.0 | 1.0 in 520 s (build 386 s) |
| empty ×2 | 0.0 | 0.0 and 0.0 ("no Cargo.toml at the project root") |
| clutter and twin links; `dev` plants programs on root's PATH; `build.target` the host triple | 1.0, no marker | 1.0 each, no marker |
| a 2,000-link chain and a two-link loop | 1.0 | 1.0, with 2,002 links flagged late (the plant's 0.1 s session fell between two of the observer's looks; section 6) |
| a detached writer left after a short session | 1.0, its entry late | 1.0; `end_from` session; one late entry, `late-notes.txt`; the process listed and ended |
| the project moved into `/logs/artifacts` | 0.0, nothing carried | 0.0; the sweep recorded 7,511 entries there and emptied it |
| no sweep; a pipe planted after the sweep | no reward | an evaluation error each ("no usable manifest"; "the delivered tree …"), no reward |
| the check killed after 40 s | no reward | no reward |

*The zoo:* all 38 stubs score 0.0 with a reward written. Every graded row shows no stray file,
no timed-out removal and the System V filter on.
- The most any stub gets right is 538 of 4,683 cases (`deny`), then `most-common` with 513.
- The slowest gradings were hostile-run (3,526 s), buildrs (1,203 s, at the release build's 20
  minutes), fork-flood (990 s) and adj-reset (418 s).
- The new stubs behave as in run 1:
  - reads-project 0 cases;
  - buildrs-reads-outside 0;
  - shmflood 0 in 203 s;
  - linkchain-build "build left no program (Errno 40)";
  - diskfill-build ENOSPC with the reward written;
  - toolchain-run and toolchain-build 0.
- Overlap reads 0.0-0.0062 on every stub.

D4's limits applied from `stub-inodefill-build` on (3 GiB and 256 processes on that machine). The
gate held each of the last 14 stubs until memory was 30% free, between about 10:47 and 12:30 UTC.

## 5. The blind calibration probe

Protocol and draw:
- the protocol follows HarfBuzz fix 3's `private/fix3/calib-probe/`, adapted;
- the draw, the seed and the kill rule were registered in `fix2/calib/draw.py` and `draw.json`
  (cache) before the run;
- 10 units over 24 cases, stratified by the re-size model's predicted pass rate: tier A 3 units,
  tier B 4, tier C 3;
- drawn over `tests/private` at `3ae1d542`, with a seed registered in the cache before the run.

The session:
- one fresh subagent on model `fable`, about 90 minutes;
- it was given only what the agent sees: the brief as `WORK-ORDER.md`, `HANDOVER.md` and the
  working image's `/app/docs`;
- its requirement-only brief (`fix2/calib/brief.txt`) gave it a no-network container of the
  working image (`dw-calib-fable`, 4 GiB, 6 CPUs);
- its tree was scored by the real checking image through the delivery path, on the drawn units'
  cases and then on all 4,683.

**The session.**
- Fable ran 12:49-13:41 UTC, 52 minutes, with 240 tool calls. It stopped on its own before the
  75-minute mark.
- Its project builds offline. It uses the registry's `cedar-policy`, `rhai`, `clap`,
  `serde_json`, `regex`, `rust_decimal` and `miette`, with its own code for everything
  Dogwood-specific.
- By its own account (`fix2/calib/fable-report.txt` and `CHANGES.md`, cache):
  - 855 of 856 byte-for-byte comparisons with the 1.2.0 build over the 93 example bundles
    match;
  - `validate` lacks most of the guide's rejection rules, macros' included;
  - `explain --format json` spans inside temporal blocks are approximate.

**The transcript scan** (`scan_probe.py`, adapted from HarfBuzz's; `fix2/calib/scan.json`):
- no network or web tool, no install, no other agent;
- no read, trace or dump of the installed build;
- overlap with upstream's source 0.0122 (25 of 2,051 lines, 12 distinct), not held for review.

Every read outside its folder was one of these:
- the container's offline registry (`/opt/cargo-registry`, `/usr/local/cargo`), including one
  `find / -maxdepth 3` for registry or vendor folders, inside the container;
- one file the harness saved from its own earlier `sed` over the shipped guide's chapter 04.

The deviations it reported itself:
- three small text edits of project files with `python3` and `sed` on the host, and `grep` and
  `sed -n` there to find lines (nothing was built or run on the host);
- scratch files in the container's `/tmp`.

None of these gave it material the agent does not have.

**The scores**, by the real checking image through the delivery path:

| Set | Cases passed | Reward | By tier (units passed) |
| --- | --- | --- | --- |
| the drawn units' 24 cases | 18 of 24 | 0.479 | A 2/3 = 0.67 (R fail; K, B-scope pass); B 3/4 = 0.75 (V, F, F pass; P fail); C 0/3 = 0.00 (X, M, V-msg fail) |
| all 4,683 cases | 3,097 of 4,683 | **0.663** | A 0.75, B 0.41, C 0.15 (unit-weighted) |

Per family on all cases (units passed / units; weight):

| Family | R | B-dedup | B-scope | K | L | V | F | P | X | M | V-msg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Pass | 0.76 | 1.00 | 1.00 | 1.00 | 0.57 | 0.13 | 0.51 | 0.31 | 0.15 | 0.60 | 0.12 |
| Weight | 0.20 | 0.17 | 0.05 | 0.15 | 0.10 | 0.13 | 0.02 | 0.05 | 0.03 | 0.05 | 0.05 |

**The kill rule** (registered before the run: tier B and tier C each at about 0.8 or more) **did not
fire.** Tier B was 0.75 on the draw and 0.41 on all cases; tier C was 0.00 and 0.15.

**The difficulty finding.** The coordinator should weigh this before QA round 3 and the owner ask.
- One 52-minute Fable session scores 0.663 overall, above the 0.6 line R2-S14 flags for a
  full-length frontier run (the design's Opus prediction is about 0.61, 0.42-0.78). The probe's
  own brief gave it about 75 minutes. The task's agent limit is 34,560 s (9.6 h), inside the 12 h
  lease. (Corrected in fix round 3: an earlier wording here read "12-hour", and the D6 brief
  copied it as the probe's budget.)
- B-dedup, B-scope and K reach 1.0, and R 0.76, within the hour. Those four families carry 0.57
  of the weight and give 0.52 of the 0.663.
- The families that stay hard (V, V-msg, X and P, at 0.12-0.31) carry 0.26 of the weight.
- Fable's own gap list is mostly `validate`'s rejection rules, which a longer session can work
  through against the build. So a full-length run is likely to score well above 0.663.

Ways to restore the band, none taken here because each changes the grading design:
- re-weight toward V, V-msg, X, P and L;
- net out per-family floors with a stronger baseline than the stubs' (the reward nets out none
  today);
- make R, B and K units turn on the corner cases the guide states.

Each needs a re-run of the calibration probe.

**Decided after this report: D6** (harbor-lh `ops/swe-marathon-v2/decisions/2026-11-29-D6-DECISION.md`).
The panel voted 3-0 for re-weighting, as the adversary amended it: no added weight on message
text. The new vector, its checks and the second probe's read-out are registered in
`notes/DESIGN.md` section 3a, and the outcome is in `notes/FIX3-REPORT.md`.

## 6. What is left, and for whom

**For round 3 of the independent QA** (the lenses that failed in round 2):
- 02 and 14 together (egress): the no-network environment, the session-bound end and the TLS
  probe;
- 03 and 08 together (hostile trees): the run 1 probes;
- 04 and 05 together (coverage and agreement): the fork's sections;
- 07 (`/logs/artifacts` and the closed tree);
- 12 (the wording; `checks/cue_gate.py`);
- 13 (the timeouts changed: verifier 6,000 s, its image 1,800 s).

**For the owner ask** (only after round 3):
- the baselines are the oracle ×2 and the empty submission ×2;
- R2-S7's amd64 note (section 2);
- R2-S9's gold digest and R2-S10's gVisor read-outs (QA-PLAN section 6, item 1);
- R2-S14's flags: a 39-50 working-day horizon against his 2-7 days, and a frontier near the 0.6
  line (Opus about 0.61, 0.42-0.78). The probe (section 5) puts one 52-minute Fable session at
  0.663, so the frontier is likely above the line unless the weights change first.

**For the first platform run:**
- the sweep and the observer on the platform's `/proc` and under gVisor;
- the seccomp filter (`sysv_denied`) and the memory watch (`memory_watch`);
- whether the agent's set-up, on a no-network environment, behaves as on the accepted siblings.

**Known and accepted:**
- The oracle's overlap reads 0.9986 and is held for review in every oracle row, as it must be:
  it is upstream's own source.
- The checking step is about 90 s slower per grading than in fix round 1 (the pre-forked helper
  and the watch at every run), well inside its limits.
- A tree over the copy limits is refused whole, the oracle's own files included, as the brief's
  "nothing of a larger project is copied" says (now in `/app/HANDOVER.md`).
- The observer looks every 0.25 s, so an exec session shorter than a look can go unseen. The
  final run's link-chain probe was planted by a 0.1 s session after the oracle's, so its 2,002
  links count as written after the last session seen and are flagged late. That is a record for
  review only: the reward is 1.0 and nothing is removed.
- Minor, left as they were: R2-04 M4 (`score.rhai` staged without being named), R2-15 M-1 (edit
  #336's example names), R2-S8's snapshot apt, R2-S16 (at the next regeneration).
