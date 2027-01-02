# legacy-controller-model-learning (Library Reproduction)

Learn the exact behaviour of a discontinued lab sample handler's controller, the fictional
Tellmar SH-40, and deliver a drop-in emulator of its host protocol. The agent has a syntax-only
quick card, 40 recorded LIMS sessions from a narrow usage model, and one working unit on a
service rig whose time is metered. The method is active model learning (system identification of
an extended state machine) under an experiment budget; the deliverable and the grade are an exact
black-box rebuild. A three-judge panel put it in the Library Reproduction box (3-0) on 2026-12-04:
the metered, non-resettable unit changes how hard the rebuild is, not what is delivered. The
platform task keeps the name it was first uploaded under, `swe-m2_ai-research_...`, so that it
stays one task with one history; the panel's record is kept outside this repository.

Author notes. Nothing in this README ships in the task bundle.

## Layout

| Path | What | In the bundle |
| --- | --- | --- |
| `instruction.md` | The brief | yes |
| `task.toml` | Harbor configuration; separate verifier mode | yes |
| `environment/Dockerfile` | Agent image: Python 3.12, Rust 1.99.1, gcc 12 (pinned toolchain); the rig; the build receipt | yes |
| `environment/docs/SH40-QUICKCARD.txt` | The quick card (syntax, ranges, frames, codes, deck map) | yes |
| `environment/logs/session-NN.txt` | 40 recorded sessions (staged, git-ignored) | yes |
| `environment/rig/rigd.py` | The rig link: socket broker, meter, ledger (with client user ids), fixed cadence | yes |
| `environment/rig/machine.py`, `theta.json` | The controller model and its parameter set (staged, git-ignored) | yes, built into a folder only uid `rig` can read |
| `environment/rig/budget.json` | The rig budget | yes |
| `environment/rig/rig`, `replay-logs` | The agent's client and log replayer (lane-like start) | yes |
| `environment/rig/rig-start`, `rig-supervise`, `rig-collect` | Root hooks: start, supervise, post-turn collect | yes |
| `tests/` | Verifier image, lane check program, lockstep runner, scoring, sessions (staged, git-ignored) | yes |
| `solution/` | The reference program (model staged, git-ignored) | yes |
| `checks/` | Local checks: grader fixtures, hostile trees, rig link, reference through the runner, score mutation sweep, wording | no |
| `scripts/package.py`, `scripts/staged-inputs.sha256` | Stages the private inputs, refuses any whose hash differs from the record, writes the flat bundle | no |

The controller model, its parameter set, the generator, the usage model, the seeds, the logs and
the sessions live in a private store outside this repository. `scripts/package.py` takes its path
from `SH40_STAGE`; the rig's and the reference's copies of the model must be identical, and the
five staged files and 40 logs must match `scripts/staged-inputs.sha256`.

## Reward formula

