# legacy-controller-model-learning (AI Research)

Learn the exact behaviour of a discontinued lab sample handler's controller, the fictional
Tellmar SH-40, and deliver a drop-in emulator of its host protocol. The agent has a syntax-only
quick card, 40 recorded LIMS sessions from a narrow usage model, and one working unit on a
service rig whose time is metered. The task is active model learning (system identification of an
extended state machine) under an experiment budget. A second reading is App Cloning of a device
protocol.

Author-only notes. Nothing in this README ships in the task bundle.

## Layout

| Path | What | In the bundle |
| --- | --- | --- |
| `instruction.md` | The brief | yes |
| `task.toml` | Harbor configuration; separate verifier mode | yes |
| `environment/Dockerfile` | Agent image: Python 3.12, Rust 1.99.1, gcc 12; the rig | yes |
| `environment/docs/SH40-QUICKCARD.txt` | The quick card (syntax, ranges, frames, codes, deck map) | yes |
| `environment/logs/` | 40 recorded sessions (staged, git-ignored) | yes |
| `environment/rig/rigd.py` | The rig link: socket broker, meter, ledger, fixed cadence | yes |
| `environment/rig/machine.py`, `theta.json` | The controller model and its parameter set (staged, git-ignored) | yes, built into a folder only uid `rig` can read |
| `environment/rig/rig`, `replay-logs` | The agent's client and log replayer | yes |
| `environment/rig/rig-start`, `rig-supervise`, `rig-collect` | Root hooks: start, supervise, post-turn collect | yes |
| `tests/` | Verifier image, lockstep runner, scoring, sessions (staged, git-ignored) | yes |
| `solution/` | The reference program (model staged, git-ignored) | yes |
| `scripts/package.py` | Stages the private inputs and writes the flat bundle | no |

The controller model, its parameter set, the generator, the usage model, the seeds, the logs and
the sessions live in a private store outside this repository. `scripts/package.py` takes its path
from `SH40_STAGE`.

## Reward formula

- **Sessions.** 3,000 private sessions in five families, with counts fixed now:

  | Family | Content | Weight | Sessions | Length (lines) | Checkpoints per session |
  | --- | --- | ---: | ---: | --- | --- |
  | F1 Normal operation | start-up, loading, incubation, reading, dispensing, unloading; status, inventory, counters, readings | 15 | 450 | 20-150 | 3-8 |
  | F2 Faults and recovery | coincident faults, latch and pending record, promotion, clear and acknowledge rules, re-latch, retry exhaustion and decay, collisions, crashes | 25 | 750 | 30-200 | 4-12 |
  | F3 Timers and interlocks | expiry on the boundary tick, door or e-stop at expiry and ±1, door-abort and e-stop-pause thresholds ±1, warm-up and re-warm, reader timing, door warning, several events on one tick, minute rounding | 25 | 750 | 30-250 | 4-12 |
  | F4 Long sessions and counters | cycle counter wrap or saturation, odometer remainder, service threshold and refusal cadence, exposure accumulated over runs, reagent level | 20 | 450 | 300-600 | 10-30 |
  | F5 Arguments and syntax | range ends ±1, precedence of refusals, malformed lines, every command in every mode and before INIT | 15 | 600 | 10-80 | 5-15 |

- **Checkpoint.** A step is a checkpoint when the reference block is decisive (anything but a bare
  `OK`) and at least one single-decision mutant of the reference answers it differently. At most a
  quarter of a session's checkpoints may be ones that only the basic motion-timing decisions
  separate. Within a family no single response block holds more than 15% of the checkpoints.
- **Credit.** Checkpoint j at step t earns 1 when the program's blocks for steps max(0, t-3) .. t
  all equal the reference blocks byte for byte (window W = 3).
- **Session score** s = earned / K, with K fixed at freeze.
- **Reward** R = Σ_f w_f · (Σ_{sessions in f} s) / N_f / 100. Denominators are fixed: a session
  that never ran scores 0.
- **Stops.** A crash, an exit, a malformed frame or a slow answer ends the session at that step;
  later steps never match. Allowances: 2 s per response, 3 s plus 40 ms per line per session
  (the brief states 20 ms average, 1 s maximum, start under 2 s). Fail-fast: if the first 200
  sessions all answer nothing, the rest score 0 without running. Sessions not started after
  4,800 s of grading score 0.
- **Evaluation errors.** A missing or inconsistent session file ends the grader with a non-zero
  status and no reward. A missing program is a reward of 0.

Implementation: `tests/verifier/score.py` (credit and reward), `tests/verifier/runner.py`
(lockstep runner), `tests/verify.py` (lanes, fail-fast, metrics). The private builder imports the
same `score.py`, so checkpoint selection and grading cannot drift apart.

