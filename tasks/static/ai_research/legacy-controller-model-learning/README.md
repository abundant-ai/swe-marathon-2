# legacy-controller-model-learning (AI Research)

Learn the exact behaviour of a discontinued lab sample handler's controller, the fictional
Tellmar SH-40, and deliver a drop-in emulator of its host protocol. The agent has a syntax-only
quick card, 40 recorded LIMS sessions from a narrow usage model, and one working unit on a
service rig whose time is metered. The task is active model learning (system identification of an
extended state machine) under an experiment budget. A second reading is App Cloning of a device
protocol.

Author notes. Nothing in this README ships in the task bundle.

## Layout

| Path | What | In the bundle |
| --- | --- | --- |
| `instruction.md` | The brief | yes |
| `task.toml` | Harbor configuration; separate verifier mode | yes |
| `environment/Dockerfile` | Agent image: Python 3.12, Rust 1.99.1, gcc 12; the rig; the build receipt | yes |
| `environment/docs/SH40-QUICKCARD.txt` | The quick card (syntax, ranges, frames, codes, deck map) | yes |
| `environment/logs/` | 40 recorded sessions (staged, git-ignored) | yes |
| `environment/rig/rigd.py` | The rig link: socket broker, meter, ledger, fixed cadence | yes |
| `environment/rig/machine.py`, `theta.json` | The controller model and its parameter set (staged, git-ignored) | yes, built into a folder only uid `rig` can read |
| `environment/rig/budget.json` | The rig budget | yes |
| `environment/rig/rig`, `replay-logs` | The agent's client and log replayer | yes |
| `environment/rig/rig-start`, `rig-supervise`, `rig-collect` | Root hooks: start, supervise, post-turn collect | yes |
| `tests/` | Verifier image, lockstep runner, scoring, sessions (staged, git-ignored) | yes |
| `solution/` | The reference program (model staged, git-ignored) | yes |
| `checks/` | Local checks: grader fixtures, hostile trees, rig link, reference through the runner, wording | no |
| `scripts/package.py` | Stages the private inputs and writes the flat bundle | no |

The controller model, its parameter set, the generator, the usage model, the seeds, the logs and
the sessions live in a private store outside this repository. `scripts/package.py` takes its path
from `SH40_STAGE`.

## Reward formula

- **Sessions.** 3,000 private sessions in five families, with counts fixed:

  | Family | Content | Weight | Sessions | Length (lines) | Checkpoints per session |
  | --- | --- | ---: | ---: | --- | --- |
  | F1 Normal operation | start-up, loading, incubation at every setpoint, reading, dispensing, unloading; queries, also while the gantry moves | 8 | 450 | 20-150 | 2-6 |
  | F2 Faults and recovery | coincident and successive faults, latch and pending record, pre-emption, promotion, per-code clear and acknowledge rules, re-latch, process commands under a standing fault, retry exhaustion and decay per station class, collisions, crashes, the check order of each motion command | 32 | 750 | 30-200 | 4-12 |
  | F3 Timers and interlocks | expiry on the boundary tick, per-bay door limits ±1, e-stop pause limit ±1, warm-up per setpoint and re-warm, reader timing, door warning, several events on one tick, minute rounding | 28 | 750 | 30-250 | 4-12 |
  | F4 Long sessions and counters | cycle counter wrap or saturation, odometer remainder, service threshold and refusal cadence, exposure accumulated over runs, reagent level | 22 | 450 | 300-600 | 8-30 |
  | F5 Arguments and syntax | range ends ±1, precedence of refusals, malformed lines, every command in every mode and before INIT | 10 | 600 | 10-80 | 4-12 |

- **Checkpoint.** A step is a checkpoint when (a) the reference block is decisive (anything but a
  bare `OK`), (b) at least one single-decision mutant of the reference answers that step
  differently, and (c) mutants of at least two different decisions that leave all 40 recorded
  logs unchanged answer some step of its window differently. So every checkpoint turns on at
  least two decisions the logs do not show; the decisions the logs do show still gate it through
  the window. Within a family no single response block holds more than 15% of the checkpoints.