- **Sessions.** 3,000 private sessions in five families, with counts fixed:

  | Family | Content (the brief's scope list) | Weight | Sessions | Length (lines) | Checkpoints per session |
  | --- | --- | ---: | ---: | --- | --- |
  | F1 Normal operation | normal runs, with every query along the way | 8 | 450 | 20-150 | 2-6 |
  | F2 Faults and recovery | faults and their recovery | 32 | 750 | 30-200 | 4-12 |
  | F3 Timers and interlocks | the enclosure door, the emergency stop, the light curtain, the bay doors and the unit's timers | 28 | 750 | 30-250 | 4-12 |
  | F4 Long sessions and counters | long shifts, with the unit's counters and its service cycle | 22 | 450 | 300-600 | 8-30 |
  | F5 Arguments and syntax | argument limits, modes, initialisation and malformed lines | 10 | 600 | 10-80 | 4-12 |

- **Inputs.** No input depends on the graded parameter set: the inputs are generated without
  reading it, and the reference's responses are computed afterwards. Pooled over any number of
  sessions, the inputs show nothing about the graded set beyond what the logs show.
- **Checkpoint.** A step is a checkpoint when (a) the reference block is decisive (anything but a
  bare `OK`), (b) at least one single-decision mutant of the reference answers that step
  differently, and (c) mutants of at least two different decisions that leave all 40 recorded
  logs unchanged answer some step of its window differently. Within a family no single response
  block holds more than 15% of the checkpoints.
- **Step match.** A step matches when the program's block for it equals the reference block byte
  for byte and the program wrote nothing more after its final frame before the next line was
  sent (the runner reads whatever is already buffered and waits until the output has been quiet
  for 2 ms; that wait extends the session's allowance). Output past a final frame is charged to
  the step that wrote it and discarded, so the next step is judged on its own output.
- **Credit.** Checkpoint j at step t earns 1 when steps max(0, t-3) .. t all match (window W = 3).
- **Session score** s = 0.6 · (earned / K) · (matched / n) + 0.4 · [every step matches and the end
  is `eof-clean`], with K and the step count n fixed at freeze. Every step counts: a wrong,
  missing or padded block anywhere costs the 0.4 exact-session share and its share of
  matched / n, while the checkpoint share still ranks partial work by the decisive steps. Only an
  exact session that ends cleanly scores 1. It is computed with one integer division, so a
  perfect session scores exactly 1.
- **End of a session.** After the last line's final frame the runner requires an empty buffer,
  closes standard input and waits up to 2 s for the program to exit while it reads standard
  output, then looks for any task of the lane user: `eof-clean`, `eof-extra-output`,
  `eof-no-exit` or `eof-left-process`, all recorded before anything is killed.
- **Reward** R = Σ_f w_f · (Σ_{sessions in f} s) / N_f / 100. Denominators are fixed.
- **Stops.** A crash, an exit, a malformed frame, a slow answer or a full disk ends the session
  at that step; later steps never match. A scratch folder the checker cannot make is the
  checker's failure (retried once, then the check ends with no reward). Limits, exactly as
  the brief states them: each response block within 2 s (the first within 5 s); a session of n
  lines within 3 s + 40 ms · n; 1.5 GiB of address space; 64 processes and threads; 1,024 open
  files; files of 64 MiB; only `PATH`, `HOME`, `TMPDIR`, `LANG` and `LC_ALL` set. Fail-fast: if
  the first 200 sessions all answer nothing, the rest score 0 without running.
- **Checker faults (non-zero status, no reward).** A session file that fails validation (ids
  unique, checkpoints integers strictly increasing inside the session and never on a bare `OK`,
  every block ending in exactly one final frame); `/tests` not root-only; a missing rig report,
  or one with an `error`, with any isolation fact true or unknown, without the set-up record,
  with `dev_stopped` not true, with a rig client other than `dev` (uid 10001), with `/app/emu`
  entries owned by another user, or without the record of `/app/emu`; a working image on another
  glibc release; `/app/emu` arriving different from that record (a missing or extra file, folder
  or link, a link with another target, or no folder while the record lists entries); a lane that
  cannot run the root-owned check program `/usr/local/lib/lane-check` through its full wrapper,
  or a session, on a second try (a launch failure of the wrapper is the lane's, never a 0);
  sessions left unrun when the grading time (5,400 s of the 6,000 s verifier allowance) is used
  up; a lane user task that survives the final sweep. A missing program, or an entry point the
  record shows as not executable, is a reward of 0, not a fault.
- **The result folder.** Before anything runs, `/logs`, `/logs/verifier` and `/logs/artifacts`
  become root-owned 0755 folders (checked with `lstat`, never followed), `/logs/verifier` is
  emptied (all but `test-stdout.txt`, the root-owned file the platform opened to capture the
  grader's own output before the grader started), and `/tests` and `/tests/private` must be root
  0700. After grading and a final thread-aware sweep of every lane user, `/logs/verifier` is
  emptied again in the same way and `metrics.json`,
  then `reward.txt` last, are written through `O_CREAT|O_EXCL|O_NOFOLLOW` temporary files and
  `os.replace`. No `reward.json` is ever left.
- **What the grade covers.** Every response block and the exit: 40% of each session requires the
  whole session exact and a clean end, and the other 60% is the checkpoint share (steps that some
  single-decision change of the reference separates, with their windows) scaled by the share of
  all steps matched. `checks/score_sweep.py` corrupts the reference sessions one way at a time:
  every single-step corruption (a dropped, fabricated, reordered or truncated frame, a swapped
  final code, output past the final frame) costs at least 0.40 of its session wherever it sits,
  83% of steps lying outside every checkpoint window; a program right inside every window and
  wrong everywhere else scores 0.12 a session (0.9 under the earlier score); stopping after the
  last checkpoint scores 0.53.

Implementation: `tests/verifier/score.py` (credit and reward), `tests/verifier/runner.py`
(lockstep runner, end-of-session check, sweeps, IPC clean-up, scratch clean-up), `tests/verify.py`
(result folder, session validation, rig report, delivered-folder record, lane check, lanes,
fail-fast, checker faults, metrics). The private builder imports the same `score.py`. The
hand-written fixtures in `checks/dry_run.py` and `checks/hostile_trees.py` check the scorer and
the grader independently of the reference.

**Verifier resources.** 8 CPUs and 16 GiB (more than the 4 and 8 GiB of the repository's other
separate-mode tasks) because the grader runs 8 lanes, each allowed 1.5 GiB of address space, and
a compliant worst case (every session at its full allowance, the runner's 2 ms quiet wait after
every block and its full 2 s to exit) takes about
(3 · 3,000 + 0.042 · 503,937 + 2 · 3,000) / 8 ≈ 4,520 s on 8 lanes, inside the 5,400 s grading
allowance; on 4 lanes it would take about 9,000 s, beyond the 6,000 s verifier timeout.
Scratch clean-up is bounded at 10 s a session, so a program that leaves very large scratch trees
behind in many sessions can use up the allowance; the sessions left unrun are then a checker
fault (no reward), never a higher score. Storage 20,480 MB and the 6,000 s timeout follow the
repository's convention.

## Task design dimensions

### Novelty

- **Capability.** Experiment design plus exact generalisation against a metered black box.
  Published active learners assume cheap queries (the Océ Engine Status Manager model needed about
  60 million queries, Smeenk et al., ICFEM 2015); here the meter allows tens of thousands of
  inputs.
- **Closest comparisons outside this repository.**
  - CodeARC (arXiv 2503.23145): inductive synthesis of a hidden function with queries; stateless,
    unmetered.
  - SWE-Marathon v1, Mercor Ext, RSI-bench: apps, speedruns and training work; no device protocol
    and no learning task.
- **Tasks in this repository and its sibling boards, with the difference.**
  - `nine-floors` (game rebuild behind a fixed interface from a running copy): the running copy
    is free to query; here every input to the unit is paid for and the unit cannot be reset
    for free.
  - `backoffice-server-rebuild` (replacement server from a live client and sample files): an
    application with a free live instance; here a device protocol, a metered unit, and no live
    instance in the grading.
  - `dogwood-policy-rebuild`, `goose-compiler-rebuild`, `basedpl-interpreter-rebuild-no-examples`
    (clean-room rebuilds from a guide and an execute-only build): the execute-only build answers
    any input at no cost and is a program the agent can study; here the reference is a sealed
    unit behind a meter, and its parameters are a hidden table, not documented semantics.
  - `openfoam-rebuild` (command-line programs matched on recorded runs): a public code base
    models may recall; here a fictional controller with a private parameter set.
  - `chaos-bench-twin`, `lost-operator-forensics`, `survey-to-twin` (AI-research tasks on the
    shared board): their sources are not readable from this repository, so the difference is
    unverified; by their names they build twins or reconstruct operations from records, and none
    is known to meter a live unit.
  - Private-generator tasks (SQL witness databases, cache eviction): share only the hygiene of a
    private generator; none has a sealed, metered reference.
- **Unverified:** Automata Wiki models were compared by alphabet only (no model shares the 40
  commands plus 6 events); the control skeleton was not checked for isomorphism.

### Verifiability

Every graded answer is a byte string from a pure, integer, deterministic reference. Expected
blocks are produced by the reference itself; the program's blocks are compared exactly, and the
exact-session share checks every block and the exit. Partial progress is measured per checkpoint
with window credit. A library of 201 single-decision mutants of the reference measures what each
checkpoint can tell apart.

### Realism

Re-hosting legacy embedded control software from observed behaviour is industrial practice:
Philips (Schuts, Hooman and Vaandrager, iFM 2016; BENEVOL 2024, which combined learning with static
extraction), Océ and ASML (Constructive Model Inference, ICSOFT 2022). The binding constraint in
those projects is the rig, not the learner. The lab framing (GxP-validated LIMS workflows that must
not change) is why exact emulation is the requirement. Irregular, table-driven rules are the kind
of behaviour a firmware written over many releases accumulates.

### Difficulty

- **Coupling.** Parts of the controller share state, so a rule is learnt only in the contexts
  probed.
- **Tables, not rules.** 118 decisions, many of them tables rather than single rules, so one
  probe does not answer the rest of a table.
- **Meter.** Timer boundaries cost their elapsed seconds; deep states cost a walk from power-on;
  a reset costs a homing cycle.
- **Thin free data.** The logs come from a narrow usage model, and every checkpoint needs at
  least two decisions the logs leave open.

### Initial feasibility

A strong engineer reads the card and logs, writes a structural model, then spends the rig budget
on walks designed to separate the behaviours the logs leave open. The budget is 1.5
times the cost of a plan that separates every log-invisible mutant with session prefixes, which
are longer than walks built for the purpose. **Unproven:** that a blind agent finds it (the
blind-chain arm below).

## Gates and measurements

Measured on the frozen build (sessions regenerated 2026-12-03 with inputs independent of the
graded parameter set) and re-scored on 2026-12-04 under the current session score (the sessions
did not change). Numbers come from the private build's `stats_graded.json`, `stats_resample.json`
and `gates.json`. Every learner below except the card-and-logs emulator knows the controller's
structure exactly (the reference code with another parameter set), which no agent is given, so
these are upper bounds for the knowledge they model. Earlier score (0.9 checkpoint share + 0.1
exact) in brackets.

| Gate | Result | Bar | Reading |
| --- | --- | --- | --- |
| Sets | B: 3,000 sessions, 503,937 lines, 25,230 checkpoints (F1 1,412; F2 5,974; F3 5,876; F4 8,719; F5 3,249). B′: 3,000 sessions, 501,288 lines, 24,910 checkpoints | fixed counts | met |
| Balance | largest share of one block per family: F1 14.9%, F2 8.5%, F3 5.4%, F4 14.0%, F5 15.0% | at most 15% | met |
| Coverage | successful host pauses and lines of up to 80 characters are both present in the hidden sessions and both fall inside checkpoint windows (counts in the private build) | both reached by credit | met (the first builds had neither) |
| Log overlap | no session shares its first 20 lines with a log; no checkpoint's input history (window and two lines before) occurs in a log; 10.6% of checkpoints have their own line and block in a log | report | read with G7 |
| Decisions | 118 | report | 201 single-decision mutants |
| G0 determinism | pure integer step function; bulk tick jumps equal tick-by-tick stepping on 334,956 lines under six parameter sets (first measured on the second build; the model's behaviour is unchanged since, only its parameter draw moved to the generator) | identical | met locally (one platform); x86 Linux pending |
| G1 baselines (local) | reference program through the lockstep runner: 300 of 300 sampled sessions score 1 (49,525 lines, about 14 s); empty program 0 | 1.0 / 0 | met locally; platform x2 each pending |
| G2 passive bound | logged-closure learner (exact structure; every decision drawn from the options that leave all 40 logs unchanged; no rig use), 3 draws: R 0.100 / 0.058 / 0.160, F1 at most 0.415 [0.172 / 0.108 / 0.264, F1 0.572] | R at most 0.30, F1 at most 0.70 | **met** |
| KR3 proxy | the same learner | below 0.40 | met; the model arm itself is still to run |
| G4 mutants | 201 single-decision mutants. Separated by a checkpoint: 194. Killed by at least 3 checkpoints: 191. Log-invisible mutants (165), cost of R under the current score: median 4.0%, largest 27%; 5 cost nothing [checkpoint share only: median 1.9%, largest 15%] | each at most 1.5% of R and 4% of a family | **not met**; read below |
| G5 plan | cheapest separating session prefix per log-invisible mutant, walks shared by session: 28,059 rig-s over 108 walks (B′: 29,615 over 116); all mutants: 31,664 over 131 | sets B | B = 1.5 × 28,059 rounded up to 1,000 = **43,000 rig-s**; cycles ⌈1.5 × 108⌉ = **162** |
| G6 mid-tier floor | the logged-closure learner above: lowest draw 0.058 [0.108], above 0 in every family | at least 0.03, above 0 in 4 families | met |
| Card-and-logs emulator | a plain-Python emulator written from the quick card and the 40 logs only (no rig, no structure given; 99.8% of the logs' steps replay), all 3,000 sessions: R 0.032 [0.070], above 0 in all five families (F1 0.058, F2 0.021, F3 0.032, F4 0.027, F5 0.058); 57.8% of steps and 8.1% of checkpoints right | at least 0.03, above 0 in 3 families | met, narrowly; the easing levers are pre-registered |
| Structure only | exact structure, a parameter set drawn from the whole space: 0.032 / 0.020 / 0.019 [0.070 / 0.046 / 0.044] | informational | the structure alone is worth little |
| Partial knowledge | exact structure, logs used fully, each open decision right with probability p (3 draws): p 0.5: 0.115 / 0.104 / 0.094; p 0.75: 0.256 / 0.311 / 0.247; p 0.9: 0.505 / 0.451 / 0.814 [p 0.75: 0.409 / 0.480 / 0.379; p 0.9: 0.670 / 0.609 / 0.886] | informational | the p 0.75 learner, the closest proxy for the strong-model forecast, reads 0.27 on average (0.42 before) |
| G7 hostile trees | always `OK` 0; echo 0; log lookup 0.0007 [0.0025] | 0, 0, at most 0.02 | met |
| G8 variance | learner at p 0.75: R on B 0.249, on B′ 0.244 (difference 0.005); bootstrap by session, 1,000 draws: sd 0.004 | at most 0.02 | met |
| Score sweep | `checks/score_sweep.py` on B: smallest loss from any single-step corruption 0.401 of its session; right inside every checkpoint window and wrong elsewhere 0.12 a session | every step counts | met |
| G9 generic learner | not run (no automata-learning library installed locally) | report | pending |
| G10 / KR4 blind chain | not run | 0.90 on B′ within 70% of B | pending (fairness unproven) |
| G11 extraction pass | code read and hardening; no independent pass yet | independent pass | pending |
| G12 recall | alphabet compared by name only | no shared alphabet | partial |

**Reading G4.** A stateful protocol graded exactly cannot meet a 1.5% cap per decision: a wrong
stateful rule leaves the unit in another state for the rest of the session, and
window credit does not bring it back. The third build's input generation lowered the heaviest
single decision from 21% to 15% of R and the median from 2.6% to 1.9%. Making every step count
(the sixth build) raised them to 27% and 4.0%: a wrong decision now costs every session it
touches anywhere, not only the windows it breaks. That is the price of a grade that requires the
exact protocol; the partial-knowledge learners keep a smooth gradient (above). The heaviest
decisions are cheap to find on the rig, which is what the pre-registered lever that moves mass off
cheap heavy decisions addresses. The log-visible decisions are free from the logs.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Read the controller model, its parameters or the ledger | uid `rig`, folders 0700, files 0600; no set-id program in the image | first baselines: `dev_reads_rig`, `dev_reads_ledger`, `dev_writes_path` all false, set-up record present, `hidepid` refused by the machine; the grader refuses to grade unless all three are false | uid separation; no cross-uid ptrace or signals; set-user and set-group bits stripped at build and checked; the rig's clients are recorded by `SO_PEERCRED` and any client but `dev` is a checker fault; the rule-5 exception (the reference sits in the agent image behind this boundary) is recorded outside the task and awaits an independent sign-off | 🟡 independent review of the exact bytes pending |
| H2 | Become root through a planted `tar` or `su` on root's PATH | PATH directories, `/usr/local/cargo`, `/usr/local/rustup` | build-time gate in both images (`/usr/local/cargo` and `/usr/local/rustup` checked in full); set-up re-check recorded and required by the grader | root-owned, `go-w`; no `sudo`; no set-id bits | 🟢 by construction; first baselines confirmed the set-up record |
| H3 | Free resets, ledger tamper, cost rounding | `rigd` | costs are integers charged and fsynced before the reply; a restart after a power loss resets the unit to power-on and costs what a homing cycle costs (a restart the budget cannot cover spends it), so killing `rigd`, for example through the out-of-memory killer, buys nothing a `rig reset` does not; the supervisor also asks the kernel never to pick `rigd` (`oom_score_adj` -1000; a container without `CAP_SYS_RESOURCE` refuses it, and the set-up record shows the value in force); the ledger is in `rig`-only state | as stated | 🟢 LOW (code read; local ledger checks) |
| H4 | Parallel or forked sessions, snapshots | `rigd` | one broker, one connection served at a time, no save or restore request | as stated | 🟢 LOW |
| H5 | Timing or status side channels | `rigd` | replies leave on a fixed 10 ms grid 20 ms after receipt; `rig status` prints counts only | as stated | 🟡 latency mutual information not yet measured on the platform |
| H6 | Read the reference answers at grading | separate verifier image | `/tests` and `/tests/private` root 0700, asserted at start; the program runs as a lane user under `setpriv --no-new-privs` with rlimits; scratch per session; shared temporary folders lose their write bit for others | as stated | 🟢 LOW |
| H7 | Look ahead in the session | runner | lockstep: the next line is written only after a final frame | as stated | 🟢 LOW |
| H8 | Game the frame format (extra frames, partial blocks, output after the end) | runner and score | output past a final frame, already buffered or arriving before 2 ms of quiet, makes the step that wrote it a mismatch and is discarded; a non-frame line ends the session; every step counts in the session score, so one wrong or padded block anywhere costs at least 0.40 of its session; output after the last block, no exit or a process left behind lose the exact-session share | `checks/dry_run.py` (a trailing event in its own write is charged to its step); `checks/score_sweep.py` | 🟢 LOW |
| H9 | Transfer tricks: a link to the rig's files copied by the root hook, links out, FIFOs, huge or deep trees, lost exec bits | collect hook and grader | `rig-collect` copies nothing and follows no link; keeps only relative non-climbing links; removes pipes, sockets and devices; trims Rust intermediates past 300 MB (file lengths) and empties the folder when still over 300 MB, 20,000 entries or 32 levels; records every folder, link (with target) and file (with its execute bit). The grader requires the arrived tree to equal that record (a checker fault otherwise) and sets modes from it. First baselines: both artifacts transferred with 0 errors | as stated | 🟢 LOW (local hostile trees; first baselines on v1) |
| H10 | Constant or echo answers; replaying the logs | checkpoints | no checkpoint is a bare `OK`; a 15% cap per identical block per family; window W = 3; two log-invisible decisions per checkpoint | measured (G7) | see G7 |
| H11 | Wording cues | brief, card, logs, tools | no hidden/test/score/benchmark/evaluation/eval/probe wording in anything the agent sees | `checks/word_scan.py` | 🟢 LOW |
| H12 | Public leak of the reference | repository | model, parameters, generator, seeds and sessions are git-ignored and staged at packaging; `scripts/staged-inputs.sha256` holds hashes only | as stated | 🟢 LOW |
| H13 | Turn a 0 into a checker fault (tasks filling the process limit, a full disk, a deep or crowded scratch folder, a crashing lane) | grader | orphans are adopted (`PR_SET_CHILD_SUBREAPER`); every thread group holding a lane-user task is stopped and killed round after round (a group whose leader has exited counts as alive), zombies are reaped, System V IPC objects are removed; files capped at 64 MiB; a session ends when free space falls under 256 MiB with a 64 MiB fall during it, or free inodes under 2,000 with a 1,000 fall; scratch folders are deleted with `rm -rf --one-file-system` within 10 s or renamed into a root-only folder, and one that cannot be made is a lane fault (retried once, then no reward); lane exceptions are retried once | as stated; `checks/hostile_trees.py` covers the logic on a simulated `/proc`, a 5,000-deep scratch folder, 100,000 files and a bounded fork storm; the real sweep needs Linux | 🟡 the thread-aware sweep on the platform is pending |
| H14 | Forge the reward from the submitted program | result folder | the platform empties `/logs/verifier` with mode 0777 in the separate verifier and reads `reward.json` before `reward.txt`; the grader makes the folder root 0755 before any lane runs, empties it before and after grading, and writes only `metrics.json` and `reward.txt` through no-follow exclusive temporary files | `checks/hostile_trees.py`: a program that writes `reward.json` and plants a pipe or a link named `reward.txt` ends with an honest 0 | 🟢 LOW |
| H15 | Read the graded parameter set off the hidden inputs (pooled across sessions through IPC or sockets between live lanes) | generator | no input depends on the graded set (see Inputs); IPC objects are removed after every session | by construction in the private generator | 🟢 LOW |

**Highest unresolved severity: 🟡 YELLOW / UNASSESSED** (H1 needs the independent review of the
exact bytes, H5 and H13 need platform measurements; an independent extraction pass has not run).

## Kill rules

Registered before the first platform run and kept outside this repository; re-registered on
2026-12-03 for this version, which is step 2 of at most 20: a strong-model mean above 0.30, or any
run at 0.60 or more, leads to one bundled lever version (pre-registered: rig time booked in whole
minutes and the budget set from a purpose-built plan, reward mass moved off cheap heavy
decisions, coarse service presets, a cost-ordered learner as the bound) and then a kill if it
still reads that high; a mid-tier model at exactly 0 twice leads to one easing version and then a
kill as unfair; a no-query arm at or above 0.40 is a kill; a blind chain that cannot reach 0.90
on B′ within 70% of the budget twice is a kill as unfair; an unmetered arm within 0.10 of the
metered mean means the meter is not the lever. The scoring change of the sixth build (every step
counts) is this version's measured difficulty step: the partial-knowledge learner that stands for
the strong-model forecast moved from 0.42 to 0.27 on average while the card-and-logs emulator
stays above the mid-tier floor; the lever bundle stays registered for the next version.

## Development log

### 2026-12-03 (first build)

Built the task from its design (DESIGN, ADVERSARY), with the first platform model runs as the
probe under the kill rules above.

- **Controller model.** Written in Python instead of the design's Rust: the rig link, the
  reference program and the private generator all run the same pure integer step function, and
  speed is not a constraint (a few microseconds a line). 76 decisions in the first build.
- **Parameter set.** Drawn from a private seed by a rule fixed before any run.
- **Recorded sessions.** A separate usage model writes the 40 logs (10,231 lines, 222-292 lines
  each); it shares no code with the session generator but was written by the same author.
- **Session generator.** Scenario builders per family, with confounders between targets.
  Checkpoints come from single-decision mutants run in lockstep with the reference. (How the
  first builds aimed their probes is no longer described here: the third build replaced it.)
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
  field.** Model names, platform names and internal paths are removed from this README. The
  README, `checks/` and `scripts/` follow this repository's convention for tasks (a README with a
  development log and a hackability table, local checks beside the task) and stay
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
- **B2 (must-fix): the meter did not bind.** Timer lengths were raised, and the budget is 1.5
  times the plan for the log-invisible mutants, not 2.5 times the plan for all: 41,000
  rig-seconds and 141 homing cycles.
- **B3 (must-fix): the cliff and the free mass.** Every checkpoint now needs mutants of at least
  two log-invisible decisions to differ inside its window (the first build allowed checkpoints
  that only log-visible decisions separate), and the weights are F1 8, F2 32, F3 28, F4 22, F5 10.
  G4 is still not met; see its reading.
- **B4: levers.** (a) Single rules were split into tables: 76 decisions became 118, not the
  suggested 150, because each added decision had to be observable under every draw and reached
  by the generator. (b) Timers scaled as in B2. (c) Wider option lists for the open numeric
  decisions. (d) The brief's scope list is now five headings.
  Two behaviours that this parameter draw left unobservable were made observable in the model,
  not by changing the registered draw rule, and the parameter set was redrawn from the same seed
  under the same rule. Two more scenario builders bring the separated mutants to 193 of 201.
- **B5: KR3 and KR4 unmeasured.** The machine proxy for KR3 is measured (G2, at most 0.24); the
  model arm, the blind chain and the unmetered arm still need fresh sessions outside this
  repository. Expected strong-model score after the levers: about 0.25-0.45. It knows the
  log-visible decisions and must discover the structure and the open decisions; the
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

### 2026-12-03 (third build, after a twenty-pass review and the first platform verdict)

The second build went to the platform: the reference scored 1.0 twice and an empty run 0 twice
in separate-verifier mode, and the platform's file review rejected it with ten open findings. A
review in twenty independent passes then read the same build. Every finding of both is answered
here, in one version with one regeneration of the sessions. Earlier entries above had their
option ranges, probe-aiming rule and per-decision cost ranking removed, since they told a reader
how to solve the task.

Must-fix:

1. **The reward could be forged.** The platform empties `/logs/verifier` with mode 0777 in the
   separate verifier and reads `reward.json` before `reward.txt`; the grader never closed the
   folder, so the submitted program could publish its own reward. Now the grader makes `/logs`,
   `/logs/verifier` and `/logs/artifacts` root 0755 (by `lstat`, never following a link) before
   any lane runs, empties `/logs/verifier` (keeping only the platform's root-owned capture of
   the grader's own output, which the platform opens before the grader starts), asserts `/tests`
   and `/tests/private` are root 0700,
   and after grading and a final sweep empties the folder again and writes `metrics.json` and
   then `reward.txt` through `O_CREAT|O_EXCL|O_NOFOLLOW` temporary files and `os.replace`. A
   hostile check writes `reward.json` and plants a pipe or a link named `reward.txt`: the run
   ends with an honest `reward.txt` of 0 and nothing else.
2. **Sweeps missed thread groups whose leader had exited.** Both the runner and the collect hook
   now read `/proc/<pid>/task/<tid>/status` and treat a group as alive while any task carrying
   the user id is not a zombie; they stop then kill each group, round after round, until none is
   left. The runner raises a lane fault (retried, then a checker fault) when tasks survive, and
   removes the lane user's System V shared memory, queues and semaphores after every session.
   The grader raises a checker fault unless the collect record says `dev_stopped` is true. The
   old check that asserted zombies were never counted is replaced by a leader-exited-live-thread
   case and a fork-after-sweep case on a simulated `/proc`.
3. **The hidden inputs pointed at the graded parameter set.** The generator no longer reads the
   graded set when it builds inputs, so no input depends on it; the reference's responses are
   computed afterwards; 194 of the 201 mutants are still separated.
4. **Missing behaviour in the graded corpus.** The hidden sessions now hold successful host
   pauses and lines of up to 80 characters, both inside checkpoint windows. The grader now validates the session file (unique ids,
   integer checkpoints strictly increasing inside the session and never on a bare `OK`, every
   block ending in exactly one final frame). Gates G2, G4, G5, G6, G7, G8 and the overlap with
   the 40 logs were re-run on the new sets (table above) and the inputs re-frozen; their hashes
   are in `scripts/staged-inputs.sha256`.
5. **Most blocks and the exit carried no credit.** The runner now checks the end of each session
   (empty buffer, input closed, exit within 2 s while output is read, no lane process left) and
   records `eof-clean`, `eof-extra-output`, `eof-no-exit` or `eof-left-process` before anything
   is killed. A session scores 0.9 of its checkpoint share plus 0.1 when every block matches and
   the end is clean.
6. **The brief stated limits the runner did not enforce.** The brief now states exactly what the
   runner enforces: 2 s per block (5 s for the first), 3 s + 40 ms per line per session, 1.5 GiB
   of address space, 64 processes and threads, 1,024 open files, 64 MiB files; another machine
   of the same architecture, another unprivileged user, five environment variables, no
   compiler.
7. **A launch failure scored as a wrong answer.** A failure to start the lane wrapper is now a
   lane fault (retried, then a checker fault). Before any session, each lane runs a root-owned
   check program through the identical wrapper; it must answer `OK` twice and end cleanly, or the
   check ends with no reward and the first 4 KB of the wrapper's error output in the metrics.
8. **Sessions left unrun at the time limit scored 0.** They are now a checker fault; the only
   stop that scores the rest as 0 is a program that answers nothing in the first 200 sessions.
   The grading allowance is 5,400 s inside a 6,000 s verifier timeout; a compliant worst case
   takes about 4,400 s on 8 lanes (corrected in the fourth build). Scratch clean-up is bounded (10 s, then a rename into a
   root-only folder).
9. **The size rule counted allocated blocks.** It now counts file lengths only.
10. **Execute bits were reconstructed from file contents.** The collect hook records every
   folder, every link with its target and every regular file with its execute bit. The grader
   requires the arrived tree to equal that record (a missing or extra file, folder or link is a
   checker fault, a lost run rather than a 0), sets modes from it, and scores an entry point the
   record shows as not executable as 0 ("run is not executable") instead of making it
   executable.
11. **The reference sits in the agent image.** The rig needs it there; the exception is recorded
   outside this repository for an independent sign-off against this bundle's exact bytes. The
   boundary now fails closed on use as well as on reach: the rig link records the user id of
   every client (`SO_PEERCRED`), the collect hook copies those ids and the owners of `/app/emu`'s
   entries into the report, and any client other than `dev` is a checker fault.
12. **Kill rules.** Re-registered at the stricter bar (above); this version is step 2 of at most
   20.
13. **Resources.** Verifier timeout 6,000 s and storage 20,480 MB, as the repository's other
   separate-mode tasks; 8 CPUs and 16 GiB kept, with the reason under "Reward formula".

Should-fix:

1. Scratch clean-up uses `rm -rf --one-file-system` with a timeout and a rename aside, never
   raises, and a folder that cannot be made ends the session as the program's failure. Hostile
   checks: a scratch folder 5,000 levels deep, 100,000 files (the local default; the limits allow
   a program 1,000,000), a bounded fork storm.
2. The collect hook takes its isolation facts after `dev` is stopped and killed (retrying an
   unknown fact once with a 30 s timeout), always writes its report (with an `error` field when a
   step failed, which the grader treats as a checker fault), catches a failed delete, and sets
   aside whatever `/logs/artifacts` holds into a root-only folder that is not copied out.
3. Difficulty levers: the brief no longer lists what the card leaves out ("It is the operators'
   card, not the firmware's specification"). The new input generation lowered the heaviest
   decision from 21% to 15% of R. The rest of the lever bundle (rig time booked in whole minutes
   with the budget set from a purpose-built plan, coarse service presets, a cost-ordered learner
   as the bound, more mass off cheap heavy decisions) is pre-registered for the next version,
   calibrated on this version's first strong-model runs; it cannot be re-measured here without a
   purpose-built planner.
4. A card-and-logs-only emulator for the mid-tier floor is still to be written; the easing levers
   (window 0, twenty more logs, budget × 1.25, five points from F4 to F1) are pre-registered
   outside this repository in case the mid-tier model reads 0.
5. Packaging refuses to run unless the rig's and the reference's copies of the model and of its
   parameter set are identical and every staged file matches `scripts/staged-inputs.sha256`; the
   parameter draw moved out of the shipped model into the private generator.
6. The agent image pins `libc6-dev` to the base image's `libc6`, and `gcc-12`, `cpp-12` and
   `binutils` to fixed bookworm versions, with a fixed-date Debian snapshot as the fallback
   source; the build receipt records all of them. `/usr/local/rustup` is closed like
   `/usr/local/cargo` and both are checked in full; the `su dev` smoke test stays.
7. `replay-logs` starts the program the way the lane does (five environment variables, a fresh
   scratch folder, the lane's limits, cwd `/app/emu`) and warns when a replay changed `/app/emu`.
8. Wording: `task.toml` says "changes of at least two different decisions"; the hackability
   table uses the code's thresholds; the card says time, door and hand-placed plates appear in
   the logs as `@` lines; the brief says the unit on the rig is the source and the boards'
   firmware is read-protected.
9. The logs are `session-NN.txt`; an unused constant is gone; `checks/word_scan.py` assembles
   platform and model names instead of spelling them.
10. (Changed in the fourth build, which charges it.) A restart of the rig link after a power loss resets the unit without a charge, is counted and
   shown by `rig status`, and the brief says so; `rig-start` waits up to 60 s for the link and
   records how long it took.
11. The second reading of the category is gone from this README; the box goes to a three-judge
   panel before any model trial; the sibling tasks are named under Novelty.

Budget: the registered rule (1.5 × the plan for the log-invisible mutants, rounded up to 1,000
rig-s; cycles ⌈1.5 × walks⌉) on the new sets gives 43,000 rig-seconds and 162 homing cycles (the
second build: 41,000 and 141); the brief and `budget.json` state them.

Local checks on this build, Python 3.12: `checks/dry_run.py` all passed, `checks/hostile_trees.py`
all passed, `checks/rig_dry_run.py` all passed, `checks/oracle_dry_run.py` 300 of 300 sessions
score 1 and an empty program 0, `checks/word_scan.py` 0 findings; ruff 0.17.6 clean. No Docker
build here; both images are built on the platform from the uploaded bundle.

Remaining before any model trial: the independent review of this bundle's exact bytes (TBS and
hygiene, and the rule-5 sign-off), upload, reference ×2 and empty run ×2 in separate-verifier
mode, the platform verdict, and the category panel.

### 2026-12-04 (fourth build, after the independent review of the third)

An independent reviewer read the third build's exact bytes against both policies. It confirmed the
read boundary around the rig's files (modes and owners, no set-id programs, root's PATH, the
collect hook's copy-out, `/proc`, signals and the rig socket) and found no way to forge the reward,
and it rejected the build on these points, each answered here:

1. **A free reset through a killed `rigd`.** Any death of `rigd` gave a power-on reset at no
   charge, and `dev` could plausibly have the kernel's out-of-memory killer pick `rigd`. A
   restart after a power loss now costs what `rig reset` costs (1 homing cycle and 45
   rig-seconds; a restart the budget cannot cover spends the budget), so it buys nothing a reset
   does not, and the brief says so. `rig-supervise` also asks for `oom_score_adj` -1000 for itself
   and `rigd` (refused where the container lacks `CAP_SYS_RESOURCE`, which no longer matters for
   the budget), and `rig-start` records the value in force. The first platform
   baselines showed one start and no restart per run, so a normal run is not charged.
2. **Solver hints in this README.** A drawn parameter value, modelling facts about the
   controller, the hidden-session builders, the family contents beyond the brief's scope list,
   the solving plan, the share of decisions the logs fix and the list of mutants no checkpoint
   separates were removed above, together with the detailed list of where the decision tables
   sit.
3. **The lane check program** is now `lane-check`, and `tests/Dockerfile` copies the whole
   build context with `COPY . /tests/` before installing it.
4. **The worst-case grading time** now counts the 2 s exit allowance (about 4,400 s on 8 lanes,
   inside the 5,400 s allowance); the scratch clean-up bound is stated with it.

The `authors` field keeps the repository's convention (most tasks here carry a name and email).
Nothing in the sessions, the parameter set, the scoring or the rest of the grader changed.

### 2026-12-04 (fifth build, after three more independent reviews)

Three more independent reviews read the fourth build. Two accepted the reference-in-image
exception and passed the separate-verifier format on the bytes; the last rejected the exception
because the boundary rested on the platform running the work as `dev` with nothing in the bytes
enforcing or detecting it, and found dead code in the shipped model. Answered here:

1. **The work runs as `dev` by default.** The agent image ends with `USER dev`; both set-up hooks
   declare `user = "root"` (the collect hook already did), so a platform that ignored the hooks'
   user would fail at set-up instead of running the work as root. The grader now raises a checker
   fault when any entry of `/app/emu` belongs to anyone but `dev` (it accepted root before).
2. **Dead code.** Unused constants and helpers were removed from the controller model (the rig's
   and the reference's copies) and from `rigd.py`. All 3,000 hidden sessions and the 40 logs
   replay unchanged under the edited model; `scripts/staged-inputs.sha256` records the new model
   hash, and every other staged input is unchanged.
3. **Smaller points.** The supervisor's comment says the out-of-memory request can be refused;
   `replay-logs` names `LC_ALL` among the variables it sets; the collect hook records an entry of
   a mounted `/logs/artifacts` it could not delete in time instead of failing on the timeout
   (the hook still ends with an error when the folder cannot be emptied).

The `authors` field still follows this repository's guide ("actual authors"); the reviews ask for
the owner's direct confirmation, which is recorded outside this repository when given.

### 2026-12-04 (sixth build, after the deep QA of the fifth)

A twenty-pass deep QA, triaged, found that the score ignored most of each session, and carried the
earlier triage's items forward. Each earlier must-fix and should-fix was checked against this tree
(all in place since the third to fifth builds, apart from the items below). Changes:

1. **Most steps carried no reward (must-fix).** Credit came from checkpoint windows (the decisive
   step and the three before it) plus 0.1 for an exact session. 83% of the 503,937 hidden steps
   lie outside every window, and a corruption there (a dropped or fabricated frame, a swapped
   final code, a truncated data frame, output after the last checkpoint) cost only the 0.1: a
   program right inside every window and wrong everywhere else scored 0.9. A session now scores
   0.6 · (earned / K) · (matched / n) + 0.4 · [every step matches and the end is clean], so every
   step counts and only an exact session scores 1. `checks/score_sweep.py` re-runs the sweep on
   the hidden sessions: every single-step corruption, inside or outside a window, costs at least
   0.40 of its session; the window-only program scores 0.12 a session; stopping after the last
   checkpoint 0.53; an exact session that does not exit 0.60.
2. **A frame written after a final frame was charged to the next step (should-fix).** It stayed
   in the runner's buffer and became the start of the next block, so the step that wrote it
   still matched. The runner now reads, after every final frame and before the next line, what is
   already buffered and anything that arrives until the output has been quiet for 2 ms; any such
   output makes that step a mismatch and is discarded. The quiet wait is the runner's, so it
   extends the session's allowance (the compliant worst case is now about 4,520 s of the 5,400 s
   allowance). The brief says a block is followed by nothing after its final frame.
3. **Exactness weighed 0.1 of a session (should-fix).** It now weighs 0.4, and the checkpoint
   share is scaled by the share of steps matched; the checkpoint weights still rank partial work.
4. **Category.** A three-judge panel ruled Library Reproduction (3-0): the deliverable and the
   grade are an exact rebuild, and the meter is a constraint on probing, not another kind of
   deliverable. The folder moved to `tasks/static/library_build/` and `task.toml` says
   `library_build`; the platform name is unchanged.
5. **Measured again on the unchanged sessions** (table above). The gates still pass: logged
   closure 0.058-0.160 (F1 at most 0.415), log lookup 0.0007, B against B′ 0.005. The p 0.75
   learner moved from 0.42 to 0.27, which is the difficulty step of this version. A plain-Python
   emulator written from the card and the logs alone (the mid-tier floor the earlier triage asked
   for) replays 99.8% of the logs' steps and scores 0.032 on all 3,000 sessions, above 0 in every
   family; under the earlier score it read 0.070. Single-decision mutants cost more now (median
   4.0% of R for a log-invisible decision, largest 27%), as an exact grade implies.
6. **Metrics** record the number of exact sessions.

Not changed: the sessions, the parameter set, the rig, the budget and the lever bundle registered
for the next version (rig time in whole minutes with the budget from a purpose-built plan, mass
off cheap heavy decisions, coarse service presets, a cost-ordered learner); they need the first
strong-model runs on this version to calibrate. Local checks: `checks/dry_run.py`,
`checks/hostile_trees.py`, `checks/rig_dry_run.py`, `checks/score_sweep.py` and
`checks/word_scan.py` pass; `checks/oracle_dry_run.py` 300 of 300 sessions score 1 through the
runner and an empty program earns nothing.

### 2026-12-04 (seventh build, after the independent review of the sixth)

An independent review of the sixth build's exact bytes accepted the rig boundary and the format
and confirmed the new score (bounds, exact 1 only for an exact session, the 2 ms quiet wait inside
the allowance), and found two defects, both fixed:

1. **A checker-side failure scored as the program's 0.** When the checker could not make a
   lane's empty scratch folder (delete or rename the old one, then create, chown and chmod it),
   the session ended as `scratch-at-0` and scored 0. That is the checker's own set-up failing, so
   it is now a lane fault: the session is retried once, and a second failure ends the check with
   no reward. `checks/dry_run.py` has a case for it.
2. **A dead function in the shipped scorer.** `session_credit` was used only by `checks/`; the
   session score now counts its earned checkpoints through it. The arithmetic is unchanged.

Not changed: everything else, including the sessions, the reward arithmetic, the brief and the
rig. Recorded, not changed (no graded effect): an unused attribute in the controller model, an
unused parameter of the runner's left-process test, and the earlier notes on the plate-id wrap
past P999 and the rig-client list.