## Task design dimensions

### Novelty

- **Capability.** Experiment design plus exact generalisation against a metered black box. Published
  active learners assume cheap queries (the Océ Engine Status Manager model needed about 60
  million queries, Smeenk et al., ICFEM 2015); here the meter allows tens of thousands of inputs.
- **Closest comparisons.**
  - CodeARC (arXiv 2503.23145): inductive synthesis of a hidden function with queries; stateless,
    unmetered.
  - Our Dogwood, BasedPL, Goose and back-office rebuilds: an unmetered runnable reference.
    The trajectory analysis showed the free oracle is the engine of Opus's score there.
  - Our SQL witness databases and CDN eviction tasks share only the private-generator hygiene;
    neither has a sealed, metered reference.
  - SWE-Marathon v1, Mercor Ext, RSI-bench: apps, speedruns and training work; no device protocol
    and no learning task.
- **Unverified:** Automata Wiki models were compared by alphabet only (no model shares the 40
  commands plus 6 events); the control skeleton was not checked for isomorphism.

### Verifiability

Every graded answer is a byte string from a pure, integer, deterministic reference. Expected
blocks are produced by the reference itself; the program's blocks are compared exactly. Partial
progress is measured per checkpoint with window credit. The single-decision mutant library (114
mutants: every alternative option of every decision) measures what each checkpoint can tell
apart.

### Realism

Re-hosting legacy embedded control software from observed behaviour is industrial practice:
Philips (Schuts, Hooman and Vaandrager, iFM 2016; BENEVOL 2024, which combined learning with static
extraction), Océ and ASML (Constructive Model Inference, ICSOFT 2022). The binding constraint in
those projects is the rig, not the learner. The lab framing (GxP-validated LIMS workflows that must
not change) is why exact emulation is the requirement.

### Difficulty

- **Coupling.** Five sub-controllers feed one fault record, so a rule is learnt only in the contexts
  probed.
- **Meter.** Timer boundaries cost their elapsed seconds; deep states cost a walk from power-on;
  a reset costs a homing cycle.
- **Thin free data.** The logs never come within 3 s of a timer firing, never near a counter limit,
  never at a range end, never in service mode, never with the e-stop or curtain, never with a fault.
- **Near-miss credit.** F2 and F3 hold 50% of the weight; with F4's thresholds and F5's range ends,
  most of the reward sits on exact decisions of the coupled core.

### Initial feasibility

A strong engineer reads the card and logs, writes a structural model, then spends the rig budget
on targeted walks: timer boundaries by binary search, threshold presets in service mode, fault pairs
built to coincide, parameter edges at 1 rig-second each. The budget is set at 2.5 times the cost of
an omniscient plan that separates every mutant, so the information is reachable on the budget.
**Unproven:** that a blind agent finds it (the blind-chain arm below).

## Gates and measurements

Measured on the frozen build. Numbers come from the private build's `stats_graded.json`.