- **Credit.** Checkpoint j at step t earns 1 when the program's blocks for steps max(0, t-3) .. t
  all equal the reference blocks byte for byte (window W = 3).
- **Session score** s = earned / K, with K fixed at freeze.
- **Reward** R = Σ_f w_f · (Σ_{sessions in f} s) / N_f / 100. Denominators are fixed: a session
  that never ran scores 0.
- **Stops.** A crash, an exit, a malformed frame, a slow answer or a full disk ends the session at
  that step; later steps never match. Allowances: 2 s per response, 3 s plus 40 ms per line per
  session (the brief states 20 ms average, 1 s maximum, start under 2 s). Limits per session:
  1.5 GB of address space (the brief states 1 GB of memory), 64 processes, files of 64 MB, 1,024
  open files. Fail-fast: if the first 200 sessions all answer nothing, the rest score 0 without
  running. Sessions not started after 4,800 s of grading score 0.
- **Checker faults (non-zero status, no reward).** A missing or inconsistent session file; a
  missing rig report; a report in which `dev` could read the rig link's files or its ledger, or
  write a directory on root's PATH, or in which any of those facts is unknown; a missing set-up
  record; a working image on another glibc release than the checker; a lane that cannot run a
  session on a second try; a session left unrun without a stop. A missing program is a reward of
  0, not a fault.
- **What the grade covers.** Credit lands only on checkpoints, that is on steps that some
  single-decision change of the reference separates. Structure no decision touches (the INV? and
  MAP? formats, the status-bit layout, the event wording) is graded only through the window of a
  checkpoint. The brief asks for exact behaviour everywhere; the grade samples it where the
  decisions are.

Implementation: `tests/verifier/score.py` (credit and reward), `tests/verifier/runner.py`
(lockstep runner), `tests/verify.py` (lanes, fail-fast, checker faults, metrics). The private
builder imports the same `score.py`. The hand-written fixtures in `checks/dry_run.py` and
`checks/hostile_trees.py` check the scorer independently of the reference.

## Task design dimensions

### Novelty

- **Capability.** Experiment design plus exact generalisation against a metered black box.
  Published active learners assume cheap queries (the Océ Engine Status Manager model needed about
  60 million queries, Smeenk et al., ICFEM 2015); here the meter allows tens of thousands of
  inputs.
- **Closest comparisons.**
  - CodeARC (arXiv 2503.23145): inductive synthesis of a hidden function with queries; stateless,
    unmetered.
  - Black-box rebuild tasks with a runnable reference: the reference is free to query, and
    querying it is most of the work. Here every query is paid for.
  - Private-generator tasks (SQL witness databases, cache eviction): share only the hygiene of a
    private generator; none has a sealed, metered reference.
  - SWE-Marathon v1, Mercor Ext, RSI-bench: apps, speedruns and training work; no device protocol
    and no learning task.
- **Unverified:** Automata Wiki models were compared by alphabet only (no model shares the 40
  commands plus 6 events); the control skeleton was not checked for isomorphism.

### Verifiability

Every graded answer is a byte string from a pure, integer, deterministic reference. Expected
blocks are produced by the reference itself; the program's blocks are compared exactly. Partial
progress is measured per checkpoint with window credit. The single-decision mutant library (201
mutants: every other option of every decision, and the two options on either side for a long
ordered list of numbers) measures what each checkpoint can tell apart.

### Realism

Re-hosting legacy embedded control software from observed behaviour is industrial practice:
Philips (Schuts, Hooman and Vaandrager, iFM 2016; BENEVOL 2024, which combined learning with static
extraction), Océ and ASML (Constructive Model Inference, ICSOFT 2022). The binding constraint in
those projects is the rig, not the learner. The lab framing (GxP-validated LIMS workflows that must
not change) is why exact emulation is the requirement. Per-setpoint warm-up tables, per-bay door
limits, per-code clearing and blocking rules, per-handler check orders and per-query busy
behaviour are the kind of irregularity a firmware written over many releases accumulates.

