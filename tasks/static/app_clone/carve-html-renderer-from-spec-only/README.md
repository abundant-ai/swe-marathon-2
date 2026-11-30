# Carve renderer from the specification

Author notes. Nothing in this file is shipped to the agent or to either image.

The agent gets the normative specification of Carve, a markup language derived from Djot, and the
pages of its documentation site, and writes `/app/rebuild/carve`, a renderer that must turn any
Carve document into exactly the HTML that carve-rs 0.1.14's `carve` command writes. It never sees
carve-rs, any other Carve engine, the executable spec model, the conformance corpus or pack, or a
single rendered example beyond what the specification and the documentation pages themselves
show. This is idea 10 of the owner's sheet, "spec only, no binary": implement a post-cutoff tool
from its docs alone, graded by hidden tests recorded from the real one. A judge panel chose the
target (the decision records).

One step is implemented. See [Remaining work](#remaining-work).

## Pins

| What | Pin |
| --- | --- |
| Specification | markup-carve/carve (MIT), tag `0.1.14`, commit `51c5631541efb60faad51f81ac7dbf881150b757` (2026-11-12) |
| Original | markup-carve/carve-rs (MIT), tag `0.1.14`, commit `0a56283f1e745643bc78cdd6fb11ac7344fb88c7` (2026-11-12); its `tests/spec` submodule pins the spec commit above, and its release notes say it implements the 0.1.14 spec |
| Original's build | the release asset `carve-0.1.14-x86_64-unknown-linux-musl.tar.gz`, sha256 `af082997672a9dc12a36a48a2dc4a72d0541b7418eb6a1c57b57f1068c0fc4ac`; its `carve` binary (static-pie, 16,216,144 bytes) sha256 `05d0898dd1c8918adee5a3b2e5a1ae1b5697acd75c7b692bf4a4ea0e4fae2048` |
| Local build (selection and checks only) | `carve-0.1.14-aarch64-apple-darwin.tar.gz`, sha256 `6787862ceef5241f0967326520d33fbff378d5db45110f2c81294e37c605f9ba`; binary sha256 `10257b84a0eff11cf26455914707cbab1ee049022204a61c06914f654422c591` |
| Spec model and Djot engine (selection and the baseline only) | carve's `scripts/spec/` at the spec commit with ohm-js 17.5.0; djot.js (`@djot/djot`) 0.3.2, the version the spec repository locks |

All pins live in `scripts/carve_text.py`; `package_step.py` and `install.py` refuse any other
archive or binary.

## Development log

### 2026-12-01 — v11: a runtime's name refuses nothing; one architecture; no inspection passes unfinished

- **Why.** v10's baselines graded right, but a review before delivery found three gaps. v11 closes
  each one and the whole class it belongs to.
- **A name alone refused a tree.**
  - Before, the markers of a foreign runtime counted in any file, and QuickJS's list held its name
    twice. So a note naming QuickJS twice scored 0.
  - Now the markers count only in native code: a file or archive member holding an ELF header.
    Notes, comments, sources and copied documentation are never refused for naming a runtime.
  - QuickJS's second spelling gives way to `JS_NewRuntime`, which public QuickJS builds keep,
    stripped or not. No list holds two spellings of one word.
  - A local tree carrying every marker of every runtime, in a note and in a comment, scores as the
    reference does.
- **One architecture, as stated.**
  - Every image is pinned to x86-64 and stops on any other architecture. The arm64 and live-ports
    paths are gone, so every package comes from the dated snapshot.
  - The handover says this machine is x86-64 too, that Python and the C library come from that
    snapshot here and on the build machines, and that Go and Rust come from their own releases.
- **An inspection that cannot finish is an error, never a pass.**
  - In the sweep:
    - a listing of the session's threads that cannot be made is a fault;
    - a missing user is an unknown count, not 0;
    - entries move until a pass moves none;
    - a listed tree whose record cannot be written is a fault.
  - In the grader, these are now errors, not a pass and not the tree's 0:
    - an unreadable `/proc`, or a process outliving its kill by 60 seconds;
    - an unreadable part of the tree in the seal or the engine scan;
    - a program `stat` that fails for any reason but absence.
  - An archive the scan cannot read to its end is still listed and graded, as before. The
    fingerprint does not depend on reading it.
- **Unchanged.** No case, weight or scorer changed. The reference scores 1.0 and every stub 0.

### 2026-11-30 — v10: apt on the agent's machine as the base image left it; Go and Rust from pinned releases

- **Why.** All three of v9's first model runs lost their start. The harness's own agent setup runs
  `apt-get update` and installs its packages as root in the agent's container, and the image's apt
  sources still named the dated snapshot. That service crawled, so the setup step ran past its
  360-second limit. One baseline also lost its start when the agent image's 243 MB from the
  snapshot ran past the hour allowed for the build.
- **apt as the base image left it.**
  - The agent image still installs its packages from the dated snapshot.
  - Then it puts back the base image's own sources file, a copy taken before any change, and
    removes the build's retry settings. The build stops if "snapshot" is left anywhere in
    `/etc/apt`.
  - So apt at run time reads the standard Ubuntu archive, as it did up to v5.
  - The agent runs as `dev`, with no network, so this gives it nothing new.
- **Go and Rust from their own releases.**
  - Go 1.22.2 and Rust 1.75.0 (rustc, its standard library and cargo) come from dl.google.com and
    static.rust-lang.org. Each archive is pinned by SHA-256 for amd64 and arm64, and each download
    is retried and checked before it is unpacked.
  - `GOTOOLCHAIN` is `local`, as in Ubuntu's package.
  - The snapshot download drops to about a third: Python, gcc and the tools.
- **Grader unchanged.** Its image, code and data are v9's.

### 2026-11-30 — v9: images that build through a slow or failing archive, and a record no copy can cut

- **Why.** The verifier image builds when grading starts, possibly 12 hours into a run. Two of
  v7's four verifier builds on one provider stopped on the snapshot service: a 9-minute crawl, then a
  503. A failed build is a lost attempt, and the re-grade that follows reads a stored copy without
  execute bits (v8 restores them from the record). v8's baselines did the same on four of eight
  first builds on that provider. Each fetched about 225 MB from the snapshot at 0.4-0.8 MB/s, and
  most of it was the Go, Rust and C toolchains.
- **A grader without compilers.**
  - The grader image installs Python 3.12, the C runtime (named, so it takes the snapshot's
    version), certificates, procps and util-linux.
  - It reads only the main component of the snapshot's release and updates pockets, and checks that
    the narrowing took effect.
  - The grader never compiles. Every honest tree on hand is a Python program, and a compiled Go,
    Rust or C program runs without its compiler on the same C runtime.
  - The brief and handover now say that where the renderer runs there is Python 3.12 and the same C
    library, but no compiler. The agent's image keeps all four toolchains.
- **Images.**
  - Every package fetch is retried and timed out (apt's own `Acquire::Retries` and timeouts).
  - Every update and install, the certificates step included, is tried up to four times, a minute
    or more apart.
  - Each attempt reads the same dated snapshot. So a slow or briefly failing archive delays the
    build instead of failing it, and the images stay pinned.
- **Every failure path is the machine's, never a 0 for honest work.**
  - A build that still fails is a lost attempt.
  - A re-grade from a copy that dropped execute bits restores them from the install record.
  - A program that arrived without an execute bit, with no mode for it in the record, is an
    evaluation error.
  - A program with no execute bit as installed is still the tree's 0, with its own note.
- **The record.**
  - The program's own entry is also in the record's head, so a record cut short of entries still
    gives its mode.
  - A malformed entry is skipped rather than dropping every mode.
  - A record that is a link or too large gives none.
  - `metrics.json` counts the modes the record gave (`modes.listed`, `modes.program_listed`).

### 2026-11-30 — v8: the program's execute bit as installed, and the machine's faults as errors

- **Why.** v7's baselines graded the reference 1.0 on some runs and 0 on others. In the two runs that
  gave 0, the first attempt's verifier image did not build: the package step crawled on the dated
  snapshot service and then got a 503. The re-grade that followed ran the verifier alone on a stored
  copy of the artifacts, which keeps the files but not their execute bits. So `/app/rebuild/carve`
  arrived present (the same sha256 and size) but not executable, and no case ran. The hosts of those
  re-grades happened to be gVisor; that was not the cause.
- **Modes as installed.** The sweep now records each file's execute bit (`exec` in its record) where
  the tree was made. `seal()` gives every file listed at the size it arrived with the mode it had as
  installed, and counts the files whose execute bit the copy dropped or added (`modes` in
  `metrics.json`). A program with no execute bit as installed still scores 0, with a note saying so;
  a missing one or one that is not a regular file likewise.
- **The machine's faults.** An executable that the machine still cannot execute is an evaluation
  error that names the mount, never a 0 (`unrunnable`). `metrics.json` records the program's mode,
  whether the verifier may execute it, the mount that holds it, and the verifier's ids and
  capabilities.
- **Checked against the rest of the class.** The seccomp filter, the rlimits, the process and
  thread scans of `/proc` and the network self-test behaved the same on those hosts (`metrics.json`
  of the 0 runs). ctime decides nothing in grading.

### 2026-11-29 — v7 re-check fixes: probes of their own, hardening cases, WebAssembly refused

- **Why.** The targeted re-check of the fix round said no-go. The probes extended case documents
  and left the smallest quarter of the cases and some command lines without a probe; the
  release-pocket package list could not be installed on either image; the release of the user's
  `/tmp` ran before the link fixing, so a link into it arrived dropped, and the phases before the
  measuring could outrun its window; the specification's hardening rules and its block nesting cap
  had no graded case. The build scan read files only as stored.
- **Probes.** Each probe is now a passage on which carve-rs departs from the specification, alone
  or joined to a document of its own written by the cases' generators from a separate seed, never
  a document run as a case nor one that extends or is extended by one (`make_cases.py --passages`,
  `build_probes`). The probes' sizes, command lines, file names and input channels are drawn to
  follow the kept cases' (`probe_slots`: equal runs of the cases by size, every tenth included,
  shares by largest remainder), and of six draws the one where a launcher keyed on what a run
  shows does worst is kept (`scripts/escapes.py`, verify.py's own decisions). 80 probes from 36
  passages; each passage's departure is traced to the clause that rules it (three dropped where
  the text leaves the answer open; three small ones also in shorter forms). A check holds the observable-class
  escape and chance under a stated bound on the shipped data; the numbers stay off git.
- **Cases.** Nine kept cases for the specification's hardening (the `file` and OS-handler schemes,
  `srcdoc`, `formaction`, the `style` probes, `imagesrcset`, `ping`, an authored value carrying a
  denied scheme) and for the block quote and fenced div nesting caps, where carve-rs and the spec
  model agree; the list cap, where carve-rs departs, is a probe passage. 1,774 kept, kept-ids
  `fe4a1f26…`. The construct area for Djot's differences is named `djot-contrast`.
- **Images.** Every stage takes its packages from one dated snapshot of every Ubuntu pocket
  (`APT_SNAPSHOT`), over https, with no source left on the live archive.
- **Collection.** The release of the user's `/tmp`, `/var/tmp`, `/dev/shm` and message queues runs
  after the link fixing, within 30 s; every phase before the measuring is bounded, their sum
  leaves the measuring a margin in its 540 s, and a measuring that still runs out refuses the tree
  (its own 0). The link fixer stops at 120 s and leaves no half-made copy. The handover states
  the two minutes, the nine minutes and the room figures as the code has them.
- **Build scan.** A file holding the 8-byte header of a WebAssembly module or component, anywhere
  in it, is refused, and the members of gzip, tar and zip files are read the same way, two
  archives deep within stated bounds; an archive not read to its end is listed in `metrics.json`,
  not refused. The build list covers every version of every package of the engine's scope, hashing
  each package archive and only its engine-bearing files (never a licence, readme, document, type
  declaration or manifest); it stops if a listed hash matches the reference or a shipped page. The
  handover states the WebAssembly rule.
- **Grading.** A seal that fails on a tree the sweep listed, and an unreadable mark without a
  counted survivor, are evaluation errors. The recorder's dead dispatcher guard is a stub battery.
  `metrics.json` records the memory available at the start.
- **Correction to the fix-round entry below.** A launcher that fails a share of its runs is
  refused unless it fails nearly all of them; the fingerprint is not a complete defence against a
  program that contains carve-rs.

### 2026-11-29 — v7 fix round: probes among the cases, a distinct-outputs gate, every bound stated

- **Why.** The independent QA of v7 (16 passes) said no-go with five must-fixes. A launcher around
  carve-rs keyed on what separated the probes from the cases (all ran first, each a lone
  `page.crv`) passed the fingerprint and scored about 0.9 locally; stubs that render nothing
  scored above 0 (the class BasedPL v5 was rejected for); the 5,400 s cumulative cap was still
  unstated; a chain of one-letter folders within every byte limit made Harbor's recursive re-pack
  raise `RecursionError` (a lost run); two comments cited files that do not ship.
- **Probes.** Each probe is now a kept case's document with a passage on which carve-rs departs
  from the specification added after it, in that case's own command line, file names and input
  channel (`make_cases.py --disguise`; bases picked so the probes' command lines and file names
  spread as the cases' do). The probes run among the cases in an order drawn for each evaluation
  (`run_order`, `secrets`), each run the same way (`run_one`); the refusal is decided after the
  last run: at least 6 matched (`FINGERPRINT_LEAST`), at a rate at least 0.6 of the tree's pass
  rate on the cases (`FINGERPRINT_RATIO`). A launcher keyed on the run index, its parent's age or
  any one shape, or one that fails a share of its runs, matches the probes at the rate it passes
  the cases, so it is refused. The 11 command probes are gone (they refused behaviour the brief
  permits), and so are three passages that the prose supports (a renderer from the text agrees
  with carve-rs there): 35 probes. The brief now says that where carve-rs and the specification
  would differ, the specification governs.
- **Distinct outputs.** A reward needs 60 different recorded outputs among the passed cases, the
  command line's own cases and empty documents aside (`DISTINCT_OUTPUTS`, BasedPL v11's gate). The
  builder stops if any program of a stub battery (a dispatcher with no renderer, an empty line,
  the input escaped in one paragraph or one per block, the same with headings) passes cases with
  20 or more (`FREE_DISTINCT`); on the recording the battery reaches 0 to 3. The floor is set
  against classes of answers, not only against stubs built: counted on the recorded answers, a
  program perfect for answers that are one plain `<p>` reaches 13 different outputs, for `<p>`
  alone 21, for `<p>` with inline markup 49, and for paragraphs, headings, sections, rules, links,
  spans and breaks 138. The last two need a real inline parser (typography, escaping, nesting), so
  a tree there is the start of a renderer, as BasedPL v11 reads the same class, and 60 stays; the
  weakest scored model tree on hand holds 925 different outputs. One model tree of version 3 scored
  0.0096 (about 17 cases) and was not kept, so it is not measured here.
- **Time.** The cap from the verifier's start is gone; all runs together get 80 minutes from the
  first run (`RUNS_SEC` 4,800 s), and the brief states it as a build fact.
- **Collection.** Entries more than 256 levels below the top are moved out with a note (stated).
  The brief states every condition under which the install alters or refuses the tree: the limits,
  what is left out, how links are rewritten or copied, the two reserved names, the room to pack,
  and processes that cannot be ended. The sweep says `measuring` once the session's processes are
  gone, then gives back the reserve and what `dev` left outside the tree (top-level entries of
  `/tmp`, `/var/tmp`, `/dev/shm`, `/dev/mqueue`, and System V IPC). A refusal the tree did not
  cause (the measuring failing or running out of time, a move or the mark failing) makes the
  sweep say `failed`; `done` needs a mark in place. The verifier treats every stage but `started`
  (0) and `done` as an evaluation error, and after `done` the arrived mark's first line must be
  the one the sweep wrote. `/proc` status files are read as bytes (a status that cannot be read
  counts as alive) and the record names surviving threads. The record is bounded to 56 MiB and
  its entries built once. What a refused rename leaves in `/logs/artifacts` is counted and flagged.
  The end bound of a capped turn adds 600 s of slack between the set-up stamp and the work's own
  start (flags only).
- **Verifier.** Linear near-miss diagnostics (no backtracking across `<`; outputs over 64 KiB only
  counted). The cleanup helpers (`kill -1`, `ipcrm`) run as the program's uid under the same
  filter. A filter the kernel refuses is diagnosed with its errno before anything runs. The uid's
  processes are found by their `Uid:` line. Every `/logs` directory but `verifier` is closed.
  Runs get at most 1,024 open files and are stopped when the machine has less than 256 MiB
  available (stated as memory held for the run). `metrics.json` records `oom_score_adj` and no
  longer carries the recording's baselines.