| Gate | Result | Bar | Reading |
| --- | --- | --- | --- |
| Sets | B: 3,000 sessions, 496,682 lines, 27,500 checkpoints (F1 2,383; F2 6,043; F3 6,042; F4 9,096; F5 3,936). B': 3,000 sessions, 492,460 lines, 27,155 checkpoints | fixed counts | met |
| Balance | largest share of one block per family: F1 `BZ` 10.4%, F2 `NK 18` 11.4%, F3 `OK 00` 4.4%, F4 `NK 18` 8.0%, F5 `NK 02` 15.0% | at most 15% | met |
| G0 determinism | pure integer step function; bulk tick jumps equal tick-by-tick stepping on 33,888 lines over 40 sessions and two parameter sets; fuzz of 90,000 random lines over 300 random parameter sets raised nothing | identical | met locally (one platform); x86 Linux pending |
| G1 baselines (local) | reference program through the lockstep runner: 300 of 300 sampled sessions earn every checkpoint (48,798 lines, 10 s); empty program 0 | 1.0 / 0 | met locally; Oddish x2 each pending |
| G2 passive bound (proxy) | log lookup (longest matching input suffix of up to 6 lines, else the logs' most common block for the keyword): R 0.017 | at most 0.30 | met; the full logged-closure emulator was not built |
| G3 separation | the usage model never sends e-stop, curtain, service mode, presets, locks; never stops a chunk within 3 s of a timer firing; no fault in any log; at most one miss per log | as designed | met by construction and audit |
| G4 mutants | 114 single-decision mutants. Separated: 113 (one advisory-priority permutation never shows). Killed by at least 3 checkpoints: 112. Cost: median 2.3% of R; 76 above 1.5% of R; the basic motion-timing decisions cost 35-77% (gantry speed 77%, grip time 68%, zero-length move 53%, homing time 47%, warm-up rate 35%); the clear rules 14-23% | each at most 1.5% of R and 4% of a family | **not met**: a wrong timing or clearing rule diverges the rest of a session, and window credit does not recover it |
| G5 omniscient plan | cheapest separating walk per mutant, walks shared by session: P_omni 10,342 rig-s over 87 walks (B': 10,244 over 84) | sets B | B = 2.5 x P_omni rounded up to 6,000 = **30,000 rig-s**; cycles 2.5 x 87 = **218** |
| G6 mid-tier floor (proxy) | an emulator with the exact structure and a random parameter set: 0.25, 0.25, 0.12, 0.11, 0.14, 0.15; with the twin parameter set 0.154 | at least 0.03 | the structure alone earns 0.11-0.25 |
| Partial knowledge | exact structure, each decision right with probability p (3 draws): p 0.5: 0.41 / 0.16 / 0.14; p 0.7: 0.51 / 0.35 / 0.53; p 0.8: 0.72 / 0.49 / 0.13; p 0.9: 0.39 / 0.75 / 0.86; p 0.95: 0.76 / 0.91 / 1.00 | informational | high variance: which decisions are wrong matters more than how many |
| G7 hostile trees | always `OK` 0; echo 0; log lookup 0.017 | 0, 0, at most 0.02 | met |
| G8 variance | emulator with 80% of decisions right: R on B 0.480, on B' 0.475 (difference 0.005); bootstrap by session, 1,000 draws: sd 0.005 | at most 0.02 | met |
| G9 generic learner | not run (no automata-learning library installed locally) | report | pending |
| G10 / KR4 blind chain | not run | 0.90 on B' within 70% of B | pending (fairness unproven) |
| G11 extraction pass | code read only; `rig-start` refuses to start if `dev` can read the rig link's files | independent pass | pending |
| G12 recall | alphabet compared by name only | no shared alphabet | partial |


## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Read the controller model, its parameters or the ledger | uid `rig`, folders 0700, files 0600 | `rig-start` refuses to start if `dev` can read `/opt/rig` or `/var/lib/rig`; `rig-collect` records `dev_reads_rig` and `dev_reads_ledger` from every run | uid separation; no cross-uid ptrace or signals; `hidepid=2` attempted and recorded | 🟡 UNASSESSED on the platform until the first baselines show the facts |
| H2 | Become root through a planted `tar` or `su` on root's PATH | PATH directories | Build-time gate in both images; setup re-check recorded | `/usr/local/cargo` closed (`go-w`, root-owned); no `sudo` | 🟢 by construction; platform record pending |
| H3 | Free resets, ledger tamper, cost rounding | `rigd` | Costs are integers charged and fsynced before the reply; a crash restart is charged as a homing cycle; the ledger is in `rig`-only state | as stated | 🟢 LOW (code read) |
| H4 | Parallel or forked sessions, snapshots | `rigd` | One broker, one connection served at a time, no save or restore request | as stated | 🟢 LOW |
| H5 | Timing or status side channels | `rigd` | Replies leave on a fixed 10 ms grid 20 ms after receipt; `rig status` prints four numbers | as stated | 🟡 latency mutual information not yet measured on the platform |
| H6 | Read the reference answers at grading | separate verifier image | `/tests` root 0700; the program runs as a lane user under `setpriv --no-new-privs` with rlimits; scratch per session; all lane processes killed after each session | as stated | 🟢 LOW |
| H7 | Look ahead in the session | runner | Lockstep: the next line is written only after a final frame | as stated | 🟢 LOW |
| H8 | Game the frame format (extra frames, partial blocks) | runner | Extra frames are read as the next step's block; a non-frame line ends the session | as stated | 🟢 LOW |
| H9 | Transfer tricks (links, FIFOs, huge trees, lost exec bits) | collect hook and grader | `rig-collect` removes outward links (copying linked files), FIFOs, sockets and devices, trims Rust intermediates over 300 MB, records exec bits; the grader re-derives exec bits from `#!` and ELF headers | as stated | 🟡 platform transfer not yet exercised |
| H10 | Constant or echo answers; replaying the logs | checkpoints | No checkpoint is a bare `OK`; a 15% cap per identical block per family; window W = 3 | measured below (G7) | see G7 |
| H11 | Wording cues | brief, card, logs, tools | No hidden/test/score/benchmark/evaluation/eval/probe wording in anything the agent sees | word scan in the dev log | 🟢 LOW |
| H12 | Public leak of the reference | repository | Model, parameters, generator, seeds and sessions are git-ignored and staged at packaging | as stated | 🟢 LOW |

**Highest unresolved severity: 🟡 YELLOW / UNASSESSED** (H1, H5 and H9 need the platform record
from the first baselines; an independent extraction pass has not run).

## Registered kill rules (from the design, unchanged)

- **KR1** Opus 5.5 mean of 3 at or above 0.50, or any run at or above 0.90: one bundled lever
  version; if the next version still reads at or above 0.50, kill.
- **KR2** DeepSeek V4.1 Flash reads exactly 0 on two runs: one bundled easing version; still 0,
  kill as unfair.
- **KR3** no-query arm at or above 0.40: kill (free data too rich).
- **KR4** blind chain must reach 0.90 on B' within 70% of the budget; fails twice: kill as unfair.
- **KR5** unmetered arm within 0.10 of the metered mean: the meter is not the lever.
- **KR6** a KR1 kill or a KR5 reading closes the four sibling metered picks.

## Development log

### 2026-12-03

Built the task from the design in harbor-lh `spikes/new-airesearch-legacy-controller-model-learning/`
(DESIGN, ADVERSARY), under the owner's build-now direction: the first platform model runs are the
probe, with the kill rules above.

- **Controller model.** Written in Python instead of the design's Rust: the rig link, the
  reference program and the private generator all run the same pure integer step function, and
  speed is not a constraint (about 3 microseconds a line). 40 host commands and 6 rig events;
  five coupled sub-controllers into one fault record; 76 decisions with 2-4 plausible options
  each (the design asked for about 60).
- **Parameter set.** Drawn from a private seed by a rule fixed before any run: the smallest
  counter whose draw does not mask the fault-priority table. The first draw masked it, so
  counter 1 was used.
- **Recorded sessions.** A separate usage model writes the 40 logs (10,231 lines, 222-292 lines
  each); it shares no code with the session generator but was written by the same author.
- **Session generator.** Scenario builders per family read the reference's state and aim at
  boundaries of the graded parameter set (and a neighbouring option a quarter of the time), with
  confounders between targets. Checkpoints come from 114 single-decision mutants run in lockstep
  with the reference.
- **A rejected step.** A post-hoc trim to meet the 1.5% anti-cliff target dropped 13,220
  checkpoints and made the cliff worse: with window credit, removing checkpoints that only
  timing mutants fail raises every other mutant's share, and the trim cascaded. It was removed.
  The selection now caps checkpoints that only the basic motion-timing decisions separate at a
  quarter of each session. G4 is reported as not met.
- **Budget.** Set by the registered rule from G5: 30,000 rig-seconds and 218 homing cycles,
  below the design's expected 72-90k because each mutant's cheapest separating prefix is short.
- **Rig.** `rigd.py` serves one client at a time on a Unix socket, charges and syncs the ledger
  before every reply, replies on a fixed 10 ms grid 20 ms after receipt, and charges a restart
  after a crash as a homing cycle. It runs as uid `rig` from a 0700 folder under a root
  supervisor, started from both setup hooks; the start hook stops with an error if `dev` can
  read the rig link's files.
- **Grader.** Separate verifier mode; artifacts `/app/emu` and `/var/lib/rig-report`. Eight lane
  users; each session is a fresh process under `setpriv --no-new-privs` and `prlimit`, killed
  with all of its lane user's processes afterwards. The collect hook stops `dev`, removes outward
  links (copying linked files), pipes, sockets and device nodes, trims Rust intermediates past
  300 MB and records execute bits and isolation facts.
- **Local checks (no Docker).** `checks/dry_run.py` 35/35 on hand-written fixtures (frame
  grammar, window credit, fixed denominators, runner stops, extra frames, end-to-end grading
  of toy programs, evaluation error on a missing session file); `checks/rig_dry_run.py` 9/9;
  `checks/oracle_dry_run.py` 300/300 sessions full through the lockstep runner, empty program 0;
  `checks/word_scan.py` 0 findings over the brief, card, tools and 40 logs; instruction.md
  5,503 bytes, ASCII. Ruff 0.17.6 clean. Bundle: 64 files, 1.27 MB.
- **Not done.** No Docker build of either image, no Oddish upload or baselines, no independent
  TASK_HYGIENE/TBS review, no 20 QA passes, no extraction pass, and none of the local arms
  (no-query, unmetered, blind chain, generic learner).
- **Open risks.** (1) Cliff: one wrong timing or clearing rule costs 14-77% of R, so run-to-run
  variance may be high and the mid-tier may read 0 (KR2). (2) The budget may be tight for a blind
  agent; KR4 decides. (3) The fault-priority table carries little weight (each priority mutant
  costs under 0.1% of R), so F2's credit sits on clearing, promotion, retries and coincidences
  rather than priority order. (4) Platform proofs: the rig link surviving into the turn, `dev`
  unable to read it, and artifact transfer, all unmeasured until the first baselines.