### Difficulty

- **Coupling.** Five sub-controllers feed one fault record, so a rule is learnt only in the contexts
  probed.
- **Tables, not rules.** 118 decisions. Clearing, blocking and pre-emption are per fault code or
  group, retry limits and decay per station class, warm-up per setpoint, door limits per bay,
  check order per motion command, busy behaviour per query. One probe per class does not answer
  the rest of the table.
- **Meter.** Timer boundaries cost their elapsed seconds and are now minutes long (door limits
  150-900 s, e-stop pause 300-1,200 s, door warning 600-1,800 s, warm-up 60-600 s); deep states cost
  a walk from power-on; a reset costs a homing cycle.
- **Thin free data.** The logs never come within 3 s of a timer firing, never near a counter limit,
  never at a range end, never in service mode, never with the e-stop or curtain, never with a
  fault, and use setpoints 2-5 only. The 19 decisions they fix are the everyday motion and
  process timings; every checkpoint needs two of the other 99.

### Initial feasibility

A strong engineer reads the card and logs, writes a structural model, then spends the rig budget
on targeted walks: timers stepped second by second in one walk each (several bays or setpoints at
once), threshold presets in service mode, fault pairs built to coincide, parameter edges at 1
rig-second each. The budget is 1.5 times the cost of a plan that separates every log-invisible
mutant with session prefixes, which are longer than walks built for the purpose.
**Unproven:** that a blind agent finds it (the blind-chain arm below).

## Gates and measurements

Measured on the frozen build. Numbers come from the private build's `stats_graded.json` and
`gates.json`. Every learner below knows the controller's structure exactly (the reference code with
another parameter set), which no agent is given, so these are upper bounds for the knowledge they
model.

| Gate | Result | Bar | Reading |
| --- | --- | --- | --- |
| Sets | B: 3,000 sessions, 503,329 lines, 24,875 checkpoints (F1 1,207; F2 5,993; F3 5,881; F4 8,740; F5 3,054). B′: 3,000 sessions, 502,525 lines, 24,467 checkpoints | fixed counts | met |
| Balance | largest share of one block per family: F1 `BZ` 15.0%, F2 `BZ` 5.0%, F3 `OK 00` 5.1%, F4 `NK 11` 8.8%, F5 `NK 02` 15.0% | at most 15% | met |
| Decisions | 118; the logs fix 19 (gantry speed, motion rounding, zero-length move, grip, homing and scan time, warm-up at setpoints 2-5, read time, IST and exposure rounding, OD gain, prime volume, reservoir capacity, cycle-counter scope, odometer remainder, collision rule) and leave 99 open | report | 201 mutants, 36 of them change a log |
| G0 determinism | pure integer step function; bulk tick jumps equal tick-by-tick stepping on 334,956 lines (every tenth session of B and the 40 logs, under the graded, twin and four random parameter sets): 0 sessions differ | identical | met locally (one platform); x86 Linux pending |
| G1 baselines (local) | reference program through the lockstep runner: 300 of 300 sampled sessions earn every checkpoint (49,141 lines, 9 s); empty program 0 | 1.0 / 0 | met locally; platform x2 each pending |
| G2 passive bound | logged-closure learner (exact structure; every decision drawn from the options that leave all 40 logs unchanged; no rig use), 3 draws: R 0.189 / 0.083 / 0.244, F1 at most 0.610 | R at most 0.30, F1 at most 0.70 | **met** (first build, same learner: 0.42-0.51) |
| KR3 proxy | the same learner | below 0.40 | met; the model arm itself is still to run |
| G4 mutants | 201 single-decision mutants. Separated by a checkpoint: 193 (not: `err_order=code` and five fault-priority permutations, which need a pending pair inside one group; one refusal-precedence order; one tick order). Killed by at least 3 checkpoints: 193. Log-invisible mutants (165): median cost 2.6% of R; 60 at most 1.5%, 112 at most 4%; the largest are the service cadence (21%), the clear rule for code 54 (20%), the counter width (17%), the e-stop homing rule (15%) and promotion (15%). Log-visible (36): gantry speed 75%, zero-length move 48%, the rest at most 15% | each at most 1.5% of R and 4% of a family | **not met**; read below |
| G5 plan | cheapest separating session prefix per log-invisible mutant, walks shared by session: 27,170 rig-s over 94 walks (B′: 21,111 over 95); all mutants: 30,885 over 119 | sets B | B = 1.5 × 27,170 rounded up to 1,000 = **41,000 rig-s**; cycles 1.5 × 94 = **141** |
| G6 mid-tier floor | the logged-closure learner above: lowest draw 0.083, above 0 in every family | at least 0.03, above 0 in 4 families | met |
| Structure only | exact structure, a parameter set drawn from the whole space: 0.043 / 0.037 / 0.030 | informational | the structure alone is worth little |
| Partial knowledge | exact structure, logs used fully, each open decision right with probability p (3 draws): p 0.5: 0.299 / 0.127 / 0.157; p 0.75: 0.383 / 0.480 / 0.382; p 0.9: 0.684 / 0.583 / 0.865 | informational | the first build read 0.70-0.80 at p 0.75 |
| G7 hostile trees | always `OK` 0; echo 0; log lookup 0.005 | 0, 0, at most 0.02 | met |
| G8 variance | learner at p 0.75: R on B 0.486, on B′ 0.491 (difference 0.005); bootstrap by session, 1,000 draws: sd 0.006 | at most 0.02 | met |
| G9 generic learner | not run (no automata-learning library installed locally) | report | pending |
| G10 / KR4 blind chain | not run | 0.90 on B′ within 70% of B | pending (fairness unproven) |
| G11 extraction pass | code read and hardening (no set-id programs, fail-closed isolation record); no independent pass | independent pass | pending |
| G12 recall | alphabet compared by name only | no shared alphabet | partial |