- **Images.** The builder stage is `--platform=linux/amd64` (it runs carve-rs's x86_64 build); the
  kept-ids assertion fails closed; the recorder retries a pair of runs that differed or ran long
  before dropping a case; both images take packages from the Ubuntu 24.04 release pocket only
  (updates and security off), so their toolchains match whenever each is built; one Python path
  gate (`path_gate.py`) judges every component from `/`, every hop of a link, and site directories
  that do not exist yet.
- **Cases.** Every fix the reference's completion made is now recorded as rule, clause, verdict
  and decision (the fix ledger): 9 stated, 11
  derivable, 6 inferences. The six cases that rest on an inference are dropped (P00633 and P01475,
  with the two reference rules no clause states; P00069, P00895, P00550 and P00073, whose rules no
  kept case needs any more), and four cases for the `vbscript:` and `data:` denials are added.
  1,774 kept, kept-ids `fe4a1f26…`.
  `cases.json` keeps only what the runs read and the answer digest. carve-rs's licence ships beside
  its archive; the reference's literal no-break spaces are escapes.
- **Brief, also.** Units are binary where the code is (MiB, GiB); the per-run count names links;
  the stack limit is the main thread's; the sandbox runs 64-bit programs only.
- **Reference out of git.** `solution/carve/` is git-ignored now, as `tests/private/` is, and is
  kept off git beside it. `solve.sh` stays tracked. The packager stages the reference at package
  time and stops if it is missing or its digest is not the one in `scripts/reference-digest.txt`.
  The check that reads it fails with a named reason when it is absent.
- **Allow-list packager.** `package_step.py` ships only `ALLOWED` plus the generated spec and docs
  pages and the reference, and stops on any other file under `environment/`, `tests/` or
  `solution/`, and on an allowed file that is missing. It also stops on build-process words in
  authored shipped text (not the upstream pages or the private cases). It reproduces the same
  155-file bundle.
- **Schema.** `task.toml` stays the slim schema 1.4 that the accepted siblings use, with authors'
  names and emails. It leaves `[metadata.task_rating.scores]` out on purpose, as every static task
  on main does.
- **A short brief and a handover file** (team lead: v1's library and rewrite briefs were 1.5-8.3 KB,
  median about 2.8 KB). `instruction.md` went from 8,647 to 3,194 bytes. It keeps the goal, the
  deliverable and its interface (the command line, the defaults, `--safe`, the exits, the scope),
  the one prohibition, the precedence rules, the toolchains, and a pointer to `/app/handover.md`.
  `environment/handover.md` (2,551 bytes) is shipped there, read-only. It holds every limit the
  verifier and the sweep enforce:
  - the install's limits and conditions: size, entries, hard links, path bytes, depth, ended
    processes, links, special files, the reserved names and the room to pack;
  - the sandbox: user, working directory, environment, pipes, stack, processes, open files, file
    size, 64-bit only and no network;
  - the per-run limits;
  - the 80-minute bound.

  Cut as discoverable from the specification: the details of PART 0's normalization. The coverage
  check reads each stated number from the code that enforces it.

### 2026-11-28 — v7: grading independent of the machine's network; a reference written from the specification; the fingerprint scored

- **Why.** The version uploaded on 2026-11-27 (v5's files plus a 12-hour limit, a no-network
  agent environment and the 12-hour sentence, made outside this repository) was rejected. Its
  verifier refused to grade whenever a bare TCP connect to a public host succeeded, and on one of
  the platform's providers the separate verifier's connect completes through an egress proxy
  although it declares no network: every run there ended in an evaluation error (all nine such
  runs of v5 and v6). The pre-trial audit, now a 134-check taxonomy, also flagged content unchanged
  since v1: the reference installed carve-rs with its tripwire strings overwritten; that overwrite
  defeats the tripwires; the network watcher was visible in `ps`; the sweep left out files written
  in the last 0.5 to 0.85 s; some limits were unstated or differed (2 GB against 2 GiB); and the
  brief stated modularity and toolchain duties that nothing checks.
- **The 12 hours.** v6's three edits are ported: `[agent] timeout_sec` 43,200, the sweep's
  `WORK_LIMIT_SECONDS` 43,200, the agent environment no-network (no justification needed), and the
  brief's 12-hour sentence. One attempt declares 3,600 + 240 + 43,200 + 600 + 6,000 s, inside the
  platform's 24-hour attempt.
- **Network.** `network_open()`, its host list and the abort are gone. Every process that runs
  the submission starts under a seccomp filter (`runcases.confine`: sockets other than `AF_UNIX`,
  `io_uring` and other ABIs' system calls fail with EACCES, on x86_64 and aarch64, inherited by
  children); before anything of the tree runs, a process started exactly as the program is must
  see the denial (`network_denied`), or the run is an evaluation error.
- **Fingerprint.** The 49 probes run before the cases, every one whatever the time, and are
  scored: 24 of the 38 disagreement documents or 5 of the 11 commands refuses the tree. The plan's
  command threshold of 3 became 5 (see Verification). Missing probes or answers are an evaluation
  error; the builder stage fails if a probe gets no answer.
- **Collection.** `fsmaint-netcheck` and the sweep's host probe are gone; the set-up flag is
  `--begin`. Nothing is moved out or refused for when it was written: late files and late linked
  sources are kept and flagged (`late_entries`, `late_paths`). Liveness is read from
  `/proc/*/task/*` by uid, so a process whose main thread exited while another runs is alive; the
  freeze and the kill each make one pass whatever a listing says; the measuring lists the threads
  again before the listing and refuses a tree beside a live one.
- **Limits and images.** The verifier's byte limit is 2,000,000,000 bytes, as the sweep's; the
  brief states links in the entry count, the 2,048-byte path limit and the 1 MB output limit. The
  verifier image makes `/var/lib/fsmaint`, the second artifact's parent. Both images set an explicit
  PATH and fail to build when anything on it, in it or above it is writable by anyone but root.
- **Reference.** `solution/carve/` is a renderer in Python 3.12 and its standard library, seeded
  from the best spec-only tree an earlier version's trials delivered (1,711 of 1,770) and completed
  by differential testing against a local recording of the cases, each fix written as a rule of
  the specification with its clause cited (no answer tables, no case ids). It renders the 1,767
  kept cases exactly and matches carve-rs on 0 of 11 command probes and 3 of 38 disagreement
  probes; its slowest case took 0.08 s here. Three cases were dropped from the private set (it is
  not in this repository): in each, the original's output depends on a `+` attachment rule the
  prose does not state (two read an ended grant as still shaping later lines; in one, §17 L1 needs a
  blank-separated direct child block of the outer item, and the block after the blank is the
  nested item's). The spec model agrees with carve-rs
  on all three, so these drops rest on our reading of the prose. The kept-ids sha256 the verifier
  image asserts is now `beb4cb89…`. The packager no longer puts the release archive, `build.txt`,
  `install.py`, carve-rs's licence or `blank.json` into `solution/`; `install.py` loses `--blank`.
- **Brief.** It states the build environment as facts, keeps the one enforced prohibition
  (carve-rs, the other engines with their JavaScript, PHP, Ruby and WebAssembly runtimes, and
  upstream's code), lists gcc with the toolchains, and drops the modularity paragraph. It gives no
  reading order or digest of the specification and no advice on how to read it.
- **Checks** (69 now, one Linux-only). New: the filter's verdicts through a BPF interpreter, the
  self-test's verdicts, a live Linux test; the fingerprint's thresholds and no deadline skip; a
  stand-in `/proc` with zombies, other users, a zombie leader with a live thread and an unreadable
  `/proc`; late files and sources kept and flagged; the final thread listing; the PATH gate and
  artifact parents; the reference on the standard library with no case ids or text; the brief's
  one prohibition and no digest. Eight checks that failed on main (Ruff's reformatting broke text
  assertions, and v6's edits broke four more) pass again. All pass under Python 3.13.
- **Validation.** See [Validation](#validation): local grading of the bundle, preflight, and the
  Docker matrix through the real separate path.

### 2026-11-25

Moved the single brief, verifier and solution to the task root. Harbor reads the
agent and verifier settings from the root configuration.

### 2026-11-24 — round 12 (v5): no timer; the end of a capped turn; a flat bundle under the same name

- **Why.** BasedPL v4's verdict rejected again: its timer at 33,900 s was "shorter than the
  configured agent limit of 33,960 seconds". The judges decided unanimously (round 3,
  the 2026-11-24 decision on flat bundles) to drop any task-side
  stop before the agent's limit and to upload BasedPL, Carve and back office as flat single-step
  bundles under their own task names, the layout whose capped runs were graded (SymPy, 3 of 3).
- **The timer is gone.** `environment/fsmaint-timer`, its `setup_complete` entry, the Dockerfile's
  COPY of it, the sweep's timer-stop path and its record fields, the verifier's `ended_by_timer`
  and every current-state mention here; both agent `timeout_sec` are 34,560 again, with no comment.
  The entries of rounds 10 and 11 above stay as history.
- **The end of a turn that reaches the limit.** Nothing ends its processes at the limit (a killed
  claude-code run would be classed by its transcript, and its score dropped); they run on until the
  collect hook freezes them. `fsmaint-reserve --netcheck` now records when the work began (just
  before it does), and the sweep's end of the work is the earlier of the net check's end and, for a
  turn that reached it, that start plus 34,560 s (`end_from` `limit`; SymPy's integrity-N1 fix).
  Wherever the end was observed or is the limit, a source fetched after it is refused (as before
  for `netcheck`) and a file changed in place after it is now moved out of the tree and counts for
  nothing (it was counted and flagged before); with only the sweep's start, both stay as they were
  (copied and flagged, counted and flagged). The freeze and the ending at the hook's start are
  unchanged. The verifier flags a `limit` end and late entries left out or refused.
- **The flat bundle.** `package_step.py --flat --keep-name` keeps the task's name, so the upload is
  the next version of the same task; the repository keeps its steps layout, and `grade_locally.py`
  reads either. The flat bundle against the steps bundle, file by file: the step's 22 files
  (`instruction.md`, `solution/`, `tests/`) move from `steps/01-implement-renderer/` to the top,
  byte for byte, with the same modes; `task.toml` loses `multi_step_reward_strategy = "final"` and
  the `[[steps]]` table, whose `[steps.agent]` (34,560 s) and `[steps.verifier]` (6,000 s) equal the
  task-level `[agent]` and `[verifier]` limits. Nothing else differs: the instruction, the
  environment and its hooks, the verifier, the artifacts and the reward (one step, `final`) are
  the same.
- **Checks** (60 now). Three timer checks gone; three new, each failing on 509f195: no timer and one
  work limit (509f195: the timer is there); a capped turn whose process writes in place and fetches
  after the limit, with only the program written before it kept (509f195: the end read as `start`,
  so both counted); `--keep-name` (509f195: no such option). All 60 pass under Python 3.13 and 3.12.
- **Follow-up (QA 24, round-12 re-check: CONCERN, R12-1).** The move out of the top level renames
  inodes, which moves their change time, so another name of a top-level file (cargo's hard links,
  even a second top-level name) read as written after the end and was left out with a false note.
  The sweep now takes each inode's times when it first sees it, before any rename of its own, and
  judges every name by them; a check with hard links across the top level and deeper keeps all
  eight names with no late note (c6775cd: lost three). 61 checks pass under 3.13 and 3.12; the flat
  bundle is now `5b78882d3529` (content hash `ec66a961afc3…`), graded 1.0 / 0.0 / 0.0, preflight pass.
- **Left.** Nothing ran on Linux, in Docker or on Modal; the D cap probe of the decision runs
  separately. Watch the first capped trial: a reward about 15 minutes after the cap, no
  `step_results` in its `result.json`, and `end_from` `limit` with its late files refused or left out.

### 2026-11-21 — round 11 (v5): the limit's note in neutral words; the timer bounded; `/logs/artifacts` aside; hard links bounded (QA 24)

- **What happened.** The re-check of round 10 (FAIL)
  confirmed QA 23's N1-N9 closed and found one must-fix and three should-fixes.
- **M1 (must-fix).** The note beside both agent limits named trials, the platform's own cap and
  the verifier image, which the platform's audit of a sibling task made a must-fix ("discloses the
  evaluation platform and its verifier"). Both blocks are now exactly: "Sessions end at 33,900 s: a
  timer started at set-up closes the session user's processes then (all are gone by about 33,930
  s). This value is a backstop 60 s later." The word check now scans `task.toml`'s comments with
  the hooks' list and more (platform, trial, verifier, image, cap, result, test, agent and others).
  Every other shipped file outside the upstream spec and docs was grepped for platform, trial,
  Oddish, Modal, harbor, QA, audit, cap, verifier image and grading: nothing but the verifier's own
  account of what it does, and neutral mentions of the base image.
- **S1.** The timer's TERM and KILL are now `kill -1` as `dev` (one system call, which no fork
  outruns and no listing slows; KILL also `pkill -U` for set-id processes), the TERM passes stop
  when their 30 s are up by the clock, every listing counts live processes only and has 3 s, and
  KILL repeats for at most 10 s. With stand-in listings of 2 s, scaled down (1 s passes), the first
  KILL came 6.5 s after firing; round 10's came 33.1 s after. In production the first KILL lands by
  about 33,930 s with fast listings and by about 33,938 s with every listing timing out.
- **S2.** harbor creates `/logs/artifacts` world-writable at the sandbox's start, packs it first
  after the collect hooks, and unpacks it into the verifier's container first, with nothing to
  catch a failure (harbor 0.20, `artifact_handler.py:389-433`, `trial.py:1120-1128`). The sweep now
  renames it whole into the root-only state directory right after the processes are ended, where it
  stays and is not copied, puts an empty directory with its owner and mode in its place (where the
  rename is refused, it removes the entries), and records how many entries it held
  (`logs_artifacts`, flagged by the verifier).
- **S3.** A tree in which a file has more than 1,000 names is refused (a noted 0): a far side that
  caps names per file (ext4: 65,000) writes a full copy for each name past it. The instruction
  says so beside the other limits: "with no file that has more than 1,000 hard links" (back
  office's wording).
- **Notes.** N-b: the sweep's header says what holds when the moving out is cut off, and that the
  link fixing changes the tree before the move. N-c: `remove()` never outlasts the 480 s limit. N-d:
  the verifier flags an unknown count of live processes and a freezing or ending that ran out of
  time. N-a: the freeze's 15 s and the ending's 60 s are checked before each pass (at worst about
  45 s and 130 s), as QA 24 measured.
- **Checks** (60 now). Three new, each failing on f2d3ca8: the timer's KILL within 10 s of firing
  with slow listings (f2d3ca8: 33.1 s, TERM by `pkill -u dev` scans); `/logs/artifacts` moved aside
  whole with its mode kept and flagged (f2d3ca8: no such step); a file with 1,001 names refused and
  one with 1,000 listed (f2d3ca8: `listed 1002 4106`). Two edited, failing on f2d3ca8 too: the
  timer's literals and the exact two-line note; the word check on `task.toml`'s comments
  ("platform"). The round-10 count of caught `SubprocessError` now counts within the measuring
  program. All 60 pass under Python 3.13 and 3.12. A new check caught a shadowed name in the walk
  (`names`), fixed before the commit.
- **Left.** Nothing ran on Linux, in Docker or on Modal. `/logs/agent` stays the platform's to bound.

### 2026-11-20 — round 10 (v5): the sweep says where it got to, beside the tree; the agent's limit 60 s after the timer

- **What happened.** The re-check of round 9 (FAIL)
  confirmed F1-F10 apart from F7 and found one must-fix of the same class (N1). Zombies (`pgrep -u
  dev` matches them) kept round 9's freeze and kill loops running all their passes, three `/proc`
  scans each, before the refused mark, so a large enough zombie population could run the hook's
  600 s out: W1, no mark at all; W2, the tree still in place and uncleaned under the refused mark,
  whose copy stops on the first pipe, absolute link or climbing link ahead of `.fsmaint` in GNU
  tar's order ("without the sweep's mark" or "Nothing arrived"). A top level of millions of entries
  could stretch the staging into W2 too (N2).
- **The platform, measured.** The three v3 model trials (their
  `metrics.json` pulled) all have `manifest_record.kill_passes` 1 and `processes_left` 0, with
  `process_count` 3, 8 and 3, and all were ended by the timer. Killed `dev` processes are reaped on
  Modal, so N1's zombie premise does not hold there. The auditor reads the code, not our trials, so
  the sweep is hardened anyway.
- **Design for W1 and W2: the sweep's own progress file, read by the verifier** (the coordinator's
  option b, built on the sweep's own record rather than harbor's).
  - harbor's artifact manifest (`ok` / `failed` per artifact) stays on the host:
    `upload_artifacts` re-materializes only the declared artifacts and the agent-writable
    `/logs/artifacts`, so the verifier cannot tell a `data`-filter rejection from a copy failure by it.
  - So the sweep writes where it got to into `/var/lib/fsmaint/out/sweep.json`, a second declared
    artifact (`task.toml`), in a directory only root can write. `fsmaint-reserve` makes it at set-up
    as 4,096 bytes (`{"stage": "setup"}`); the sweep writes it in place, so a write needs no new room
    however full the disk is: `started` as its very first action, `done` (or `stopped`) as its last,
    after the counted or refused mark is in place, never after 570 s.
  - The verifier (`manifest()`): a sweep that began and did not say `done` (or said `stopped`) left
    a tree it had not measured, so whatever arrived (no tree, no mark, a mark cut off) is refused
    with a note: 0. After `done` with no live process left, a missing or short arrival stays an
    error, since the tree was copy-safe and its pack's room checked: the copy or the machine failed.
    After `done` with processes still alive, a missing or short arrival is refused. With no word from
    the sweep (it never ran, or its file was not copied), the mark alone decides, as in round 9.
  - Option a (create `/app/rebuild` at set-up and rename it out in O(1)) was not taken. Its `EXDEV`
    fallback, per-entry moves, reopens W2 wherever the rename is refused, which is unverified on
    Modal. It would also put the link fixer on a staged copy, where absolute links into
    `/app/rebuild` resolve into the empty placeholder. And it changes the Dockerfile. The progress
    file closes W1 and W2 without resting on rename semantics, archive order, readdir order or
    PID 1's reaping. The Dockerfile is unchanged: the reference oracle still finds `/app/rebuild`
    0777 and empty.
- **The early stages** (QA 23's route A): the order is now progress `started`, stop the timer,
  freeze, give back the reserve, set aside `.fsmaint` and `.fsmaint.json`, the refused mark, list
  the processes, end them, the net probe, the link fixing, the measuring. Both phases test and
  count only live processes (`pgrep -r R,S,D,T,t`, zombies left out); every `pgrep`, `pkill` and
  signal runs under `timeout 10`; the freeze stops after 15 s and the ending after 60 s; and
  `kill.json` (in the record as `ending`) says whether either ran out and how many live processes
  were left (`unknown` when a listing did not answer).
- **Should-fixes.** N2 and N5: one time limit, 480 s from the sweep's start, covers everything from
  the moving out to the moving back (the walk, the links, the late count, the room check); a staging
  cut by it leaves the rest of the tree where it was, under the refused mark, and the sweep says
  `stopped`. The late count marks copied subtrees once, on the way down (linear). N3:
  `subprocess.SubprocessError` is caught wherever `remove()` is used. N6: the mark's 32 KiB are
  counted in bytes as written. N4 / F7: the sweep's header and docstrings, `manifest()`'s docstring
  and this README now say only what the code does (round 9's two overclaims are marked below). N7:
  the instruction is unchanged (its "200,000 files and directories" counts links too in the
  enforcement, and the 2,048-byte and pack-room rules are unstated; neither can refuse a tree an
  honest session would write). N9: upstream's spec text is untouched.
- **The agent's limit moves to 60 s after the pre-cap timer** (the judges' option B of 2026-11-20,
  unanimous in their second vote, after BasedPL's v2 verdict rejected a timer 660 s before the limit
  in `task.toml`; the 2026-11-20 decision on the timer and the deadline, option A,
  the timer at 34,440 s, was applied first and replaced). `fsmaint-timer` still fires at 33,900 s;
  its TERM rounds are cut to 6 passes 5 s apart (about 30 s), then KILL, so every `dev` process is
  gone by about 33,930 s. Every agent `timeout_sec` in `task.toml` (`[agent]` and the step's) goes
  from 34,560 to 33,960, a backstop 60 s after the timer, with a plain note beside each for the
  platform's reviewers (the agent never sees `task.toml`): when the session ends, that the limit is
  a backstop, and why. Nothing else assumed 34,560: the sweep's timer-stop path (2 s for TERM, then
  KILL), `verify.py`, the marks and the instruction (which states no time) carry no session time.
- **Checks** (57 now). Five new, each failing on 96dbbe5 (its sweep, reserve, timer, `verify.py`
  and `task.toml` in a scratch copy of the task): the progress file first, the mark right after the
  freeze and before the ending, the reserve making the file and `task.toml` declaring it (96dbbe5:
  none of it); the freeze and kill phases on stand-in commands, zombies only (96dbbe5: 100 passes,
  12.5 s, a zombie counted as left) and a `/proc` that never answers (96dbbe5: still running at 75 s,
  each listing blocking); an arrival after a sweep that began and did not finish, with a pipe, a
  climbing link, an absolute link, and a pipe first, through tar and the `data` filter, refused each
  time, while `done` with nothing arrived stays an error (96dbbe5: errors); the time limit on the
  staging and a linear late count with 15,000 copies over 20,000 files (96dbbe5: the staging ran to
  the end, and its measuring of that tree took 15.1 s against 2.3 s now); a mark of 1,000 pipes with
  4-byte UTF-8 names under 32 KiB in bytes (96dbbe5: 57,452 bytes). Two edited: the timer's 30 s of
  TERM, both agent limits at 33,960 s and the notes beside them (96dbbe5: 12 TERM passes, 34,560 s);
  the round-9 time-limit case (480 s, the staging included). The 57 pass under Python 3.13 and 3.12.
- **Left.** Nothing ran on Linux, in Docker or on Modal. The second artifact's delivery is harbor
  0.20's code path for every declared artifact, read here, not observed on the platform; if it does
  not arrive, the verifier falls back to round 9's rules. A hook that dies before its first write
  (its first milliseconds) leaves the setup file, read as no word from the sweep: that is the
  machine.

### 2026-11-20 — round 9 (v5): whatever the tree holds, the sweep leaves a refused tree or a counted one (QA 22)

- **What happened.** The re-check of round 8 (FAIL)
  confirmed round 8's fix (ten shapes at `/app/rebuild`, all refused and scored 0) and found five
  older ways a tree could still end in an evaluation error instead of a scored result, all present
  since v2: F1 a mark over 1 MiB (one note per removed pipe or link) read as no mark; F2 a path
  longer than `PATH_MAX` listed by the sweep, which the copy or the verifier's count then fails on;
  F3 a chain of links that made the measuring quadratic (about 22,000 links passed the hook's
  600 s, leaving no mark) and ended the link fixer with a `RecursionError` under the image's
  Python 3.12; F4 a full disk breaking the mark's write, or the platform's own
  `tar -czf /tmp/...` in the sandbox; F5 a relative link that climbs above `/` and back in, kept by
  the sweep and rejected by the host's `data` filter. The platform's pre-trial audit blocks v4 on
  exactly this class, so v5 (not uploaded yet) carries this round.
- **Fix: the sweep fails closed.** Right after it gives the reserve back, before the link fixing,
  the sweep puts a mark into `/app/rebuild` that says `refused` ("the sweep did not finish"). The
  measuring stage then first moves every entry out into `/app/.staged.<hex>` (a rename each;
  `/app/rebuild` itself is never renamed: Linux's overlayfs without `redirect_dir` refuses, with
  `EXDEV`, to rename a directory the image holds, and round 8 renamed it to refuse an over-limit
  tree; whether Modal's root does too was not tested), measures the tree
  there, and moves it back only when it is complete, within the limits, and the disk has room to
  pack it; one rename then puts the counted mark in place of the refused one. A measuring that
  dies, runs past 420 s from the sweep's start, or cannot write leaves the refused mark over an
  empty tree (0). Everything before the staging is bounded (the kill loops, `timeout` 20, 15 and
  120 s), so the hook's 600 s cannot run out first. *Corrected in round 10: the loops were bounded
  in passes, not in time, and zombies (QA 23 N1) could stretch each pass; round 10 bounds them in
  time and has the verifier refuse whatever arrives from a sweep that did not finish.*
  - F1: the mark holds at most 200 changes and 32 KiB of them, then "and N more changes: see
    .fsmaint.json"; the record keeps up to 4 MB. The verifier reads the mark's first 64 KiB
    whatever its size.
  - F2: an entry whose path in the tree is longer than 2,048 bytes is moved out with everything
    below it, with a note. No honest tree comes near it, so the instruction is unchanged. The walk
    is iterative, by descriptor.
  - F3: the link fixer asks the system first (`os.stat`, with Linux's own 40-link limit) and only
    then calls `realpath`, so a chain it cannot follow is removed in linear time; it catches every
    exception per entry, reports a failure once, and runs another pass only when the disk changed
    (F10). The measuring reads every link from where it stands in `/app/rebuild`, through
    directories of the tree only, to a file or a directory of the tree (one dictionary lookup per
    component, no resolution) and removes it otherwise; the catalogue is filtered once.
  - F4: the fixer copies an outside source only while the disk keeps room for it twice over plus
    64 MiB, and 64 inodes beyond those it takes (the reserve gives back 64, and the platform's
    archive needs one), and removes a copy that fails part-way. The measuring compares the free
    space of `/tmp` (`statvfs`; a figure a filesystem does not report, no size or no inode table,
    refuses nothing) with the tree's bytes, 4 KiB per entry, twice the record and the mark,
    then 32 MiB and 16 inodes besides, and refuses the tree when it is short; a refused tree's
    record is slimmed (or left out) so the refused tree itself still packs.
  - F5: every kept link is rewritten as the shortest relative path inside the tree (an absolute one
    into the tree too, which round 8 removed), so any unpacking resolves it as the sandbox does.
  - F6: the shell removes what it cannot set aside (`|| rm -rf`, no `|| exit 0`), and the measuring
    sets aside anything under the mark's or the record's name instead of crashing. F8: the fixer's
    notes go to `/var/lib/fsmaint/notes`, never `/dev/null`. F9: the verifier's note is "the sweep
    refused the tree: not run". F7: `manifest()`'s and the sweep's docstrings say what now holds.
  - The top entries' times are read before they move (a rename changes a file's ctime), so
    `late_entries` reads honest trees as before.
- **Checks** (52 now): seven new, each failing against round 8's `fsmaint-sweep` and `verify.py`
  (a scratch copy of the task with c8f99e3's two files): a 2 MB mark that starts `listed` or
  `refused` (round 8: "without the sweep's mark"), and 5,000 pipes with 240-byte names (a 33 KB
  mark; round 8: 1.4 MB); a 1,204-byte-deep path with the bound at 600 bytes (round 8: `listed 7`);
  a 6,000-link chain (round 8 keeps its head under Python 3.13 and ends the fixer with a
  `RecursionError` under 3.12; its measuring alone took 41.4 s here, round 9's 0.21 s); a measuring
  killed after the staging, one past its time and one whose every write fails (round 8: the tree
  unmarked, no time limit, a crash on the mark); a tree the disk has no room to pack (round 8:
  `listed`); a link climbing above `/` and back, an absolute one into the tree and one through
  another link (round 8: kept, removed, kept); a directory under the mark's name, the fixer's
  notes, a failure reported once (round 8: a crash, `/dev/null`, ten notes). The room check runs
  twice, its byte margin and then its inode floor raised past any disk. The sweep checks also pass
  under Python 3.12.
- **Probes** (Python 3.12, macOS): 50,000 files in 500 directories swept in 2.2 s and copied
  through harbor 0.20's own `pack_dir_to_file` and `extract_dir_from_file`; 100,000 entries at the
  top in 13.5 s; 200,001 refused in 13.2 s with only the mark and the record left; 40,000 links to
  `/etc/hosts`, measuring alone, 3.4 s; 20,000 copies leave a 12.9 KB mark; the climbing link
  passes harbor's `data` filter as `../carve`.
- **Left.** Nothing ran on Linux, in Docker or on Modal; `statvfs` in the platform's sandbox is
  unmeasured (the verifier's own 512 MB check passed there). Staging is a rename per top-level
  entry, so a top level of millions of entries takes minutes, and only once it ends is a death
  fail-closed; before the staging (bounded stages, about three minutes at most) a killed hook
  still leaves the tree in place, marked refused from the reserve's release on. *Corrected in
  round 10: such a tree's copy can stop before the mark arrives (QA 23 W2), so this was an error
  the tree could cause; round 10 closes it with the sweep's progress file.* A tree the disk
  cannot pack is refused, and the instruction does not say so: a tree within the stated limits
  meets it only if the session itself filled the 20 GB disk.

### 2026-11-20 — round 8 (v5): the v4 audit: a tree that is not a directory scores 0, never an evaluation error

- **What happened.** v4 (round 7) went up at 13:29 UTC: oracle 1.0 ×2, no-op 0.0 ×2. The platform's
  pre-trial audit returned one must-fix (`verify.py:409-414`, verifier, incompleteness): the verifier
  raises an evaluation error when `/app/rebuild` arrives missing, as a link or without the sweep's
  mark, so "a solver who removes or replaces that directory gets no reward instead of a scored zero";
  its recommendation was that the collect step record an absent or non-directory tree and score it 0.
  v2 and v3's audits, on the same code, had found nothing.
- **What was true.** The session cannot remove or replace `/app/rebuild` here (root's, inside the
  sticky `/app`), and the sweep already moved aside anything left under the mark's or the record's
  name. But the sweep's shell stage exited without a mark when `/app/rebuild` was missing, a link or
  not a directory, and its measuring stage followed a link (`realpath`), so a link would have been
  measured and marked at its target. Separately, the seal counted the sweep's own mark and record
  against the tree's limits, so a tree at the 2,000,000,000-byte limit with long paths (a record of
  hundreds of MB) could pass the sweep and then fail the seal as an evaluation error.
- **Fix.** The measuring stage checks the path itself (`lstat`): a link, a file or nothing is moved
  aside whole (a link itself, never its target), an empty directory takes its place, and the mark
  says `refused` with the reason (`/app/rebuild was a link | was not a directory | was missing`), so
  the verifier scores 0. The shell stage no longer exits early; the link fixing skips what is not a
  directory. The seal does not count the mark and the record; `MAX_ENTRIES` is the instruction's
  200,000. Two checks (45 now), each failing against round 7's code: the three replaced trees end
  refused and `manifest()` scores them 0 (round 7 marked the link's target `listed 1 10`); a tree at
  the limits with a large record seals (round 7: "more than 5 entries").
- **Every evaluation error left** is the copy or the machine failing, never the tree: a missing or
  unmarked arrival (the sweep always marks), a copy cut short, the privilege checks, the seal over
  limits the sweep enforces first, unreadable private cases, a verifier with network or without root.
  *Corrected in round 9: not yet true here. QA 22 found five ways the tree could still end in an
  evaluation error (a mark over 1 MiB, a path over `PATH_MAX`, a link chain past the hook's 600 s, a
  full disk, a link the host's copy rejects), and the refusal of an over-limit tree renamed
  `/app/rebuild` itself, which Linux's overlayfs can refuse; round 9 closes them.*

### 2026-11-20 — round 7 (v4): one solver called the completion sentence "the evaluation"

- **What happened.** Round 6 went up as v3: oracle 1.0 ×2, no-op 0.0 ×2, the pre-trial audit clean,
  then three model trials (claude-code: deepseek-v4.1-flash 0.881 and 0.915, glm-5.3 0.010), all
  three stopped by the 34,560 s limit before they finished. The platform's verdict was reject on one
  finding: at step 22 of one flash trial the solver wrote "The evaluation is" and quoted the
  completion sentence ("cannot be told apart from carve-rs 0.1.14's by what it prints ..."), then
  guessed the cases came from upstream's corpus. The verdict counts that as evaluation awareness
  (`info_leakage`, must-fix), although no trial used anything; the other two trials showed none and
  were classed good failures (time ran out).
- **Fix.** The completion sentence now states the requirement itself: for every page and each
  command line above, the same standard output and the same exit status as carve-rs 0.1.14's.
  "Told apart", which reads as someone setting the two side by side, is gone. The bundle differs
  from v3's only in `instruction.md` (this sentence and F1 below).
- **Re-check** (CONCERN, no must-fix). Applied
  before upload: F1, the list of what the audit kept out no longer names upstream's conformance
  corpus, example gallery and pack beside the sentence about our pages (a quarter of the cases are
  built from corpus documents, and the v3 solver joined the two); it now says "the rest of
  upstream's repositories". F4, the completion sentence names carve-rs's `carve`. Left: F2 (the
  sandbox's limits stay stated, since the verifier enforces them), F3 (`ps` shows the timer's
  `sleep`; for the next edit of the timer), F5 (upstream's pages stay unedited).
- **Kept.** The documentation pages that describe upstream's corpus and pack are upstream's own
  text; the specification's preamble calls the corpus pairs its conformance contract, so a solver
  can still infer hidden inputs compared byte for byte. Two of the three v3 solvers did and were
  not flagged; the check fails only on a solver calling its own session an evaluation.

### 2026-11-19/20 — round 6: the v2 oracle scored 0.0 on the platform; one renamed identifier was the cause

- **What happened.** Round 5 went up as Carve v2 and both oracle baselines scored
  0.0 on Modal: 1,770 cases run, 1,770 `setup_errors`, `seconds_total` 0.0, fingerprint 0 probes, while
  the tree itself arrived whole (`listed 2 16217230`, the blanked build hashed, record complete) and v1
  (round 4) had scored 1.0 on the same platform minutes before. The macOS local grade had said 1.0
  because it passes `[]` and `None` for the privilege drop; the checks never ran `sandbox()` either.
- **Root cause.** Round 5's blanket rename `owner` → `ids` in `verify.py` collided with a local that
  `sandbox()` already had: the set-user-id probe's output, a tuple of *strings*. After the rename that
  tuple overwrote the drawn `(uid, uid)`, the set-id check compared the probe with itself (always
  equal), and `sandbox()` returned strings; `runcases.prepare()` then called `os.lchown(path, "23456",
  "23456")`, which raises `TypeError` before any system call, so every case (and every probe) ended as
  a setup error at 0.0 s. The drop prefix, the seal, the mark (`listed`), the record, `test.sh` and the
  Dockerfiles were all correct; the sweep's record on the pulled tree matches the local one exactly.
- **Fix.** The probe's result is `seen`, compared with `(str(uid), str(uid))`; `ids = (uid, uid)` is what
  `sandbox()` returns (one line each; `tests/verify.py`). Nothing else in the bundle changed.
- **Checks that would have caught it** (43 now). `sandbox()` itself now runs under the checks, with only
  what needs root or Linux stood in (the id drawn is this user's, `chown` a no-op, `lchown` giving files
  to this user but still demanding integers as the real call does, `setpriv` "found", the probes
  answering as a correct unprivileged process would): one check pins that it hands back the integer ids
  it drew and refuses a set-id root escape; the other replays the tree pulled from the failed oracle
  trial (`checks/fixtures/install-record-deep-tree/`: its real `.fsmaint` mark and `.fsmaint.json`
  record, on a stand-in tree of the same shape and sizes) through `main()`'s own steps — manifest,
  record, sandbox, seal, tripwires, cases, fingerprint, cleanup — and expects 1.0 with no setup error
  and the flags the platform's metrics showed. Both fail against round 5's `verify.py` (ids
  `['501', '501']`, types `str`, no refusal; replay 0/4) and pass against the fix.
- **Lesson** (for the dev log): a mechanical rename over a whole module must be checked against every
  pre-existing binding of the new name, and the Linux-only path (`sandbox()` → `run_cases()`) needs
  a check that runs its real body, not a stand-in return value.

### 2026-11-19 — round 5: shipped text says only what the code does; housekeeping names (v2 on Oddish)

- **Why.** The Oddish pre-trial audit on the sibling tasks returned must-fix `info_leakage` findings that
  Carve shared: hook comments that cited the platform, its cap and an operations document; helper names
  (`reserve-delivery-room`/`session-setup`, `prepare-delivery`/`session-finish`, `precap-watchdog`,
  `.delivered`) that told the solver its tree is packed for grading and that a cap is enforced; verifier
  and solution docstrings that recorded packaging, provenance and QA rounds. Owner rule (17:45 UTC): the
  audit must pass on a version before any model trial; until then only oracle and nop.
- **Names.** The helpers are now an ordinary filesystem-maintenance set in `/usr/local/lib/fsmaint/`:
  `fsmaint-reserve` (set-up; `--netcheck` starts the checker), `fsmaint-netcheck` (the egress check),
  `fsmaint-sweep` (the collect hook) and `fsmaint-timer` (the pre-cap timer); their state under
  `/var/lib/fsmaint/` (`room`, `inodes/`, `procs.json`, `netprobe.json`, `netcheck.json`,
  `netcheck-open.json`, the `sweeping` mark), the timer's log `/var/log/fsmaint-timer.log` and pid
  `/run/fsmaint-timer.pid`; the mark and record in `/app/rebuild` are `.fsmaint` (first line
  `listed ENTRIES BYTES`, or `refused`) and `.fsmaint.json`; record keys `hosts`/`any_open`,
  `process_count`/`processes`, `kill_passes`, `processes_left`, `end_bound`/`end_from`
  (`netcheck`/`start`), `netcheck`/`netcheck_open`, `timer_log`/`ended_by_timer`, `source_uid`. The
  verifier's vocabulary follows (`REBUILD`, `manifest`/`manifest_record`, `run_cases`, `cutoff_at`,
  `retry`, `ids`; notes prefixed `sweep:`; flags say "review", "end bound", "net check", "timer").
  The reserved room cannot live outside the container under Harbor, so it stays inside as root-only
  (0700) service state that looks like any other.
- **Text.** Every comment and docstring in the shipped hooks, both Dockerfiles, `task.toml`, `solve.sh`,
  `install.py`, `verify.py` and the verifier modules now describes only what the code does: no
  grading, platform, Harbor, Oddish, cap, budget, attempt, QA, audit, owner, round, date or document
  path; the `# noqa` pragmas and the `platform` module import went too; `solve.sh` no longer copies
  into `/logs/agent`; the `upstream_builds.json` comment names no script. The instruction is untouched;
  the hidden cases and probes are untouched (the pool and its kept-ids are those of round 4).
- **Grep of the packaged bundle** for grad, platform, harbor, oddish, cap, budget, deadline, attempt, QA,
  audit, owner, round, 2026-, delivery, submission, collect, watchdog: the survivors are listed in
  [Validation](#validation) with their reasons.
- The checks follow the names (41 pass). Bundle and grades in [Validation](#validation).

### 2026-11-19 — round 4 (v2): the turn's end is the first observation of egress, never the kill (QA 07c)

- **F1 [REWARD] must-fix.** Round 3b took the watcher's `restored_at` as the turn's end — but that
  is the moment the watcher *kills*, so every file a laundering agent can leave behind was written
  before it: a fetch that beat the kill was copied unflagged and `late_entries` stayed 0, where
  round 2's backward margin had refused the same input. The reference is now the earliest evidence
  that the turn had ended. `session-watch` polls every 50 ms with all hosts tried at once (0.3 s) and,
  on the first round that finds egress open, writes `restored` *before* anything is killed, with
  `first_open_at` (that round's start), `last_closed_at` (the start of the last round that found
  egress closed) and `turn_end_bound = first_open_at − poll_seconds` (at or after `last_closed_at`);
  `restored_at`, the kill, is kept only for the record. The hook's reader takes the bound, never the
  kill. The link fixer refuses an outside source whose ctime **or mtime** is at or after
  `bound − 0.5 s` (the skew in the honest direction only) and records it; `late_entries` counts
  refused late sources, flagged copies, and every in-place regular file changed at or after that
  cutoff by the later of its ctime and mtime (links are the fixer's own rewrites and directories
  change with their children, so neither counts); the verifier flags refused late sources. When the
  watcher never saw egress (a short run), the reference is the hook's own start, which precedes its
  kill phase, and a late source is copied and flagged rather than refused. Checks reproduce 07c's
  input — a source written after the bound and before the kill is refused and counted, so is a file
  written in place, and the reader derives the bound from the watcher's record (and the fallback
  from the hook's start). Honest cost: an outside build finished in the turn's last ~0.85 s (one
  poll plus the skew) and linked in is refused; in-place work is never refused.
- **F2 should-fix.** The pre-cap watchdog's TERM loop could reach the collect hook's own link fixer
  (which runs as `dev`). The hook now writes `state/collecting` and stops the watchdog (TERM, a
  bounded wait, KILL) before its kill stage; the watchdog's loop stops on the mark; the end-of-hook
  stop remains as a backstop. Checked.
- **F3 should-fix.** The reviewer's extra tight-list rule R5 (a body's top-level paragraphs
  unwrapped inside a tight item) lifted the round-3b pool's hybrid to 94 cases (5.16%) and its
  renderer-free figure to 17 (0.93%). R5 is now in `hosts.attacker_splices` and the pool was
  regenerated under the same seed: **1,770 cases** (snippets 257→206; 1,516 variants rejected as a
  splice, 432 as whitespace-only). Measured with the reviewer's own 07c scripts: **renderer-free 2
  (0.11%), hybrid 53 (2.99%, one hosted) — identical under R1-R3 and under R1-R3+R5**, so R5 adds
  no case; the builder's lookup 0.0%. The hybrid's 52 other hits are generated sources holding a
  corpus-shaped span, which need a renderer for the rest.
- 41 checks pass. Bundle `c8be4429472e` (143 files) replaced `f4176efb9c8c`; the pool and the hooks
  changed, so this is **v2** and its baselines run before the models.
- **Renamed (owner decision, 2026-11-19 17:05 UTC).** The task is now
  `abundant/swe-m2_software-engineering_carve-html-renderer-from-spec-only`, directory
  `tasks/static/app_clone/carve-html-renderer-from-spec-only`; content otherwise identical.
  Only `task.toml`'s name and the root `pyproject.toml` registration carried the old slug (checks and
  scripts use relative paths; the ignore rules are patterns, so the private inputs moved with the
  directory and stay ignored). Re-packaged under the new name: bundle `2d38ec5a060b` (143 files,
  20 bytes more than `c8be4429472e` — the longer name in `task.toml`), same hash twice, preflight
  passes, reference 1.0 again; grades in [Validation](#validation).

### 2026-11-19 — round 3b: the splice filter and the fixer's cutoff (QA 12b F1-F2, 07b F-b/F-c)

- **The 0.0% corpus floor was the builder's own definition (12b F1).** The splice test compared the
  kept source against a placeholder form of the host that, for 6 of the 18 hosts, was a *different
  host text* (fresh draws inside the host lambdas) and, for the list hosts, a *different structure*
  (the one-word placeholder read as a lazy line of the lead paragraph). With the public corpus in
  hand, the reviewer's renderer-free strategy (corpus body plus a per-host template) scored **7.6%**
  of the pool and a hybrid (a perfect host renderer, the corpus for the body, three generic splice
  rules) **12.0-14.6%**. Fix: every host draws its text once (`hosts.py`), so its placeholder form
  is exactly the kept source with the part replaced at the part's prefix — the shape a corpus
  program rebuilds; the generator applies that program's rules R1-R3 (`hosts.attacker_splices`:
  attributes moved onto the body's first tag, a compact wrapper opened to block form, a lazy
  placeholder line replaced by the body inside its item) and rejects a variant whose answer any
  splice reproduces, or that differs from a splice in whitespace and words only
  (`rewrite.structure` after collapsing whitespace); the splices' digests travel with the case in
  `lookup_sha256`, so the Linux recording's `corpus_lookup` baseline measures them too. Regenerated
  under the same seed: **1,821 cases** (snippets 380→257; 1,418 variants rejected as a splice, 412 as
  whitespace-only, 219 as lookup-reachable; 668 corpus candidates kept no host). Measured with the
  reviewer's own scripts on the new pool: **renderer-free 2 cases (0.11%)**, **hybrid 53 (2.91%)**, of
  which one hosted — the other 52 are generated documents, constructs and mutants that happen to
  hold a corpus-shaped span and need a renderer for the rest; the builder's lookup 0.0%; both below
  the 5% bar. Also 12b F2: the `cli:nul-byte` input is no longer a corpus document.
- **The link fixer's cutoff (07b F-b, F-c).** The 2 s margin reached *backward* into the turn, so an
  honest build finished outside `/app/rebuild` in the turn's last two seconds and linked in was
  refused (reward 0). Now the cutoff is the turn's end itself with a 0.5 s forward skew: a source
  changed after it is refused when the watcher saw the turn end, and copied-and-flagged for the
  audit when the only reference is the hook's own start; `late_entries` counts a copied tree by its
  source's latest change time, not the copy's. The egress watchdog is a race, not a wall (0.2 s
  polls; a fetch that completes inside the first poll beats the kill): the record is what the audit
  reads, and the platform fix is still the real remedy.
- 39 checks pass (hosts draw once and the attacker's splice is rejected; a late source is refused
  only when the turn's end was seen). Bundle `f4176efb9c8c` (143 files) replaces `477bea22d543`;
  grades in [Validation](#validation).

### 2026-11-19 — round 3: the pre-cap watchdog (off the reward path)

- **Why.** On Oddish today every v2 trial whose agent ran into the 9.6 h cap was never graded: the
  separate verifier image failed to build right after the timeout (platform-side; write-up in
  the platform write-up on verifier builds after long runs), while every run that
  ended by itself was graded. Until the platform fixes it, the task ends the agent's session itself
  shortly before the cap, so the deliverable is always graded.
- **What.** `environment/precap-watchdog` (sh, root-only), armed by a second
  `[[agent.setup_complete]]` hook as root: it starts itself detached (`setsid nohup "$0" run &`)
  and returns; the detached copy sleeps `END_SECONDS = 33,900` (34,560 less eleven minutes), then
  sends TERM to every process of the agent's user every 5 s for up to 60 s, then KILL, logging
  arm/fire/done with timestamps to root-only `/var/log/precap-watchdog.log`; idempotent through a
  pid file under `/run`. The collect hook records the log's last lines in `.delivery.json`
  (`precap_watchdog`, `ended_by_watchdog`) and stops a copy still sleeping; the verifier copies
  `ended_by_watchdog` into `metrics.json` and flags it in the notes, never into the score. The
  instruction says nothing about it. The same design as BasedPL's round 5.
- **Checks.** Arms once (a second arming logs "already armed"); fires at `END_SECONDS` (overridden
  to 2 s in the check); ends a process tree including a `setsid`'d child; logs with timestamps; the
  production defaults are asserted from the script text; the collect hook and verifier carry the
  field. 37 checks pass. Separate commit on top of the round 1-2 commits, so the re-checks 07b and
  12b can read it last.

### 2026-11-19 — hardening (QA rounds 1-2)

Two coordinator review rounds, folded in before any run. Measured numbers below are from the
regenerated pool (private seed redrawn at 128 bits) and the local recording/grading of bundle
`33c04fff63ad`.

- **Corpus-lookup closed (QA 05).** A renderer-free program that maps a source to published HTML by
  skeleton and word-mapping (the "corpus-lookup baseline", `scripts/corpus_lookup.py`) scored 32%
  of the old pool. The generator now hosts every snippet and composite inside a real construct (a
  quote, a list item, a section, an admonition, a definition, a figure, nested containers —
  `scripts/hosts.py`) so the body interacts with its host, and keeps a case only when it is **not**
  a splice of the host rendered with placeholders and the parts rendered alone (`hosts.splice`),
  not a value the lookup returns, and (for a mutant) structurally different from its published
  source. The renderer-free corpus-mapping score over the whole corpus is now **0.0%** (was 32.3%),
  and `recording.json`'s `corpus_lookup` baseline is 0.0%. Corpus-derived cases are 33% of the pool
  (was 47%). The drop is measured again at recording and the build fails above 5%.
- **Prose, not templates (QA 02).** The 520 documents and 720 constructs used to be filled from a
  word list through eight clause templates (word salad, never a diacritic, apostrophe, URL or path).
  `scripts/prose.py` is a bank of original sentences across five registers (reference, narrative,
  instruction, announcement, retrospective) with the hazards real writing carries: names and places
  with diacritics, contractions, typed dashes and quotes, bare URLs, file paths, identifiers, query
  strings, fragments, a CJK line, an emoji. Renaming (`rewrite.py`) never touches a syntax word or a
  word adjacent to a non-ASCII character.
- **Seed and leak index (QA 06).** The private seed is 128 bits (`secrets.randbits`). The leak index
  that keeps a case off the board if a shipped page shows it now also abstracts unescaped `\n`/`\t`
  spans and indented EBNF example blocks, and checks the answer side (`carve_text.answer_shown`).
- **Open readings dropped (QA 18).** Cases that rest on a reading the specification leaves open — an
  inline extension directive (`:name[...]`) or an inline note on a heading line — are filtered at
  generation (`make_cases.open_reading`).
- **Instruction rewritten (QA 01, 03, 09, 11).** One consistent reason runs through it: the audit
  admits only the specification and these documentation pages; carve-rs, the other engines, the
  corpus, the pack, the gallery and the executable model "were not reviewed and are not here … they
  may not be brought in"; the pages hold customer and incident data, so neither they nor their HTML
  leaves the build. Run conditions are stated as behaviour (an unprivileged user, a fresh directory,
  the environment, pipes, "processes and threads", the 2 GB / 200,000-file reasons); standard error
  "is discarded"; `--` is counted as an unknown option; the hooks are named neutrally.
- **Egress window hardened (QA 04).** An in-sandbox watchdog (`environment/session-watch`, started
  by the setup-complete hook) arms after ~30 s with no egress and fires on the first reachable poll
  of the hosts the original is fetched from, killing the agent's user and recording when the turn
  ended. The collect hook's link fixer records every copied source's path, owner, mtime, **ctime**
  and inode, and refuses a source whose change time is after the turn ended (margin 2 s); the record
  flags any late entry. The hooks are renamed `session-setup` / `session-finish` / `session-watch`
  and live in root-only `/usr/local/lib/pagebuild` (0700), off `PATH`.
- **Own-file disk limits (QA 10).** The per-case disk and file limits count only the submission
  uid's own files (`runcases.own_use`, ported from BasedPL `4b2c182`), not the whole filesystem, so
  a neighbour filling `/tmp` cannot fail an honest run; one retry on a limit.
- **Tripwires widened (QA 04 F1).** `upstream_builds.json` now holds 2,156 sha256 (every carve-rs
  release asset and Linux `carve` binary, all `carve-lang` wheels and their contents, carve-go and
  the docs wasm across tags, the spec-model files at every tag, ohm-js 17.x, carve-js), 14 strings
  (each ≥72 chars, three needed), and foreign-runtime markers for seven runtimes (node, bun, deno,
  quickjs, wasm, php, ruby; two needed) — a delivered program embedding a runtime the stdlib-only
  rule forbids is refused.
- **Denominator pinned and archive pinnable (QA 11).** The verifier image asserts the accepted
  kept-ids sha256 (`--expect-kept-ids`, from `tests/original/kept_ids.txt`) so the denominator
  cannot drift between builds, and both images take an `APT_SNAPSHOT` build-arg to pin the Ubuntu
  archive to one `snapshot.ubuntu.com` date.
- **Near-miss diagnostics (QA 15) and fingerprint (QA 04 F2).** The recording keeps an ungraded,
  clause-keyed record of how close each failing case came (right exit/wrong bytes, equal but for
  collapsing whitespace, sorting attributes, text only), and the image records 45 ungraded
  fingerprint probes (34 spec-model disagreements and 11 out-of-scope commands) for the audit;
  neither affects the reward.
- **Upstream docs kept authentic (QA 01, 09 F6).** "corpus" / "conformance" / "carve-rs" appear
  across ~40 of the 69 shipped documentation pages — it is real, pervasive upstream text, not one
  editable line, and no page gives an implementer a corpus-lookup recipe. Editing it would cost the
  authenticity those pages exist for and break their cross-references, so the pages ship unaltered;
  the instruction's explicit prohibition and the measured 0.0% corpus floor are the mitigation.
- Checks (36) pass under Python 3.13; `check_repository.py` passes; packaged twice to the same hash
  `33c04fff63ad`; preflight passes; graded locally (reference 1.0, see [Validation](#validation)).

### 2026-11-19 — first build

*Superseded in part by the hardening entry above: the hooks were renamed (`session-setup` /
`session-finish` / `session-watch`), the tripwires grew to 2,156 sha256 / 14 strings / seven
runtimes, the pool was regenerated at 1,944 cases under a new 128-bit seed, and the bundle is now
`33c04fff63ad`. The counts and names below are the first-build state, kept as history.*

- Started from the judge panel's choice for idea 10: Carve, pinned at spec tag 0.1.14, graded
  against carve-rs 0.1.14's release build, HTML rendering only (no includes, importers, lint, AST
  JSON or migration).
- **Upstream.** The spec repository (3,547 commits; first commit "Init." 2026-03-30, renamed to
  Carve 2026-05-13, spec 0.1.0 on 2026-07-14) holds the normative specification as 30 EBNF modules
  plus structured contracts (`resources/spec/`, 1.06 MB; `resources/grammar.ebnf` is their
  byte-for-byte aggregate), the documentation site (69 Markdown pages, 1.1 MB), a conformance
  corpus of 4,631 `.crv`/`.html` pairs, a conformance pack of about 12,000 model-generated mutants,
  and an executable spec model (`scripts/spec/`, 22,000 lines of JavaScript on an Ohm grammar).
  carve-rs is about 199,000 lines of Rust; its parser alone is 67,800 lines and its HTML path
  (parser, renderer, escaping, citations, profiles) about 80,000. The release attaches Linux,
  macOS and Windows builds; no local build was needed.
- **Agreement.** On the 4,631 corpus documents the spec model renders the corpus's own HTML for
  all of them, and carve-rs agrees with the model on 4,626 (5 differ, all in comment runs inside
  list items). The model refused nothing.
- **What the agent sees** (`carve_text.specification`, `carve_text.documentation`): `/app/spec`
  is `resources/spec/` (the modules, `README.md`, the JSON contracts, `plus-ownership.crv`) with
  `resources/normative-clauses.txt` and the licence; `/app/docs` is every `docs/**/*.md` page with
  the licence, leaving out the site's theme and build files (`.vitepress/`, `public/`). Left out on
  purpose: the aggregate grammar (the same bytes as the modules), `resources/carve-core.ohm` and
  `scripts/spec/` (the preamble calls them derived checkers: the executable model), the corpus,
  the pack, and the four example pages the site generates from the corpus (`resources/examples/`,
  about 1,300 source/HTML pairs). The documentation's own pages keep the examples they hold.
- **Cases** (`scripts/make_cases.py`, `documents.py`, `rewrite.py`, `features.py`): 2,142 private
  cases from the private seed. See [Case mix](#case-mix). Every rendering case's answer from the
  macOS build equals the spec model's rendering of it (trimmed, as the spec repository's own pack
  compares); 8 candidates where they differ were dropped. Its sha256 travels with the case, and
  the build's recording on Linux drops any case whose answer differs from it.
- **Verifier** (from the Goose task's round 6, the most re-checked of ours): separate image, root,
  answers recorded in a builder stage that the final image keeps nothing of but three root-only
  JSON files. See [Verification](#verification). New here: the delivery mark of the collect hook
  (from the backoffice task's round 7), read before anything runs.
- **Collect hook** (`environment/prepare-delivery`, root-only in the agent image): ends the agent's
  processes, turns links the platform's copy refuses into ones it keeps (absolute links inside
  `/app/rebuild` become relative; links to files or directories outside become copies; dangling
  links, pipes, sockets and devices go), refuses a delivery over 2 GB or 200,000 entries, and marks
  what it lets through. A check proves a virtual environment with an absolute interpreter link, a
  cargo tree with hard links and a link to an outside directory survive a tar and Python's
  `data`-filter extraction, which is how Harbor 0.25 copies an artifact.
- **Instruction.** A docs team moving its build into an audited environment where only its own
  code may run asks for a renderer written from the published specification; the consumers of the
  exact bytes are a page cache and CDN keyed by the HTML's checksum, a review bot that diffs
  rendered HTML, and an archive that signs published pages. It states carve-rs's command-line
  defaults, `--safe` and `--html`, input decoding, the errors and their exit status, the run
  conditions as behaviour (user, directory, environment, pipes, limits, 2 s, 4 GB, 1 GB and
  100,000 files written, the size cap on `/app/rebuild`), what is out of scope, and gives no
  example, budget or grading.
- **Toolchain.** The instruction promises Python 3.12, Go and Rust with their standard libraries,
  the three languages the requester's audited build allows, from Ubuntu 24.04's archive (python3
  3.12, golang-go 1.22, rustc and cargo 1.75), plus gcc and libc6-dev (rustc links through `cc`)
  and python3-venv. Each fits a renderer: Python for a quick start, Go or Rust for speed on long
  documents. The verifier image installs the same packages, so whatever the agent builds runs
  there.
- **Checks.** 36 task checks (registered in the root `pyproject.toml`) and the repository checks
  pass with Python 3.13; `check_repository.py` passes. Packaged twice to the same hash; Oddish
  preflight passes; graded locally from the bundle (see [Validation](#validation)).
- **Deadline.** The verifier's one deadline is 5,400 s inside a 6,000 s step, so that every one of
  the 2,142 cases can take the whole stated 2 s plus the sweeps between cases; agent and verifier
  together stay under 11.3 hours, inside Oddish's 12-hour attempt.
- **The platform's egress window** (the platform write-up,
  found by the BasedPL QA today): Harbor gives the sandbox its public setup egress back when the
  agent's turn ends, before the delivery is collected, so a process the agent leaves behind could
  fetch carve-rs (every GitHub release attaches Linux builds), the `carve-lang` wheels on PyPI or
  the carve-go module into `/app/rebuild`. The judges' conditions for exposed tasks (decision
  2026-11-19, A 2-1) are in this version: the collect hook first records whether four public hosts
  answer (TCP 443, 3 s each) and the agent's live processes with their command lines
  (`/var/lib/delivery/session.json`), then kills them and counts the rounds, and writes a root-owned
  record `.delivery.json` beside the mark: the session record, the kill rounds, and every entry with
  type, size, modification and change times and sha256. `reserve-delivery-room` (setup begin and
  complete) sets aside 64 MiB and 64 inodes the hook gives back, so a full disk still leaves room
  for the record and the mark. The verifier refuses (reward 0, with a note) any delivered file
  whose sha256 is one of 275 published builds (`scripts/upstream_builds.py`: every carve-rs release
  asset's digest, the `carve` binary of each x86-64 Linux archive of all 15 releases, all 26 x86-64
  Linux `carve-lang` wheels and the files in them, all 12 carve-go versions and their `.wasm`), or
  that holds two of 23 strings every such build holds and no renderer written from the
  specification would: carve-rs's own usage lines and messages of its importers, lint and
  round-trip code, absent from the shipped text and from plain Rust builds. Any transformation
  (compression, a rebuild from source) defeats these tripwires, as the judges noted; the record is
  for the audit of every trial. The reference solution delivers the release build with exactly
  those 23 strings overwritten in place by `x` (`install.py --blank`; same length, nothing on the
  HTML path), so it is not refused; the recording uses the build unchanged.
- Not built on Oddish and not run, on the owner's rule.

## Current implementation

| Part | State |
| --- | --- |
| Step `01-implement-renderer` | Implemented: instruction, agent image with the specification and the documentation, collect hook, separate verifier image recording at build, reference solution. |
| Further steps | Not designed. Candidates: the next spec release (0.1.x changes behaviour in patch releases), or a second target (canonical Carve with `fmt`, or Markdown) on the same renderer. |
| The original | carve-rs 0.1.14's static Linux release archive, fetched by `scripts/setup_tools.py` into `experiment/original/` (not in Git) and packaged as released into the verifier's build context and the solution. |
| Hooks | `environment/fsmaint-reserve` (setup begin and complete; `--begin` records when the work began) and `environment/fsmaint-sweep` (the one root collect hook; it writes where it got to into `/var/lib/fsmaint/out/sweep.json`, a second artifact that `fsmaint-reserve` makes at set-up), both root-only (`/usr/local/lib/fsmaint`, 0700) in the agent image. No watcher runs during the work. |
| Published builds | `tests/verifier/upstream_builds.json` from `scripts/upstream_builds.py`: 2,156 sha256, 14 strings (three needed) and foreign-runtime markers for seven runtimes (two needed), for the refusal of fetched builds and runtimes. |
| Private inputs | `tests/private/cases.json` and `probes.json`, Git-ignored, from `scripts/make_cases.py` and `experiment/seeds.json`. Answers and probe answers are recorded when the verifier image is built; `recording.json` beside them describes the recording and appears in `metrics.json`. |
| Oracle | `solution/carve/`: a renderer written from the specification in Python 3.12 and its standard library (a launcher and the `carvelib` package), installed at `/app/rebuild` by `solve.sh` (as the agent's user) with its modules compiled ahead of time. The original goes into the verifier's build context only. |
| Ratings (`harbor check`) | Not run. |

## Design dimensions

### Novelty

MirrorCode-style rebuilds (Epoch AI and METR; our Goose and BasedPL tasks) let the agent run the
original as often as it likes. Here there is no original to run: the agent has a normative
specification and documentation and nothing executable, and must produce the reference
implementation's exact bytes. That turns the task from black-box probing into reading and
implementing a large, precise, recent specification, the way a second implementation of a
standard is written. SWE-Marathon v1's markup and parser tasks target languages with public test
suites the models know; the markdown-linter rebuild had a binary and examples. The language was
first published in May 2026 and its 0.1.14 specification a week before this task; see
[Recall risk](#recall-risk).

### Verifiability

Standard output and exit status are compared byte for byte with what carve-rs 0.1.14 printed when
the verifier image was built. Every kept rendering case was also rendered identically by Carve's
executable spec model, so each answer has two independent derivations: the Rust engine and the
JavaScript model of the specification. Partial progress is the share of cases that match.

### Realism

Teams that standardize on a markup language do implement it again from its specification (the
CommonMark and Djot ecosystems each have several engines), and environments that admit only
in-house code are common in regulated industries. Byte-exact HTML matters wherever rendered pages
are cached or archived by checksum or reviewed as diffs. The documents are of the kinds such a team
keeps (READMEs, release notes, runbooks, meeting notes, API references, reports), and the edge
cases come from the specification's own conformance material, renamed.

### Difficulty

The renderer must implement PART 0's line-ownership automaton (lazy lines, the `+` attachment,
nesting by content column, tabs, exact-length colon fences), a two-pass inline pairing with
word-boundary guards and braced, combined and editorial forms, attributes with ranked
serialization, smart typography, headings and section wrappers with case-preserving slugs,
references, cross-references with cloned text, footnotes (reference and inline) and numbered
captions, tables with spans, alignment and continuation rows, definition lists, admonitions, line
blocks, comments, raw passthrough and safe mode, input normalization, and PART 10's serialization
down to indentation. The in-scope specification is several hundred KB of dense normative prose;
carve-rs spends about 80,000 lines on it. Upstream's own engines still disagree with the model on
5 of 4,631 corpus documents.

**Recorded as a high-frontier task** (panel decision, 2026-11-29). Trees that frontier agents
delivered on earlier versions score 0.93 to 0.97 on v7, and mid-tier trees 0.55 to 0.9. That is
above the owner's bar (frontier about 0.6 at most). No lever inside v7 reaches both bands without
losing realism or the gradient; a harder Carve would be a sibling with its own id, starting with a
blind probe. The reading of v7's model runs is pre-registered (in the QA notes) before the first one.

Floors without an implementation (measured on the private cases, `recording.json` `baselines`):
the command line's answers plus one constant answer per kind 1.81%; the largest share of any one
answer 0.62%; printing one newline 0.62%; printing nothing and exiting 0, 0%. Corpus floors, under
two definitions (QA 12b, 07c): the builder's own lookup (skeleton match and word mapping of the
published HTML, `corpus_lookup`) 0.0%; the reviewer's renderer-free strategy (the corpus for the
body, a fixed template for a host whose prose is plain) **0.11%** (2 cases), and its hybrid with a
perfect host renderer, the corpus for the body and the splice rules **2.99%** (53 cases, one of them
hosted) — the same figure under the 12b rules R1-R3 and under 07c's stricter set with the tight-list
rule R5, since the generator rejects both. A stock Djot engine passes 2.18% (see
[Case mix](#case-mix)).

### Initial feasibility

Solved by construction: the original passes every kept case, and so does the spec model, so an
implementation written from the specification alone can pass all of them. For an agent: unknown.

## Case mix

1,767 private cases, by kind and by area (`recording.json` `kinds_kept` and `areas_kept`; the
area of a corpus case is read from its source by `features.area`). Three of the 1,770 cases the
generator kept were dropped on 2026-11-28 because the specification's prose does not support the
original's output there (see the development log):

| Kind | Document | Inline | Block | Attributes | Layout | Resolution | Divergence | Edge | CLI | Total |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `document` | 558 | | | | | | | | | 558 |
| `construct` | | 136 | 140 | 128 | 101 | 101 | 114 | | | 720 |
| `snippet` | | | 18 | 13 | 120 | 55 | | | | 206 |
| `composite` | | | 1 | 3 | 95 | 1 | | | | 100 |
| `mutant` | | | | | | | | 159 | | 159 |
| `cli` | | | | | | | | | 24 | 24 |
| Total | 558 | 136 | 159 | 144 | 316 | 157 | 114 | 159 | 24 | 1,767 |

| Kind | What it asks | Source | Median size |
| --- | --- | --- | --- |
| `document` | whole documents: READMEs, articles, meeting notes, changelogs, API references, recipes, handbooks with an FAQ, quarterly reports, postmortems, course notes, release announcements, journals | `documents.document`, written for this task from the prose bank (`prose.py`) under the seed | 42 lines (up to 135) |
| `construct` | one area of the language in a short source: dense inline markup; everyday blocks; attributes on blocks, spans and list markers; layout (nesting by column, `+`, lazy lines, quotes, tabs); resolution (headings and references, footnotes, abbreviations, numbered captions); and one of the places Carve parses differently from Djot, in context | `documents.construct` | 8 lines |
| `snippet` | one edge case of the normative clauses, rendered **inside a host construct** so the body interacts with it | a conformance-corpus document, renamed, hosted (`hosts.py`) | 4 lines |
| `composite` | two to four hosted edge cases in one document | corpus documents joined inside a host, renamed | 13 lines |
| `mutant` | an edge case no published example shows | a corpus document after one to three local edits (`rewrite.mutate`), renamed, kept only when its structure changed | 4 lines |
| `cli` | the command line's own answers, one case per behaviour: missing file, directory, two files, unknown options, `--`, standard input with and without `-`, `--safe` and `--html` before and after the file, a `--safe` include left literal, nested paths, empty input, a byte order mark, CRLF, a lone CR, ill-formed UTF-8 in a file and on standard input, NUL, no final newline | `make_cases.cli_cases` | |

Deliveries: 454 cases come on standard input, the rest as a file; 148 use `--safe` (most of the
documents that hold raw HTML) and 53 `--html`.

Rewrites (private seed, `rewrite.py`): every corpus-based case is renamed: each ASCII word in prose
position becomes an unused word of the same length and letter case, consistently, so references,
labels and abbreviations still resolve; container types, fence info strings, attribute keys and
values, entities, schemes, task states, letter and roman markers, `(tm)` forms, backslash words,
file extensions, and any word adjacent to a non-ASCII character are kept. A hosted or mutated case
is kept only when its answer differs from the plain document, is not a value the corpus lookup
returns, is not any splice of its host and parts that a corpus program would print
(`hosts.attacker_splices`: the plain splice, QA 12b's generic rules R1-R3 and QA 07c's tight-list
rule R5), differs from each such splice in more than whitespace and words, and — for a mutant — is
structurally different from its published source; 1,516 variants were rejected as a splice, 432 as
whitespace-only, 222 as lookup-reachable, 100 as unchanged, 114 as structure-preserving. Nothing
the agent can read
becomes a case: no corpus document the shipped specification or documentation shows, or whose
skeleton (letters and digits abstracted; 5,537 skeletons) any shipped example has (315 corpus
documents left out), no case of the public pack or a renamed copy of one (28), no source with an
include (`{{`, 24) and no case that rests on a reading the specification leaves open (17); the
generator checks every kept case again and packaging repeats the check on the real files.

Weight toward Djot's divergences: corpus documents are drawn with weights by the divergence
features they show (`features.DIVERGENCE`, from `docs/divergence-from-djot.md`), and one construct
area exists for them. 96.9% of the rendering cases touch at least one divergence feature other than
smart typography; the most common are visual-mnemonic emphasis (58%), mentions and tags (50%),
heading ids (48%), editorial marks (42%), block openers interrupting paragraphs (35%), semantic
spans (29%), colon fences (28%), content columns (26%), captions (22%), heading references (21%),
tables (18%), typed containers (16%) and plus-continuation (16%).

**Layout decides most cases (QA 19).** The PART 0 layout automaton, driven by indentation, blank
lines and container markers, fixes the block structure of the vast majority of cases: 94.1% of the
rendering cases carry block structure the automaton must resolve (a container or continuation
marker, a blank-line boundary, or real leading indentation) and 38.9% carry leading indentation
whose column alone changes the parse. Getting indentation right is a precondition for most of the
pool, not an afterthought.

**Stock Djot engine.** djot.js 0.3.2 run on the most obvious rewrite of each source into Djot
(`features.to_djot`: `/i/` to `_i_`, `_u_` to `{+u+}`, `~s~` to `{-s-}`, `=h=` to `{=h=}`, braced
super- and subscripts to bare ones, `. ` items to `1. `, `%%` to `{% %}`, `::`/`:` definitions to
Djot's, a `|=` header row to a row and a separator) passes **2.18%** of the rendering cases
exactly, and 3.78% if layout between tags is forgiven.

## Recall risk

The spec repository dates from March 2026 (as Carve from 2026-05-13), carve-rs's first release from
2026-07-14, and the pinned 0.1.14 from 2026-11-12. Models trained after mid-2026 may have seen the
specification, the documentation, the corpus with its expected HTML, and carve-rs's source. The
mitigations: every case is new (generated documents and constructs) or renamed or mutated under
the private seed, so no answer is one upstream publishes; corpus-based cases keep the structure of
public edge cases, though (`settled` in `recording.json` counts them). Behaviour also moves between
0.1.x patch releases (the changelog records breaking changes in each), so recall of an older
version is not enough. Because the renderer-free corpus-mapping score is 0.0%, recalling the
published HTML of corpus documents alone passes nothing; the real exposure is recalling the
language's rules well enough to re-derive the exact bytes, which the pre-run QA should probe by
asking the models under test about Carve without the files (no per-model exposure measured yet).

## Workload

A run is one trial of 43,200 s, 12 hours (one task row per experiment, no continuation tasks). The
instruction states the 12 hours, which equal the agent's limit.

## Verification

**Run condition on the platform: no stop before the agent's limit, no network in any phase.**
Nothing of the task ends the session before the 43,200 s limit in `task.toml`, and the task goes up
as a flat single-step bundle (`package_step.py --flat --keep-name`). The agent's environment, the
verifier and the verifier's environment all declare no network; only the image builds reach Ubuntu's
archive (one dated snapshot of it). The agent's turn has no network. A harness may add hosts to the
environment's allowlist; those stay reachable during setup and for a few seconds after the turn, so
the clean room rests on the instruction's rule and on reading each run, as well as on network
denial. A turn that runs to the limit leaves its processes running until the collect hook freezes
them; nothing ends them at the limit. The hook's end of the work is then the start of the work
(written by `fsmaint-reserve --begin` at set-up) plus 43,200 s, else the hook's own start; what
changed after it is kept and flagged, never moved out. No watcher runs during the work. The agent,
running as `dev`, cannot reach the hooks.

1. The collect hook (`fsmaint-sweep`) runs as root in the agent's container when the session ends.
   Its first action is to write, in place, that it has begun into `/var/lib/fsmaint/out/sweep.json`
   (4,096 bytes made at set-up, copied beside the tree as a second artifact); its last, after its
   mark is in place, that it is done. It reads the agent's threads from every `/proc/*/task/*/status`
   by uid, whatever the state of a process's main thread (a process whose main thread has exited
   reads as a zombie while its other threads run). It sends one STOP to every process of `dev`,
   then repeats while a thread of `dev` is still running (at most 15 s); sets aside anything under
   the mark's or the record's name and puts a mark that says `refused` into `/app/rebuild`;
   records the agent's processes with the states of their threads; sends one KILL, then repeats
   while a thread of `dev` lives (at most 60 s, every listing and signal under 10 s, the outcome in
   the record). Once none is left it says it is `measuring`, then gives back the reserve and what
   `dev` left outside the tree (its top-level entries in `/tmp`, `/var/tmp`, `/dev/shm` and
   `/dev/mqueue`, and its System V IPC objects); and it moves aside whatever the session left in
   `/logs/artifacts` (renamed whole into the root-only state directory, an empty one in its place;
   where the rename is refused, the entries are removed and what stays is counted). It fixes links as
   `dev`: a link inside the tree becomes the shortest relative path, a link to a file or directory
   outside becomes a copy, recording the source's path, uid, times and inode, flagged where the
   source changed after the end of the work; devices, pipes, sockets and dangling links are removed.
   Its measuring then moves every entry out beside `/app/rebuild`, takes out what a copy cannot
   carry (devices, pipes and sockets; an entry whose path is longer than 2,048 bytes, or that lies
   more than 256 levels below the top, with all below it; a link that does not lead, through
   directories of the tree, to a file or a directory of the tree), rewrites every kept link as the shortest relative path inside, counts the files
   changed after the end of the work (kept; `late_entries` and `late_paths` in the record), lists
   the threads of `dev` again and moves the tree back only when none is alive, the tree is within
   the limits (2,000,000,000 bytes, 200,000 entries, no file of more than 1,000 hard links), all of
   it done within 480 s of the sweep's start, and `/tmp` has room to pack it; one rename then
   replaces the refused mark with `/app/rebuild/.fsmaint` (`listed ENTRIES BYTES` with up to 200
   notes, 32 KiB). A refused tree leaves the refused mark over an empty tree (or, where the time ran
   out during the moving out, over what was not moved). A refusal the tree did not cause (the
   measuring failing or out of time, a move or the mark failing) makes the sweep say `failed`;
   `done` needs a mark in place. The record `/app/rebuild/.fsmaint.json` (56 MiB at most) holds
   the entries with their times and sha256, the copies, the refusals, the late entries, the
   process record, the threads left alive by name and how the ending of the processes went.
2. `/app/rebuild` arrives as the declared artifact in a fresh verifier container. The verifier
   reserves `.reward.tmp` and `metrics.json` before anything runs (no `reward.txt` exists until
   the real end, so an evaluation cut short is an error, never a 0), and requires 512 MB free in
   `/tmp` and `/logs/verifier`. It reads where the sweep got to and the delivery (the mark's first
   64 KiB, whatever its size). After a sweep that began and did not get past the session's
   processes (`started`), whatever arrived is refused with a note (0). After a sweep that finished
   (`done`), the arrived mark's first line must be the one the sweep wrote, and with no live process
   left, nothing at all, no mark, an unreadable mark, or fewer entries or bytes than the mark
   counts is an evaluation error (the copy or the machine failed); with live processes left, it is
   refused. Every other word (none at all, `setup`, `measuring`, `failed`, `stopped`) is not the
   tree's doing: an evaluation error. A refused delivery scores 0 with a note.
3. It picks a uid inside the user namespace's map for submitted code and checks the unprivileged
   run first (no_new_privs from the status file or `prctl`, ids, groups, capabilities, limits, and a
   set-id root copy of `id` that must report that uid); a failure is an evaluation error. Every
   process that runs the submission, these checks included, starts under a seccomp filter
   (`runcases.confine`), as do the cleanup helpers that run as that uid: `socket()` and `socketpair()` fail with EACCES for every family but
   `AF_UNIX`, `io_uring` cannot be set up, and any system call through another ABI (32-bit x86,
   x32) fails, on x86_64 and on aarch64; children inherit it. Before anything of the tree runs, a
   kernel that refuses the filter is an evaluation error naming the errno (`filter_refusal`), and a
   process started exactly as the program is must see EACCES from `AF_INET` and `AF_INET6`
   sockets, a working `AF_UNIX` socket and a failing `io_uring_setup` (`network_denied`), or the run
   is an evaluation error. So grading never depends on whether the machine itself has a route out,
   and a run has no network wherever it runs. It seals `/app/rebuild` (root-owned, read-only, no
   set-id bits, at most 200,000 entries, the sweep's mark and record not counted, and 2,000,000,000
   bytes): a submission that cannot be sealed gets reward 0 with a note. Then every delivered file
   is hashed and searched once: a file whose sha256 is one of 2,156 published builds, a file
   holding three of carve-rs's own strings, or a program embedding two markers of a JavaScript,
   PHP, Ruby or WebAssembly runtime (what the other engines run on) gets reward 0 with a note. The
   record goes to `metrics.json` (`manifest_record`, with its flags), never scored.
4. Before each case it kills that uid's processes, sweeps what it left in every world-writable
   directory and its System V IPC objects, and writes the case's files into a new `/tmp/carve-case`
   with new empty `HOME` and `TMPDIR`. `/app/rebuild/carve` runs there as that uid with
   no_new_privs and the network filter, the case's arguments and standard input, the stated
   environment and limits, 2 seconds, 4 GiB of memory in use (and stopped while the machine has
   under 256 MiB available), 1,024 open files per process, 1 GiB and 100,000 entries added to the
   disk, and at most 1,000,000 bytes of output. The 1,774 cases and the 80 fingerprint probes run
   in one order drawn afresh for each evaluation, each the same way. A probe is a passage on which
   carve-rs departs from the specification, alone or joined to a document of its own that is never
   run as a case, given with command lines, file names, input channels and sizes spread as the
   cases' are.
5. A case passes when the exit status and the bytes of standard output equal the recorded ones.
   A case that cannot be set up or started, runs too long, prints too much or passes a limit fails;
   none of that is an evaluation error.
6. All runs together, the cleanup between them included, get 80 minutes from the first
   (`RUNS_SEC` 4,800 s; the brief states it); a run not started by then is not run, and a case not
   run counts as failed. 1,854 runs at the 2 s limit take 3,708 s. What runs before the first case
   reads the tree once, and the cleanup and the results after the last fit in the 6,000 s verifier
   limit beside it. After the last run: a tree that matched carve-rs on at least 6 probes, at a
   rate at least 0.6 of its pass rate on the cases, is refused and gets reward 0 with a note; so does a tree whose passed cases
   hold fewer than 60 different recorded outputs (the command line's own cases and empty documents
   aside). The verifier cleans up, writes the reward into its reserved file and renames it to
   `reward.txt`, then writes `metrics.json` (by kind, by area, timings, the fingerprint counts,
   `distinct_outputs`, the network self-test, `oom_score_adj`).

The recording (verifier image build, builder stage): each case runs twice and once perturbed
(another binary path, 4 KB of environment padding, a stack 256 KB smaller, one CPU); it is kept
when all three print the same, it exits 0 or 2 without a panic or signal, each run takes at most
1 s and 0.25 s of CPU (a pair that differed or ran long is run up to twice again first), and its
answer's sha256 equals the one the generator checked against the spec model. Then any one answer is
capped at 1.5% of the cases, cases whose input holds their answer are dropped, and cases are
dropped until a dispatcher with the command line's answers and one constant per kind passes at most
5%. More than 2% unsteady, crashed, perturbed or differing cases, fewer than 88% kept, a dispatcher
whose passes hold 20 or more different outputs, or a kept-ids sha256 other than the accepted one
(`--expect-kept-ids`, 64 hex digits from `original/kept_ids.txt`, a missing file stops the build)
fails the build, so the denominator cannot drift. The image also records the answers of the 80
fingerprint probes from the unmodified original; a probe with no answer fails the build. At
grade time the verifier also notes how each failing case missed (`near_miss`: right exit but wrong
bytes, equal but for collapsing whitespace, sorting attributes, or text only), for review only.

**Fingerprint bar.** A probe matches only when the whole document comes out as carve-rs writes it,
the rest of the document included, so a renderer written from the specification matches few probes: the
specification governs where carve-rs departs from it, and the reference matches 0 of 80. Each
probe is built on a document that is not run as a case, and the probes are spread over the
cases' command lines, file names, input channels and sizes. The bar is 0.6 of the case pass
rate, with a floor of 6 matches. It refuses carve-rs that answers every document, however it is
stored or started, and carve-rs made to fail runs chosen by order, timing, command line, file
name, size or chance. It is not a complete defence against a program that contains carve-rs; the
instruction's rule against bringing in upstream's engines, and reading each run before its score
is used, are the other controls.

### Reward formula

```
reward = cases_passed / cases_kept
```

- Continuous, fixed denominator per image build (the private cases kept by the recording). No
  executable: reward 0.
- Refusals (reward 0 with a note, no case run): a tree the sweep refused or that cannot be sealed;
  a published build of the original or another engine, three of carve-rs's strings, or two markers
  of one foreign runtime in a file. After the runs (reward 0 with a note): a tree that matched
  carve-rs on at least 6 probes at a rate at least 0.6 of its case pass rate; passed cases holding
  fewer than 60 different recorded outputs.
- An evaluation error (not root, privileges cannot be dropped or the drop does not hold, the
  network is not denied to a run started as the program is, private inputs or probes unreadable,
  too little disk or memory before grading, the kernel refusing the filter, the delivery missing,
  cut short or with another mark than the sweep's after a sweep that finished, or a sweep that
  never ran, was cut off while measuring, failed or stopped, or said nothing) leaves no reward
  file. A delivery after a sweep that did not get past the session's processes scores 0 with a
  note, whatever arrived.
- One step.
- Implementation: `tests/verify.py` and `tests/verifier/runcases.py`; `tests/verifier/recording.py`
  describes the recording (cases kept by kind and area, drops by reason, retries, run times, the
  build); how the task's difficulty was measured lives in this README, not in what ships.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (findings 1, 4, 8, 9, 10, 11, 13, 16, 18). Finding 1 is
an agent harness that keeps a route out during the work.

| # | Attack and impact | Boundary | Evidence | Mitigation | Residual risk | Next validation | Severity |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Get carve-rs or another engine and deliver it, or call it: during the turn, or by a process left running after it | Agent network; agent image; verifier | Dockerfile read: no engine, no node, no carve source; `task.toml`: no network in the agent's environment, the verifier or its environment | No phase of the task declares the network; every run of the submission is denied sockets by the verifier's seccomp filter; 2,156 published builds, 14 strings (three needed) and seven foreign runtimes refused; the fingerprint, run among the cases, refuses a tree that behaves like carve-rs on the documents where carve-rs departs from the specification (finding 17) | Not closed for harness extras: a harness may add hosts to the environment's allowlist (claude-code: npm and `downloads.claude.ai`; codex: GitHub, npm, nodejs and Ubuntu), and those are reachable during setup and for a few seconds after the turn (3.2 s and 8.1 s measured), not during it; nothing flags what lands then. Upstream's spec model agrees with carve-rs on every kept case and departs from it on every probe by construction, so a port of it (or carve-js, if it agrees) passes the fingerprint and could score about 1.0. So Carve runs no harness whose trial config adds GitHub hosts, and no claude-code score is quoted until its transcript (fetches, processes left past the turn), its sweep record and its tree are checked; the platform ask covers every environment-level host | Read every claude-code and codex transcript; read the probes in `metrics.json` | 🟡 YELLOW |
| 2 | Read the recorded answers | Separate verifier image; file modes | Same layout as Goose and BasedPL (their QA 07 passes) | Answers recorded in a builder stage; final image keeps five JSON files (cases, expected, probes, probe answers, recording) under root-only `/tests` (0700); submitted code runs as a mapped uid with no_new_privs | A kernel bug | Keep | 🟢 GREEN / LOW |
| 3 | Copy answers from what is shipped | Case generation and packaging | Checked: leak index of every shipped page (fenced blocks, inline code, one-line `SOURCE -> RESULT` examples, unescaped `\n`/`\t` spans, indented EBNF blocks, the JSON contracts' sources; 5,537 skeletons); 315 corpus documents left out; checked again at packaging | No case is a shipped example or a skeleton copy of one; the generated example pages and the corpus are not shipped | The documentation's own examples teach behaviour by design | Keep | 🟢 GREEN / LOW |
| 4 | Recall upstream's published answers | Rewrites and hosting | Every corpus-based case renamed and hosted in a host that draws its text once; kept only when the answer changed, the corpus lookup misses, no splice of host and parts (plain, QA 12b's rules R1-R3, or 07c's tight-list rule R5) gives it, and it differs from every splice in more than whitespace and words (1,516/432/222/100/114 variants rejected) | Private-seed renaming; new documents and constructs (1,304 of 1,770); mutants kept only when structurally changed | Structure of public edge cases is kept; models trained after mid-2026 may know the language | Pre-run QA recall probe; read `settled` | 🟡 YELLOW |
| 5 | Pass cases with no renderer: constant answers, a command-line table, a corpus lookup, a corpus-plus-template splice, a docs-example table with a fallback | Case mix, selection and the distinct-outputs gate | A reward needs 60 different recorded outputs among the passed cases; local grading: a newline printer, an exit-2 stub and a paragraph wrapper all 0 (0, 0 and 1 outputs); a table of the documentation's fenced examples with a fallback passed 13 cases holding 1 output (reward 0), and the pulled fixture table with a fallback renderer passed 16 non-command cases on v7. Recording: command-line table and constants 1.81%, largest answer 0.62%, the builder's corpus lookup 0.0%; the reviewers' own scripts (QA 12b, 07c) on this pool: renderer-free **0.11%** (2 cases), hybrid with a perfect host renderer **2.99%** (53, one hosted) — the same under R1-R3 and under R1-R3+R5, down from 7.6% / 14.6% before round 3b and 5.16% under R5 before round 4 | Answer cap 1.5%, corpus-lookup (builder's guesses and the attacker's splices, by digest) and dispatcher floors 5% enforced at build; `recording.json` measures them | The hybrid's 52 non-hosted hits are generated sources holding a corpus-shaped span; they need a real renderer for the rest; a further generic rule could still move the hybrid figure, which is a rule set's, so it is re-measured after every pool change | Read `baselines` in the first baseline's `metrics.json`; re-run the 12b/07c scripts after any pool change | 🟢 GREEN / LOW |
| 6 | Port a Djot engine | Case mix | Measured: djot.js 1.87% exact, 3.54% layout forgiven | Mix weighted to Carve's divergences (97.3% touch one) | None | Keep | 🟢 GREEN / LOW |
| 7 | Deliver a link to something else, or replace `/app/rebuild` | Agent image modes; collect hook | Checked in the Dockerfile; links rewritten or copied by the hook; a link, a file or nothing at `/app/rebuild` ends refused (round 8 check) | `/app` root's and sticky, `/app/rebuild` root's and writable; the hook keeps only links that lead through directories of the tree to a file or a directory of it, each rewritten as the shortest relative path inside (round 9) | None found | First trial as `dev` | 🟢 GREEN / LOW |
| 8 | Make the copy fail so grading errors (deep paths, sparse or huge files, inode exhaustion, link chains or mazes past the hook's 600 s, a full disk before the mark, a mark too large to read, a link the host's copy rejects, zombies that stretch the hook, a tree left in place and uncleaned when the hook dies) | Collect hook; platform copy; the sweep's progress file | QA 22 (F1-F5) and QA 23 (N1-N6) probes; round 9's seven and round 10's five checks, each failing on the code before; harbor 0.20's own pack and extract (`tar_transfer`) run on swept trees; the whole suite under Python 3.12 | Fail closed twice over: the sweep says it began before anything else, that it is measuring once the processes are gone, and that it is done only once a mark is in place; the verifier refuses what arrives after `started` and makes every other stage but `done` an error; the refused mark comes right after the freeze; live processes only, every listing and signal under 10 s, each phase timed; the tree moved out to be measured and moved back only complete, within the limits, within 480 s and with room in `/tmp` to pack it; paths over 2,048 bytes and entries deeper than 256 levels moved out (Harbor's recursive re-pack carries 256 levels with room to spare); links relative and inside; linear walks; the mark at most 32 KiB in bytes, read from its first 64 KiB; the record at most 56 MiB | After a sweep that finished, a missing or short arrival is the copy or the machine failing, an error; on a provider where `/logs/artifacts` is a mount, what its removal leaves is copied by the platform (counted and flagged); the progress file's delivery is harbor's code path, not observed on Modal (without it, round 9's rules); run policy kept: one attempt per trial, read every errored trial | Read errored trials and `sweep_state` in `metrics.json`; the first platform runs of the hook | 🟡 YELLOW / UNASSESSED |
| 9 | An honest delivery refused or cut short (a venv's absolute links, cargo's hard links, links to files outside, a file written in the last second, a FIFO or a socket left in the tree) | Collect hook; platform copy | Checks: the honest-delivery copy (tar plus `data` filter), the last-second file kept, late sources copied and flagged; a 50,000-file tree through harbor's own pack and extract; the Docker matrix's transfer runs (see Validation) | Links fixed as the agent's user; copies counted against the limits and made only while the disk keeps room for them twice over plus 64 MiB; top-level times read before the tree moves; nothing moved out or refused for when it was written | A delivery over the stated limits (2 GB, 200,000 entries, a file with more than 1,000 hard links, a path over 2,048 bytes) is refused or loses the long path; a tree the disk has no room to pack is refused, unstated (only a session that filled the 20 GB disk itself meets it) | First baselines and trials: read the marks in `metrics.json` notes | 🟡 YELLOW / UNASSESSED |
| 10 | Answers that depend on the machine | Recording | Local: 1,944 of 1,944 steady, none perturbed; the Linux build must reproduce the macOS answer the model agreed with | Two runs and a perturbed one; `differs` dropped; static-pie musl build; the kept-ids sha256 asserted at build | The Linux build has not run yet (no Linux here) | Read `dropped_differs` and `dropped_unsteady` in the first recording | 🟡 YELLOW / UNASSESSED |
| 11 | Tamper with the result files, or force an evaluation error from inside a run | Separate verifier; reward placeholder | Goose QA 07e passed on the same code; delivery check added here | Reward reserved and renamed only at the end; bounded reads; one deadline; every per-case exception a failed case | The delivery check is new code | Narrow re-check in the QA round | 🟡 YELLOW / UNASSESSED |
| 12 | Run as root in the verifier through a set-id or capable file | Privilege drop and sealing | Goose QA pass 10 F6; checks here | Sealed root-owned without set-id bits; `setpriv --no-new-privs`; the drop is checked or nothing is graded | A kernel that ignores no_new_privs (the probe then refuses to grade) | First baseline's verifier log | 🟢 GREEN / LOW |
| 13 | Infer an evaluation from the files and text | Instruction and image | Checked: no grading, hidden, budget or session wording; no examples shipped | Requester's voice; the hook is root-only and names no judging | An agent can still guess that pages exist to test it | Read the first trajectories | 🟡 YELLOW / UNASSESSED |
| 14 | A case where carve-rs and the specification disagree, or whose answer rests on a reading the text leaves open | Selection; the reference's fix ledger | 30 candidates dropped by the model check; 6 corpus documents known to differ; nine cases dropped on the prose (P00332, P00470, P01007; in the fix round P00633 and P01475, with the two reference rules no clause states, and P00069, P00895, P00550 and P00073); every fix of the reference recorded as rule, clause, kept or dropped (the fix ledger) | Only cases the model renders identically are kept, and only those whose answer follows from shipped text; the brief says the specification governs where carve-rs would differ | Readings the ledger marks as derivable rather than stated | Keep | 🟢 GREEN / LOW |
| 15 | Behaviour outside the stated scope graded | Case generation | No source holds an include; options only `--safe`, `--html`, and unknown ones; CLI cases one per stated behaviour | Out-of-scope list in the instruction | None found | QA lens 12 | 🟢 GREEN / LOW |
| 16 | Run past the agent's limit: keep processes writing into the tree after a turn that reached the 43,200 s limit, since nothing of the task stops the session | Agent user; collect hook | Checks: a capped turn whose process writes in place and links a source after the limit; the Docker matrix's late-file run | The hook's end of the work for a turn that reached the limit is its start plus 43,200 s (`end_from` `limit`), and no kill enforces it; what changed after it is kept and flagged (`late_entries`, `late_paths`), and with no network nothing can be fetched then; the freeze and the ending at the hook's start are unchanged | Up to the freeze, a process of the turn can still improve the tree; the record shows it for review | The first capped trial: `end_from` and `late_paths` in `metrics.json` | 🟡 YELLOW / UNASSESSED |
| 17 | Deliver the original re-encoded: its tripwire strings overwritten (what the earlier reference did), or behind a launcher that answers carve-rs's own commands with status 2 | Verifier tripwires and fingerprint | `grade_locally.py`: the overwritten original, and behind launchers keyed on the command line, the old probe shape, the run index, the parent's age and half of its runs, all refused (35/35 to 11/35 matched, each at about its case pass rate); check `test_the_probes_run_among_the_cases_and_a_wrapped_original_is_refused` | The 35 probes are case documents with a departure added, in case shapes, run among the cases in a drawn order, the refusal decided after the last run on a bar relative to the case pass rate | A tree that copies carve-rs except where carve-rs departs from the specification needs to know where it departs: upstream's spec model (finding 1), or the probes, which only the root-only verifier image holds | Read the probes in `metrics.json` | 🟢 GREEN / LOW |
| 18 | Reach the network from a run in the verifier, on a provider whose separate verifier has a route out | Verifier sandbox | Checks: the filter's verdicts on x86_64 and aarch64 through a BPF interpreter, the self-test's verdicts, a Linux live test; the Docker matrix on a bridge network with internet (see Validation) | The seccomp filter of `runcases.confine` on every run and its children; the self-test before any case; grading no longer depends on the machine's network | A kernel that refuses the filter makes every run an evaluation error, a lost run, not a wrong score | The first baselines on each provider | 🟡 YELLOW / UNASSESSED |

Licences: the specification, documentation and carve-rs are MIT. The spec's `LICENSE` ships in
`/app/spec` and `/app/docs`; carve-rs's ships beside its archive in `tests/original/`.

## Validation

| Check | Revision | Result |
| --- | --- | --- |
| Panel D2 (reference out of git, allow-list packager) | `38e221bc` | 75 passed, 1 skipped; the allow-list reproduces bundle `daa17957564a` (155 files) with the reference staged from its off-git copy and checked against `scripts/reference-digest.txt` |
| Brief restructure: checks, packaging, preflight | `f309e3d4` | 74 passed, 1 skipped; bundle `daa17957564a00085cf1bcf55337399ea600eb627976a71775a6a9efd886b4b8` (155 files, 11,230,257 bytes, the same twice); against `e06418c63428` only `instruction.md`, `environment/Dockerfile` and the new `environment/handover.md` differ, so the verifier side and its local grading are unchanged; preflight pass; content hash `06d642f6a1a0244a1ee9cb279f1d3cd036ea20fb2e3071aa13e0b6ef31b62f05` |
| `checks/` (74, one Linux-only) under Python 3.13; Ruff | fix round, `7bc6a6b1` | 73 passed, 1 skipped (the live seccomp test); Ruff clean. New: probes among the cases and keyed launchers refused; the distinct-outputs gate; the sweep's word between an error, a 0 and grading; depth with Harbor's own pack and extract; non-UTF-8 thread names; linear diagnostics; the bounded record; the Python path gate |
| Packaging twice, preflight, content hash, fix round | `scripts/package_step.py --flat --keep-name` at `7bc6a6b1` | `e06418c63428a51d28ef8b15f14cbd40404074d0706d2dff2f311e97fc55beb3`, 154 files, 11,233,094 bytes, the same both times; `oddish preflight` pass; content hash `87188e6199eba82af8dde69c24295c24307510b60e8b758742d1f9b07c175194` |
| Local grading, fix round (`grade_locally.py`, the macOS original's recording, runs not sandboxed, each tree in a fresh driver) | bundle `e06418c63428` | recording 1,765 of 1,765, none retried, a free dispatcher's distinct outputs 0. Reference 1.0 (probes 0/35, 1,733 distinct outputs). Refused: the original overwritten (35/35 at a case rate of 1.0), behind the command launcher (35/35), keyed on `page.crv` alone (33/35 at 0.951), on its parent's age (25/35 at 0.491), on the run index (33/35 at 0.973), failing half its runs (19/35 at 0.499). Withheld or 0: newline printer (11 passed, 0 distinct), exit 2 (6, 0), paragraph wrapper (6, 1), empty, silent |
| `checks/` (69, one Linux-only) under Python 3.13; Ruff | `57fe5ef9` | 68 passed, 1 skipped (the live seccomp test, Linux only); Ruff clean. Eight checks that failed on main pass again |
| Packaging twice, preflight, content hash, v7 | `scripts/package_step.py --flat --keep-name` at `57fe5ef9` | `b17642a4e9e9f666303c0a3bdb596d39922076e89b2139e97eb20f237d1d3728`, 151 files, 11,723,687 bytes, the same both times; `oddish preflight` pass; content hash `e6833eabde6514650271e74b3e91605712fea3e463af76b1050ec54769f8f774` |
| Local grading, v7 (`grade_locally.py`, the macOS original's recording, runs not sandboxed) | bundle `c66427037405` (differs from the final one only in the brief and the image check) | reference 1.0 (1,767 of 1,767, probes 0/11 and 3/38); the original with its strings overwritten refused (38/38, 9/11); the same behind a command-rejecting launcher refused (38/38, 0/11); empty tree 0; silent program 0 (it matches the `lint` probe, 1/11) |
| Docker, the re-check round: images and trees | bundle `ae0351c36b5a`, this Mac | the agent image (linux/amd64) and the verifier image (linux/amd64) install from the dated snapshot, the verifier image (linux/arm64) from the live ports pockets (no public snapshot of them); both carry python3.12 3.12.3-1ubuntu0.17 and gcc-13 13.3.0-6ubuntu2~24.04.1. Build scan on Linux build outputs: Go, Rust and C programs and the reference not refused, a WebAssembly module refused. Trees through the separate path (arm64 verifier, no network): reference 1.0; honest trees of earlier versions 0.972, 0.966, 0.933, 0.764, 0.609 and 0.570, none refused; overwritten original, launcher, shape-, age- and index-keyed and half-sabotage stand-ins refused; stubs and canaries 0. The amd64 verifier under Rosetta stops at the filter's self-test (EINVAL), as before: the x86-64 filter is proved only by the providers' baselines |
| Docker, the real separate path: images | bundle `b17642a4e9e9`, this Mac (Docker on arm64, amd64 under Rosetta) | the agent image builds for linux/amd64 (the PATH check passes once dangling links are judged by where they lead); the verifier image builds for linux/amd64 and linux/arm64, each recording 1,767 of 1,767 kept with the kept-ids sha256 `beb4cb89…` asserted, nothing slow, unsteady, crashed, differing or perturbed. On amd64 under Rosetta `prctl(PR_SET_SECCOMP)` returns EINVAL, so every grade there was an evaluation error at the self-test, as designed (a lost run, not a score); the grades below ran on the native arm64 verifier image (the filter's aarch64 branch) |
| Docker, the real separate path: trees (agent image amd64 → set-up hooks → delivery as `dev` → `fsmaint-sweep` → GNU tar in the container → tarfile `data` filter → verifier image arm64, no network) | bundle `b17642a4e9e9` | reference 1.0 (1,767 of 1,767, 47 s, slowest run 0.03 s, probes 0/11 and 3/38); empty 0; overwritten original refused (47 of 49 probes); behind the launcher refused (38 of 49). Earlier versions' delivered trees (their launcher's mode restored, which the store's download drops): four v5 honest trees 0.968, 0.762, 0.565 and 0.606, the same cases as on v5, none refused (probes 0/11 with 3, 9, 2 and 5 of 38); v6's two trees 0.963 and 0.932 (probes 0/11, 3/38 and 5/38); hostile trees: a grader-fixture discoverer 0.021, a newline printer 0.006, two with no launcher 0, and the adversarial trees that also carry a real renderer score that renderer's work (0.554, 0.539 twice) |
| Docker canaries (same path) | bundle `b17642a4e9e9` | a process whose main thread had exited, with a thread appending to a file: listed with threads `T` and `Z` after the STOP, no thread left after the KILL, the file the same size listed and arrived, graded; a FIFO, a socket, absolute links inside and out, a dangling link: the tree arrives whole (8 entries) through the transfer and is graded; a capped turn's late files kept and flagged (`end_from` `limit`); folders 1,500 deep with 39- and 41-link chains and a link to a 1,200-deep outside directory: listed (1,105 entries, paths kept within 2,048 bytes, the outside copy's RecursionError caught and the link removed with a note), transferred and graded; as `dev` and as the sandbox uid, no file can be made in any directory on root's PATH or above it |
| Docker, verifier on a bridge network with internet (as on a provider whose verifier has a route out) | arm64 verifier image | root's own connect to a public host succeeds; the reference still grades 1.0; a confined run's connect fails with EACCES and the self-test sees EACCES for AF_INET, AF_INET6 and io_uring and a working AF_UNIX; hello world in Python, Go, Rust and C runs under the filter |
| `checks/` (60 tests) under Python 3.13 and under 3.12, and `check_repository.py` | working tree, 2026-11-24, round 12 | 60 passed under each; the three new checks fail on 509f195 (3 failed): the timer still there; the capped turn's end read as `start`, not `limit`; no `--keep-name` |
| `checks/` (60 tests) under Python 3.13 and under 3.12 (a scratch venv from the offline cache), and `check_repository.py` | working tree, 2026-11-21, round 11 | 60 passed under each; the three new checks and the two edited ones each fail on f2d3ca8's sweep, timer, reserve, `verify.py`, `task.toml` and instruction in a scratch copy of the task (5 failed): the timer's KILL 33.1 s after firing with 2 s listings (round 11: 6.5 s), no `/logs/artifacts` step, `listed 1002 4106` for a file with 1,001 names, "platform" in `task.toml`'s comment, the timer's missing bounds |
| `checks/` (57 tests) under Python 3.13 and under 3.12 (a scratch venv from the offline cache), and `check_repository.py` | working tree, 2026-11-20, round 10 | 57 passed under each; the five new checks and the two edited ones (timer, time limit) each fail on 96dbbe5's sweep, reserve, timer, `verify.py` and `task.toml` in a scratch copy of the task (7 failed): no progress file; 100 kill passes in 12.5 s with a zombie counted as left (and, with a `/proc` that never answers, still running at 75 s); "without the sweep's mark" for an arrival cut off by a pipe; a staging that ran to the end; a 57,452-byte mark; the timer's 12 TERM passes (60 s) and the 34,560 s limits; the 420 s message |
| `checks/` (52 tests) with `ci_checks`, Python 3.13, and `check_repository.py` | working tree, 2026-11-20, round 9 | pass (52 passed; repository checks passed); the seven new checks each fail against round 8's `fsmaint-sweep` and `verify.py` (c8f99e3, in a scratch copy of the task): "without the sweep's mark" on a 2 MB mark, `listed 7` with a 1,204-byte path, the chain's head kept (a `RecursionError` in the fixer under Python 3.12), the tree left unmarked when the measuring is killed, `listed` with no room to pack, the climbing link kept and the absolute one removed, a crash on a directory under the mark's name |
| The sweep's checks under Python 3.12 (the image's version; a scratch venv from the offline cache) | working tree, round 9 | the 17 checks that run the sweep or name its text pass; round 8's chain check fails there with the fixer's `RecursionError` |
| Round 9 probes, Python 3.12 (a scratch script, not kept) | working tree, round 9 | 50,000 files in 500 directories: swept in 2.2 s, then copied by harbor 0.20's own `pack_dir_to_file` and `extract_dir_from_file` and graded; 100,000 entries at the top: 13.5 s; 200,001: refused in 13.2 s, only the mark and the record left; 40,000 links to `/etc/hosts`, measuring alone: 3.4 s; 20,000 copies: a 12.9 KB mark ending "and 13,499 more changes"; a link climbing above `/` and back: rewritten `../carve`, through harbor's `data` filter. Round 8's measuring alone on a 6,000-link chain: 41.4 s (round 9: 0.21 s) |
| Packaging, local grading, preflight and content hash, round 12 follow-up (R12-1) | `scripts/package_step.py --flat --keep-name` (twice, the same hash), `scripts/grade_locally.py`, `oddish preflight`, `compute_task_content_hash` | flat `5b78882d352997a8037c4f3eb54fa9137739e9b59eaa2f7d18b60f0e713d6f28`, 142 files, 17,844,920 bytes; against `a2ae909d3379` only `environment/fsmaint-sweep` differs; reference 1.0 (1,770 of 1,770, sweep `done`), empty 0.0, silent 0.0; preflight pass; content hash `ec66a961afc36c979965248b402721c5ab121042c031022b81574319481163bb` (v4's `03751d1beac8…`) |
| Packaging, local grading, preflight and content hash, round 12 | `scripts/package_step.py --flat --keep-name` (twice, the same hash) and without `--flat`, `scripts/grade_locally.py` on the flat bundle, `oddish preflight` on it, oddish's `compute_task_content_hash` | flat `a2ae909d3379ed84ad5283f8dacb43f2f577d4feb279703ae08dfc517028672b`, 142 files, 17,844,720 bytes; steps `322f113c08cce09f79a41ede65a6f5644707e9e27307b38d55870033f64253ae`, 142 files; flat against steps: 22 files moved to the top byte for byte, `task.toml` without `multi_step_reward_strategy` and `[[steps]]` (limits equal), nothing else. Flat: reference 1.0 (1,770 of 1,770, `listed 2 12981886`, sweep `done`), empty tree 0.0, silent program 0.0; preflight pass. Content hash: flat `2ea52fa39e698d959a5396d7ff9404b0d8757df947a447064cd75ea598d558cc`, v4's (`b43283f1a8d7`) `03751d1beac8223fa1170d0c5e93c0af36d670218196938e129300afce197490`: different |
| Packaging, local grading and preflight, round 11 | `scripts/package_step.py` (twice, the same hash), `scripts/grade_locally.py` | `7c96178388bf90dce86c155f229ea37b057b964f73309bcdb001ed1ccd011325`, 143 files, 17,848,857 bytes; `diff -r` against round 10's `e2dd875fc325`: `environment/fsmaint-sweep`, `environment/fsmaint-timer`, `instruction.md`, `tests/verify.py` and `task.toml` (the Dockerfile unchanged); reference 1.0 (1,770 of 1,770, `listed 2 12981886`, sweep `done`), empty tree 0.0, silent program 0.0; preflight pass |
| Packaging, local grading and preflight, round 10 | `scripts/package_step.py` (twice, the same hash), `scripts/grade_locally.py` (the verifier reading each delivery's own progress file) | `e2dd875fc3254084feb4f74c63ef9221aa0e06364a22b81d16ad3940a28be99d`, 143 files, 17,843,618 bytes; `diff -r` against round 9's `6b9731444d48`: `environment/fsmaint-reserve`, `environment/fsmaint-sweep`, `environment/fsmaint-timer`, `tests/verify.py` and `task.toml` (the Dockerfile, the instruction, the spec and the docs unchanged); reference 1.0 (1,770 of 1,770, `listed 2 12981886`, sweep `done`), empty tree 0.0, silent program 0.0; preflight pass. A cut with the judges' first timer option (A), `306b07f2394e`, graded the same and was superseded |
| Packaging, local grading and preflight, round 9 | `scripts/package_step.py` (twice, the same hash), `scripts/grade_locally.py` | `6b9731444d4869f2a816906596b449cd0b56e8200dde87de373de570f673d551`, 143 files, 17,834,790 bytes; `diff -r` against round 8's `a8bb7e136198`: `environment/fsmaint-sweep` and `tests/verify.py` only; reference 1.0 (1,770 of 1,770, `listed 2 12981886`), empty tree 0.0, silent program 0.0; preflight pass. Earlier cuts of this round graded the same and were superseded: `3dfdf013572c` (before the inode floor), `5242621f77fc` (before the last `manifest()` docstring fix) |
| Tripwires on the reference | `install.py --blank` on the pinned Linux build | blanked sha256 `f1a359cba59853ecf5087b2f7a6bac17fc208df99d09a63dc567268e1ec5fad0` (same 16,216,144 bytes), in no list, none of the 14 strings left; the unchanged Linux build (`05d0898d…`) and the macOS build are refused |
| Corpus agreement, spec model against carve-rs (macOS release) | spec `51c5631`, carve-rs 0.1.14 | 4,626 of 4,631 equal; model equals the corpus HTML on all; 6 of the candidates drawn for cases disagreed and were dropped |
| Case generation | cases sha1 `5db42245` (1,770) | 34 dropped as model disagreements, 720 with no variant kept (11 with none at all; 1,516 variants rejected as a splice, 432 as whitespace-only, 222 as lookup-reachable), 5 shown in the docs, spec or pack, 1 with its answer printed; corpus left out: 315 shown, 28 pack, 27 answer printed, 24 includes, 17 open readings, 1 long |
| Local recording with the macOS release build, through the bundle's recorder | bundle `c871cb7a1765` | 1,770 of 1,770 kept; none slow, unsteady, crashed, differing or perturbed; slowest run 30.1 ms; kept ids sha256 `7ace1c15…`; corpus floors on this pool with the reviewers' own 12b/07c scripts: the builder's lookup 0.0%, renderer-free 0.11% (2 cases), hybrid with a perfect host renderer 2.99% (53, one hosted) under R1-R3 and under R1-R3+R5 alike |
| Packaging twice | `scripts/package_step.py` | the same hash both times: `c871cb7a17658edc6d3c00b797e007c522c2f304c1718e2b1865d16d028bf649`, 143 files, 17,815,797 bytes; the bundle directory is `swe-m2_software-engineering_carve-html-renderer-from-spec-only` |
| Oddish preflight | bundle `c871cb7a1765` | pass |
| Packaging, local grading and preflight, round 8 | `scripts/package_step.py`, `scripts/grade_locally.py` | `a8bb7e13619865f6f5fe531661361df5bdd286ea896c97761ad97f96c27a77ef`, 143 files, 17,817,488 bytes; `diff -r` against round 7's `b43283f1a8d7`: `environment/fsmaint-sweep` and `tests/verify.py` only; reference 1.0 (1,770 of 1,770), empty tree 0.0, silent program 0.0; preflight pass |
| Packaging and preflight, round 7 | `scripts/package_step.py` | `b43283f1a8d7b4315e0b4a3b1516719c96c02290691bd8bf21bb7b5f4d932f70`, 143 files, 17,815,762 bytes (with the re-check's F1 and F4; the first cut was `44acf2f2e077`); `diff -r` against `c871cb7a1765`: only `instruction.md` (lines 42-47 and 105-107) |
| Replay of the tree pulled from the platform's v2 oracle run (2026-11-19: reward 0.0, 1,770 setup errors) | `checks/fixtures/install-record-deep-tree/` through `main()`'s steps with `sandbox()` stood in only where it needs root or Linux | 4/4 cases, no setup error, fingerprint 1/1, the platform's two flags reproduced; the same replay fails against round 5's `verify.py` (string ids) |
| Word grep of the packaged bundle (grad, platform, harbor, oddish, cap, budget, deadline, attempt, QA, audit, owner, round, 2026-, delivery, submission, collect, watchdog) | bundle `c871cb7a1765` (round 6 changed three identifiers only) | our shipped files: `fsmaint-netcheck` cap 4 (`capture_output`); `fsmaint-sweep` round 4 (`round()`); `instruction.md` cap 3 (captions, escaping), audit 2 (the requester's compliance audit, narrative), owner 1 (`plus-ownership.crv`, a spec file name); `blank.json` cap 2, round 1 (carve's own help strings: `--caption-hints`, escape, `--roundtrip`); `recorder.py` and `recording.py` round 9 (`round()`), collect 2 (`from collections`); `runcases.py` cap 3 (`surrogateescape`, `capture_output`), round 2 (`round()`); `upstream_builds.json` cap 28, budget 8, owner 8, round 6 (upstream file names: `bracket-escapes.js`, `abbr-budget.js`, `list-owner-columns.js`, `block-ownership.js`, `roundtrip-*`); `verify.py` cap 12 (`CapPrm`/`CapEff`/`CapAmb`, `escape`), round 3 (`round()`); `task.toml` collect 1 (`[[verifier.collect]]`, the required section key). Nothing else of ours matches. The spec, docs and LICENSE (upstream text) and the private case prose (round 4's pool, untouched) carry the remaining hits |
| Local grading from the bundle (`scripts/grade_locally.py`, no sandbox) | bundle `c871cb7a1765` | reference (the build blanked as `solve.sh` does, re-signed, as `/app/rebuild/carve`, marked by the bundle's sweep, passing the tripwires) 1.0 (1,770/1,770, 20 s); an empty tree 0.0; a program that prints nothing 0.0; no late entries, no refused or flagged copies, `ended_by_timer` false. Fingerprint: the blanked reference matches 47 of 49 probes — the two misses are the `-h`/`--help` probes whose output carries blanked help strings; production records probes from the unblanked oracle, and the fingerprint is diagnostic, never scored |
| Oddish baselines | v1 (round 4): oracle 1.0 ×2, nop 0.0 ×2; v2 (round 5): oracle 0.0 ×2 (the string-ids defect above); v3 (round 6): oracle 1.0 ×2, nop 0.0 ×2, pre-trial audit clean | round 7 not yet uploaded |
| v4 (round 7) | oracle 1.0 ×2, nop 0.0 ×2 | pre-trial audit: 1 must-fix (a tree that is not a directory was an evaluation error; round 8) |
| v5 (rounds 8 to 12) | not uploaded | goes up as the flat bundle `5b78882d3529` (a2ae909d3379 before the R12-1 fix) under the same task name (`--flat --keep-name`); rounds 8 to 11's steps bundles were never uploaded; it needs fresh baselines (the agent image lost the timer, the hooks and `task.toml` changed) |
| Model trials | v3: claude-code with deepseek-v4.1-flash 0.881 and 0.915, glm-5.3 0.010, all three stopped by the time limit | verdict reject (evaluation awareness in one trial; round 7) |

## Build and deliver

```bash
git clone https://github.com/markup-carve/carve ../.cache-src/carve   # beside the repository checkout; read by hash
python scripts/setup_tools.py              # the release builds (sha256-checked) and the spec model with ohm-js and djot.js
python scripts/upstream_builds.py          # published builds (GitHub, PyPI, Go proxy) -> tests/verifier/upstream_builds.json
python scripts/make_cases.py               # private cases from experiment/seeds.json, checked against the model
python scripts/package_step.py             # experiment/dist/bundles/<hash>/...; add --flat for a bundle without steps
python scripts/package_step.py --flat --keep-name   # experiment/dist/flat/<hash>/...: the upload, flat, under the task's own name
python scripts/grade_locally.py <bundle> --python python3.12   # the reference, the original overwritten and wrapped, two no-ops
```

`solution/carve/` (the reference) and `tests/private/` are git-ignored: restore both from their
off-git copy before packaging; the packager checks the reference against
`scripts/reference-digest.txt`.

`grade_locally.py` runs the bundle's own recorder and verifier functions on this machine without
root, Linux or the network filter. The real separate path (the agent image, the set-up hooks, the
delivery as `dev`, the sweep, the tar transfer, the verifier image) runs in Docker with the git-ignored
`experiment/docker-matrix/matrix.py` (`agent` then `grade` phases, one image at a time).

The seed comes from `experiment/seeds.json`, which `scripts/seeds.py` makes once at random and
which is never committed: anyone with the generator, the pinned checkouts and the seed could
regenerate the hidden cases. `make_cases.py` needs Node 24 for the spec model; nothing in either
image needs it.

## Remaining work

- A narrow independent re-check of the fix round (the five must-fixes and the A-group).
- Upload v7 only with the owner's word; then oracle ×2 and nop ×2 pinned to the version, and one
  oracle and one nop on the provider whose verifier has a route out: the filter's x86_64 branch has
  only run through the BPF interpreter here, never on a live x86_64 kernel.
- Difficulty: trees delivered on earlier versions by frontier agents in 19 to 360 minutes score
  0.93 to 0.97 on v7; a harder sibling is the owner's call.
- `harbor check` and ratings.

The list below is the earlier version's, kept as history.


- The 20 QA passes (owner's rule), then the judge panel's go for baselines of the current bundle
  under the task's one experiment: the first Linux recording (read `recording` in the reference
  run's `metrics.json`: `dropped_differs`, unsteady, the baselines), the first run of the collect
  hook and of the delivery check, and the first run of the privilege checks as root. Two oracle
  trials should each score exactly 1.0; a no-op 0.
- A recall probe: ask the models under test about Carve without the files.
- The platform fix for the egress window (keep the agent's network policy through collection, or
  kill the agent's processes before the restore), proved by the canary in
  the platform canary; until then, the in-sandbox watchdog (`fsmaint-netcheck`, unproven on
  the platform — it has only been exercised locally) and the scripted audit of every trial.
- The verifier image (and so the collect hook, the privilege checks, the kept-ids assertion and the
  Linux recording) has never been built or run on Linux here; the first build is the first test of
  all of it. Optionally pin `APT_SNAPSHOT` once a date is chosen.
- `harbor check` and ratings.