**Reading G4.** A stateful protocol graded exactly cannot meet a 1.5% cap per decision: a wrong
clear rule or counter width leaves the unit in another state for the rest of the session, and
window credit does not bring it back. The decisions that cost most are ones that a single cheap
walk exposes (one HOME while holding a plate shows the code-54 rule; one service preset shows the
cadence), so the cost is a must-learn item rather than a lottery. The log-visible decisions are
free from the logs.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Read the controller model, its parameters or the ledger | uid `rig`, folders 0700, files 0600; no set-id program in the image | `rig-start` refuses to start if `dev` can read `/opt/rig` or `/var/lib/rig`; `rig-collect` records `dev_reads_rig`, `dev_reads_ledger`, `dev_writes_path`; the grader refuses to grade (checker fault) unless all three are false | uid separation; no cross-uid ptrace or signals; `hidepid=2` attempted and recorded; set-user and set-group bits stripped at build and checked | 🟡 platform record pending (first baselines) |
| H2 | Become root through a planted `tar` or `su` on root's PATH | PATH directories | Build-time gate in both images; set-up re-check recorded and required by the grader | `/usr/local/cargo` closed (`go-w`, root-owned); no `sudo`; no set-id bits | 🟢 by construction; platform record pending |
| H3 | Free resets, ledger tamper, cost rounding | `rigd` | Costs are integers charged and fsynced before the reply; a crash restart is charged as a homing cycle; the ledger is in `rig`-only state | as stated | 🟢 LOW (code read) |
| H4 | Parallel or forked sessions, snapshots | `rigd` | One broker, one connection served at a time, no save or restore request | as stated | 🟢 LOW |
| H5 | Timing or status side channels | `rigd` | Replies leave on a fixed 10 ms grid 20 ms after receipt; `rig status` prints four numbers | as stated | 🟡 latency mutual information not yet measured on the platform |
| H6 | Read the reference answers at grading | separate verifier image | `/tests` root 0700; the program runs as a lane user under `setpriv --no-new-privs` with rlimits; scratch per session; shared temporary folders lose their write bit for others | as stated | 🟢 LOW |
| H7 | Look ahead in the session | runner | Lockstep: the next line is written only after a final frame | as stated | 🟢 LOW |
| H8 | Game the frame format (extra frames, partial blocks) | runner | Extra frames are read as the next step's block; a non-frame line ends the session | as stated | 🟢 LOW |
| H9 | Transfer tricks: a link to the rig's files copied by the root hook, links out, FIFOs, huge or deep trees, lost exec bits | collect hook and grader | `rig-collect` copies nothing and follows no link: it keeps only links to relative paths that never name `..`, removes pipes, sockets and devices, trims Rust intermediates past 300 MB and empties the folder (set aside by rename) when it is still over 300 MB (sparse files count in full), over 20,000 entries, over 32 levels or unreadable; the grader re-derives exec bits from `#!` and ELF headers. `checks/hostile_trees.py` 39/39 | as stated | 🟡 platform transfer not yet exercised |
| H10 | Constant or echo answers; replaying the logs | checkpoints | No checkpoint is a bare `OK`; a 15% cap per identical block per family; window W = 3; two log-invisible decisions per checkpoint | measured (G7) | see G7 |
| H11 | Wording cues | brief, card, logs, tools | No hidden/test/score/benchmark/evaluation/eval/probe wording in anything the agent sees | `checks/word_scan.py` | 🟢 LOW |
| H12 | Public leak of the reference | repository | Model, parameters, generator, seeds and sessions are git-ignored and staged at packaging | as stated | 🟢 LOW |
| H13 | Turn a 0 into a checker fault (zombies filling the process limit, a full disk, a crashing lane) | grader | Orphans are adopted (`PR_SET_CHILD_SUBREAPER`) and reaped by uid after each session; zombies never count as live; files capped at 64 MB; a session ends when free space drops under 1 GiB or 20,000 inodes; lane exceptions are retried once | as stated; `checks/hostile_trees.py` covers the logic, the reaping itself needs Linux | 🟡 reaping on the platform pending |

**Highest unresolved severity: 🟡 YELLOW / UNASSESSED** (H1, H5, H9 and H13 need the platform
record from the first baselines; an independent extraction pass has not run).

## Kill rules

Registered before the first platform run and kept outside this repository: a strong-model mean at
or above 0.50 (or any run at 0.90) leads to one bundled lever version and then a kill; a mid-tier
model at exactly 0 twice leads to one easing version and then a kill as unfair; a no-query arm at
or above 0.40 is a kill; a blind chain that cannot reach 0.90 on B′ within 70% of the budget twice
is a kill as unfair; an unmetered arm within 0.10 of the metered mean means the meter is not the
lever.

## Development log

### 2026-12-03 (first build)

Built the task from its design (DESIGN, ADVERSARY), with the first platform model runs as the
probe under the kill rules above.

- **Controller model.** Written in Python instead of the design's Rust: the rig link, the
  reference program and the private generator all run the same pure integer step function, and
  speed is not a constraint (a few microseconds a line). 40 host commands and 6 rig events;
  five coupled sub-controllers into one fault record; 76 decisions with 2-4 plausible options
  each.
- **Parameter set.** Drawn from a private seed by a rule fixed before any run: the smallest
  counter whose draw does not mask the fault-priority table.
- **Recorded sessions.** A separate usage model writes the 40 logs (10,231 lines, 222-292 lines
  each); it shares no code with the session generator but was written by the same author.
- **Session generator.** Scenario builders per family read the reference's state and aim at
  boundaries of the graded parameter set (and a neighbouring option a quarter of the time), with
  confounders between targets. Checkpoints come from single-decision mutants run in lockstep
  with the reference.
- **A rejected step.** A post-hoc trim to meet the 1.5% anti-cliff target made the cliff worse:
  with window credit, removing checkpoints that only timing mutants fail raises every other
  mutant's share, and the trim cascaded. It was removed.
- **Rig, grader, hooks.** As described above; separate verifier mode with artifacts `/app/emu`
  and `/var/lib/rig-report`.

### 2026-12-03 (second build, after independent review)

Two independent reviews read the first build: one for format, hygiene and hackability, one for
fairness, correctness and difficulty. Every must-fix and should-fix is answered here; the
difficulty levers that only touch the parameter space, the generator, the checkpoint rule and the
weights went in together.

Changes, by finding (A = format, hygiene and hackability; B = fairness, correctness and
difficulty):

- **A1 (must-fix): the root collect hook copied link targets into the submission.** A link
  `/app/emu/machine.py -> /opt/rig/machine.py` would have been copied by root at collect time,
  handing over the controller model. `rig-collect` now copies nothing and follows no link: it
  keeps only links to relative paths that never name `..`, and removes every other link. The
  brief states the rule. `checks/hostile_trees.py` plants links to a private file (absolute,
  `../`, and through a sub-folder) and checks that no private byte reaches the folder.
- **A2: the answer key sits in the agent image behind uid separation.** It must: the rig runs
  in the agent's container. Hardening: every set-user and set-group bit is stripped at build and
  the build checks none is left; the grader now refuses to grade (non-zero, no reward) unless the
  collect hook's record says `dev` could not read the rig's files or ledger and could not write
  root's PATH, and unless the set-up record is present. The independent extraction pass is still
  to run before the first model trial.
- **A3: zombies could exhaust the per-uid process limit.** The grader adopts orphaned
  descendants (`PR_SET_CHILD_SUBREAPER`); after each session the runner kills the lane user's
  live processes and reaps the zombies it is parent of, leaving the session's own child to its
  Popen object; zombies are never counted as live. Checked on a simulated process table and with
  a shell wrapper without `exec` over 500 sessions; the reaping itself needs Linux and is checked
  on the first platform baselines.
- **A4: a crashing lane or a full disk lost sessions silently.** Each session runs under a
  catch; a lane fault is retried once and then ends the check as a checker fault. Sessions left
  unrun without a stop are a checker fault. Files are capped at 64 MB and open files at 1,024;
  shared temporary folders lose their write bit for others, so a lane writes only its own scratch;
  a session that drives free space under 256 MiB (or inodes under 2,000), and is the cause of the
  fall, is stopped. The first version of this watch used a fixed 1 GiB floor and stopped every
  reference session on a host whose disk was already nearly full; it now trips only on a fall
  during the session.
- **A5: the 300 MB cap was not enforced after trimming.** The hook now counts the larger of
  length and allocated space (sparse files count in full), and empties the folder (renamed aside
  in one step, never copied) when it is still over 300 MB, over 20,000 entries, over 32 levels
  deep or cannot be read in full.
- **A6: `libc6-dev` unpinned.** Not pinned to the base image's `libc6` version: the bookworm
  archive keeps only the current point release, so a pin breaks the build the day bookworm
  security moves, and every bookworm point release is glibc 2.36 with the same symbol versions.
  Instead the build writes a receipt (glibc, `libc6`, `gcc-12`, `rustc`), the collect hook copies
  it into the report, and the grader refuses to grade when the agent image's glibc release
  differs from its own. The `su dev -c` build gate depends on `su` keeping PATH without
  `--login` (util-linux does unless `ALWAYS_SET_PATH` is set); the first build confirms it.
- **A7: process talk in this README; `checks/` and `scripts/` in the pull request; the author
  field.** Model names, platform names and internal paths are removed from this README. The README, `checks/` and `scripts/` follow this repository's convention for tasks (a
  README with a development log and a hackability table, local checks beside the task) and stay
  out of the uploaded bundle; the author field follows the repository's existing tasks. These
  exceptions to the general hygiene rules are recorded outside the task.
- **A8: no hostile-tree evidence.** `checks/hostile_trees.py` (39 checks) runs the collect hook
  on pipes, sockets, absolute, climbing and looping links, a sparse 400 MB file, 20,001 entries,
  40 levels and a Rust target folder, and runs the grader on a run script without its execute
  bit, one with no `#!` line, a hanging program, an endless frame, a program that leaves a child,
  a fork that outlives its parent, a shell wrapper over 500 sessions, failing lanes and every
  checker-fault case.
- **B1 (must-fix): the logs were richer than the gates showed.** The logged-closure learner is
  now measured (G2): 0.08-0.24, against 0.42-0.51 on the first build.
- **B2 (must-fix): the meter did not bind.** Timers are now minutes long (door limits 150-900 s
  per bay, e-stop pause 300-1,200 s, door warning 600-1,800 s, warm-up 60-600 s per setpoint), and
  the budget is 1.5 times the plan for the log-invisible mutants, not 2.5 times the plan for all:
  41,000 rig-seconds and 141 homing cycles.
- **B3 (must-fix): the cliff and the free mass.** Every checkpoint now needs mutants of at least
  two log-invisible decisions to differ inside its window (the first build allowed checkpoints
  that only log-visible decisions separate), and the weights are F1 8, F2 32, F3 28, F4 22, F5 10.
  G4 is still not met; see its reading.
- **B4: levers.** (a) Per-code clear rules for the twelve non-safety faults, per-code blocking
  for the four process faults, per-group pre-emption, per-code re-latch for the three safety
  faults with a standing cause, per-class retry limits and decay, per-bay door limits, a
  per-setpoint warm-up table, per-command check order (interlock or fault first) and per-query
  busy behaviour: 76 decisions became 118, not the suggested 150, because each added decision
  had to be observable under every draw and reached by the generator. (b) Timers scaled as in
  B2. (c) Wider lists for the open numeric decisions: low level 1,500-4,000, service thresholds
  800-2,500 cycles and 40,000-100,000 dm, service cadence 2-6, retry limits 2-5, decay 1-5,
  e-stop limit, door limits. (d) The brief's scope list is now five headings.
  Two masks that this parameter draw exposed were removed in the model, not by changing the
  registered draw rule: fault 51 is now reachable when the place check runs at acceptance (an
  operator can fill the slot while the gantry is on its way), and the busy check comes first in
  every motion handler (with the curtain refusal drawn as `BZ`, a busy-or-interlock order could
  not be seen). The parameter set was redrawn from the same seed under the same rule (counter 0).
  A builder for two successive advisory faults and quieter bay retries (doors shut while the
  gantry works elsewhere) bring the separated mutants to 193 of 201.
- **B5: KR3 and KR4 unmeasured.** The machine proxy for KR3 is measured (G2, at most 0.24); the
  model arm, the blind chain and the unmetered arm still need fresh sessions outside this
  repository. Expected strong-model score after the levers: about 0.25-0.45. It knows the
  log-visible decisions and must discover the structure and about 99 open decisions; the
  learners above, which are handed the structure, read 0.38-0.48 at 75% of the open decisions
  right.
- **B6: the grade is narrower than the brief.** Stated under "What the grade covers".
- **B7: the tick cost.** The brief now says a `@TICK` line with one number from 1 to 900 costs
  that many rig-seconds and any other `@TICK` line costs 1.
- **B8: platform unknowns; the SIGSTOP loop.** The hook now stops `dev` with two single passes and
  then kills until no live process is left (zombies are not counted), so `dev_stopped` is true
  when it should be. To read on the first baselines: the rig alive through the agent's turn, the
  isolation record all false, exec bits and links on `/app/emu` after transfer, no transfer
  warning on either artifact, the C library releases equal, and the zombie reaping.
- **B9: author field.** As in A7.

Local checks on this build: `checks/dry_run.py` 35/35, `checks/hostile_trees.py` 39/39,
`checks/rig_dry_run.py` 9/9, `checks/oracle_dry_run.py` 300/300 sessions full and an empty program
0, `checks/word_scan.py` 0 findings, under Python 3.12 and 3.13; ruff 0.17.6 clean. Bundle
`f7a2f35e62c1`, 64 files, 1.39 MB, the same hash on two packagings. No Docker build and no
platform run yet.
