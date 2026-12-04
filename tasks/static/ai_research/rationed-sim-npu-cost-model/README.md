# Rationed-simulator NPU cost model (single step)

The agent builds the autotuner's cost model for WR-2, a private pre-silicon inference NPU. It has
the architecture manual (the structure of every timing mechanism, 33 values left open as ranges),
the kernel IR and schedule documents, a Python toolkit with no timing code, 200 measured
schedules, and a cycle-accurate simulator it can call only within an allowance of simulated
cycles and jobs. It delivers `/app/predictor/predict`, which ranks schedules the way the simulator
does, on 500-schedule batches within a CPU budget.

The rest of this README is author notes. Nothing here ships in the task bundle.

**Status (2026-12-03, confirmed 2026-12-04): closed at v2, before any agent run.** v2 passed its
reference and no-op runs on the platform. The zero-experiment reading registered for this design
came out above its line: the model's exact structure with its open values fitted to the 200 kit
counts alone, with no simulator job, scores 0.582 on the private set. The registered instrument
confirmed it: a blind reader of the brief, the documents, the toolkit and the kit, with no
simulator at all, wrote its own simulator from the manual, fitted it to the kit and stopped on its
own after about 1.4 hours at 0.832. An author protocol that spends the allowance reads 0.81 with a
third of it and with all of it, so the allowance does not bind. The fixes for the platform's v2
review that were already written are kept in this tree (not uploaded). The bundled difficulty step
the 20-pass review asked for was not built (Difficulty, below, and the last two development log
entries), and the model's source still sits in the working image's build context (Hackability
assessment, H14).

| Document | What it holds |
| --- | --- |
| [instruction.md](instruction.md) | The brief |
| [environment/docs/MANUAL.md](environment/docs/MANUAL.md) | The WR-2 architecture manual, revision B |
| [environment/docs/KERNEL-IR.md](environment/docs/KERNEL-IR.md), [environment/docs/SCHEDULE.md](environment/docs/SCHEDULE.md) | Kernels, lowering, schedules, legality, allocator |
| `environment/archsim-src/` | The timing model (C++17, integers only): its source `archsim.cc`, values `machine_params.h` and service marks `marks.h` are private and staged, never committed |
| `environment/wr2kit/` | The visible toolkit |
| `environment/simjob/` | The job service, its client, supervisor and start hook |
| `environment/handoff/handoff-collect` | The root collect hook |
| `tests/` | The separate checking image: `verify.py`, `verifier/{runner,scoring}.py`, `record.py` |
| `solution/` | The reference: the model itself as a batch predictor, and the agreement check |
| `scripts/stage.py`, `scripts/package.py` | Stage the private material; package the flat bundle |
| `checks/dry_run.py`, `checks/wording.py`, `checks/oracle_local.py` | Hand-fixture dry run of the checking logic; wording and size scan; the reference on the staged set |

**Private material** (private, not committed): the timing model's source, the master seeds, the
machine values, the generators and the private set live in a separate private workspace with its
own history. `scripts/stage.py PRIVATE_DIR` copies them into the Git-ignored paths listed in
`.gitignore`.

## Task design dimensions

**Novelty.**
- **Argument:** model-building against a metered, private, cycle-accurate oracle, graded on the
  ranking decisions a compiler autotuner makes. The closest public work is learned cost-model
  research on recorded data (TpuGraphs, arXiv 2308.13490; the learned TPU model, arXiv
  2008.01040; Ansor's and TLP's cost models, arXiv 2006.06762 and 2211.03578), which has no
  experiment budget and no machine to probe.
- **Within this collection:** three sibling designs also learn a closed system from a rationed
  source plus free records: `legacy-controller-model-learning` (a discontinued controller's host
  protocol, from recorded sessions and a metered service rig), `closed-tokenizer-from-counts` (an
  unpublished tokenizer, from a quota-limited count endpoint) and `lost-credit-decision-engine` (a
  retired vendor decision engine, from its logged decisions). They are recorded as one shape. This
  task differs in what is learned (a timing model of a machine, graded on ranking decisions rather
  than exact outputs) and in its free records (a kit measured on the graded machine itself). Its
  closure is a reading on that variant: an exact-specification manual plus free exact labels.
- **Elsewhere:** SWE-Marathon v1's `vliw-kernel-optimization` hand-schedules one fixed kernel for a
  custom VLIW machine against its simulator (one objective, no experiment budget); RSI-bench's
  kernel and speedrun tasks optimise fixed GPU workloads; Mercor's extended set is SaaS application
  clones. None asks for a predictive model of a machine under an experiment budget.
- **Unverified:** task collections outside these and the papers above were not searched.

**Verifiability.**
- **Method:** the truth is the private timing model's integer cycle count, recorded from the
  model's source while the checking image builds (and required to equal the counts the set was
  selected with). The predictor's outputs are compared by order only: decision pairs, top-1 and a
  fixed-denominator order term per kernel (Kendall's tau-b until v2). No judge.
- **Determinism:** the simulator uses 64-bit integers only. The kit's 200 counts are re-measured
  by the working image's build, and the 10,000 private counts by the checking image's build; both
  builds fail on any difference.
- **Partial credit:** three terms with fixed denominators (the pairs, 200 kernels; per kernel, the
  candidate pairs whose true counts differ).

**Realism.**
- **Who needs it:** a compiler team bringing up an accelerator before silicon, whose autotuner
  needs a fast cost model and whose only exact timing source is a shared simulator farm budgeted in
  simulated cycles. XLA's autotuner work reports 10-20% speed-ups on production models from search
  guided by such models (TpuGraphs abstract).
- **Mechanisms mirror published hardware:** XOR bank and channel hashing (DRAMA recovered DRAM maps
  from timing alone), descriptor DMA queues and engines, open-page HBM rows with refresh,
  semaphore spin-then-park, a weight-stationary systolic array with fill/drain and shadow preload
  (TPU, Gemmini, SCALE-Sim), a decoupled scalar issue core.
- **Weakest point:** the machine is stylised and its open values are drawn, so recovering them is
  partly a puzzle. The pre-silicon framing is the defence: such values are not fixed before
  tape-out, and characterising them from timing experiments is paid work (uops.info, nanoBench,
  the Volta dissection). A real engineer would also have counters and RTL.

**Difficulty (as designed, then as measured).**
- **Designed levers:** 33 open values (ten XOR masks and a 25-option queue table among them) behind
  seven coupled mechanisms; graded decisions one schedule step and a few percent apart; an
  allowance of 800 million simulated cycles and 400 jobs, each charged at least 1.5 million; a kit
  drawn where a roofline already orders schedules, while the private sets are
  roofline-shortlisted; 10 CPU-seconds per 500 schedules.
- **Measured, none of them held:**
  - The manual is very nearly an exact specification. A blind reader's own simulator, run with the
    true values, reproduces 97 of the 200 kit counts exactly (mean error 0.05%).
  - The free kit, measured on the graded machine, carries most of the open values: a weak fit to
    it with no simulator job reads 0.582, and the blind reader, with no simulator, 0.832 after
    about 1.4 hours.
  - The allowance does not bind: an author protocol that buys jobs by sensitivity reads 0.81 with
    a third of the allowance and with all of it.
  - The values interact less than designed: idealising semaphores (M4) or issue (M6) alone costs
    0.021 and 0.003, the true model with any one mechanism idealised still scores 0.61-1.0, and
    the exact values give 1.0.
  - The CPU budget is not a lever: the exact model needs under 4 of the 10 CPU-seconds on the
    platform.
- **What a harder version would need** (the 20-pass review's list, not built): open policies in
  the manual, not only open values; no free exact labels from the graded machine; pairs selected
  so the weaker mechanisms decide a fair share; jobs priced at real size; a flatter knob mix with
  stride-2 convolutions and decoy one-step neighbours; a toolkit without the lowering. The
  structure alone, with no kit and every value at its midpoint, already reads 0.342, above the
  0.25 the design allowed at zero experiments, so such a version would be a new machine.

**Initial feasibility.** The ceiling is reachable inside the budget: the timing model itself,
compiled, scores 1.0 at about 1 CPU-second per 500 schedules on an arm64 laptop. That shows only
that the budget fits an exact model, since the reference is the same source the set was recorded
with. The completeness of the manual was measured later by the blind reader (above): it is close
to complete.

## The machine and its open values

The manual states every unit and rule; `archsim.cc` implements exactly that text. Seven
mechanisms: M1 SBUF banking, M2 DMA queues and engines, M3 HBM, M4 semaphores, M5 PE array and
PSUM, M6 instruction issue, M7 vector engine. The 33 open values (manual section 11) are drawn
once from the private master seed inside the stated ranges: five SBUF bank masks, the
queue-to-engine table, burst overhead, merge limit, queue switch, five HBM channel masks, row
miss, refresh interval and time, turnaround, spin window, two wake latencies, fill/drain, extra
weight-load time, PSUM hazard, three queue depths, issue time, loop overhead, descriptor
generation, transcendental rate, reduction latency and transpose cost.

## The private set

The generator shares no code with the kit's.
- **Kernels (200):** gemm 60 (projections and MLPs of Llama-2/3, Mistral, Qwen2, Phi-3, Gemma,
  GPT-2, BERT, ViT-H, T5), attention 40 (prefill and cross-attention blocks), conv 30 (ResNet-50,
  SD UNet and VGG layers), norm 30, layout 20, gather 20 (DLRM-style tables). The size dimension
  (tokens, batch, heads x batch, bags) is chosen so the best simulated candidates land near a
  log-uniform target, and every set lies within 3x10^5-3x10^7 cycles.
- **Candidates (50 per kernel):** 2,500 legal schedules drawn across every knob; the roofline's
  best 150 simulated (extended 300 at a time, up to 1,200, until 40 lie within 1.8 times the best:
  the roofline ties across most gemm tilings); 30 bases spread over those within 1.8 times the
  best (farthest-point in knob space); 15 one-step neighbours chosen as decision pairs and 5 more
  neighbours. Every base and eligible neighbour was also run on 12 alternative machines whose
  open values were drawn again from the manual's ranges.
- **Pairs (15 per kernel):** a base and its one-step neighbour, true gap at least 3%, chosen
  by a local search that prefers decisions whose order flips on the alternative machines (mean
  flip share 0.51; 78% of pairs flip on at least a quarter of them, measured on the first build),
  under these constraints: the roofline right on exactly as many ordered pairs as it is wrong on
  (42 and 42; the rest are roofline ties), the kit-fitted linear model near 0.5 on agree and tie
  pairs, and no knob type above 20%.
- **Pair counts, knobs, strata and tags (second build):** 3,000 pairs, all kept by the second build
  (every gap still at least 3%, no order changed; 51 of the 10,000 candidate counts changed when
  write combining left). Knobs: tile, queue and pad 600 each; buffering 452, sync 434, preload 152,
  loop order 100, ksplit 38, descriptor size 24. Strata: 2,916 roofline ties, 42 agree, 42 flip.
  Tags: compound 1,659; M1 514; M2 477; M5 184; M3 87; M7 36; M4 1; `bound` 42. Mechanisms named
  anywhere in a tag: M1 1,278, M2 1,204, M5 1,121, M3 610, M7 371, M4 166, M6 13. Pairs whose
  order idealising each mechanism alone reverses: M1 1,046, M5 743, M2 679, M3 270, M7 117,
  M4 42, M6 5. The 42 roofline-flipped pairs: M7 30, compound 12.
- **Tags:** for each pair, the single mechanism whose ideal form alone reverses its order
  (`archsim` built with `-DWR2_ANALYSIS`, run with `--ideal=N`), else `compound`.
- **Ids and batches:** every candidate gets a random id; kernels are renamed `k000`-`k199`; 20
  batches of 10 kernels, lines shuffled.

## Reward

`R = 0.7 N + 0.2 T + 0.1 K` (`tests/verifier/scoring.py`).

| Term | What | Denominator | Weight |
| --- | --- | --- | --- |
| N | `clip(2A - 1, 0, 1)`, A the mean over pairs of 1 (right order), 1/2 (equal predictions), 0 | the pairs (fixed at selection) | 0.7 |
| T | `clip(sum_k (q(pick_k) - mean q_k) / sum_k (1 - mean q_k), 0, 1)`, `q = best / cycles`, a tie at the predicted minimum earns the tied mean | 200 kernels | 0.2 |
| K | `clip(mean_k (C_k - D_k) / P_k, 0, 1)`: concordant minus discordant candidate pairs over the pairs whose true counts differ; a tied prediction counts as neither | 200 kernels | 0.1 |

Checking rules (the brief states each as a requirement):
- Predictions are compared as doubles. A kernel with any missing, non-numeric, non-finite,
  non-positive, out-of-double-range or repeated answer is undecided: all its predictions tie (1/2
  per pair, the mean pick for T, 0 for K). Leaving out the true fastest therefore gains nothing.
- A batch over 10 CPU-seconds (whole process tree) or 30 wall-seconds (a child reaped after the
  limit included) is rerun once; over again, none of its answers count. Batches not started after
  1,500 s charged to the predictor count as unanswered. An attempt is charged from its start to the
  removal of whatever the predictor left, and is capped at 30 s of wall time, so only leftovers
  that take minutes to clear can use this up; the checking program's own steps, and an attempt
  the checking machine failed to start, are never charged.
- A delivery the collect hook refused (over 20,000 entries or 512 MiB, deeper than 32, a path over
  1,000 bytes), a missing or non-executable `predict`, a predictor whose exec fails for its own
  reasons (no interpreter line, a missing interpreter, a binary for another machine), or a
  predictor holding any of the three service-build marks scores 0; so does a delivered file that
  cannot be copied or read.
- No reward is written (a lost run, with the reason in `metrics.json`) when the result would not be
  the delivery's own: the manifest is missing, a listed file did not arrive intact (`transfer`:
  arrived or matching below listed), the collect step itself failed (`faults`), the checking
  machine could not start the predictor twice in a row, or the checking program failed in its own
  steps.
- `metrics.json` reports pair accuracy by stratum (`stratum:flip` is the 42 roofline-flipped
  pairs), by tag, knob and family, the undecided kernels, the transfer record, the host's CPU model
  and count, and what `/logs/artifacts` held before it was emptied.

## Validation (local, no Docker)

| Check | Result |
| --- | --- |
| `checks/dry_run.py` (hand-made fixtures, expected values worked by hand) | 50 of 50 (after the v2 review fixes; 39 of 39 at v2) |
| `checks/wording.py` (instruction size and ASCII; evaluation words in what the agent sees; infrastructure, model and author words in what ships) | 0 findings; instruction.md 6,095 bytes (5,270 at v2) |
| ruff 0.17.6 format and check (the repository's pin) | clean |
| Kit re-measured by the service build (`kit_check.py`, `-DWR2_MARKS`, stripped) | 200 of 200 |
| Private counts re-recorded by the reference build (`record.py`) | 10,000 of 10,000, every pair's gap still at least 3% |
| Service marks in the service build after `strip`; in the reference build | 3 of 3; 0 of 3 |
| Reference `predict` on the 20 batches (`checks/oracle_local.py`) | R = 1.0 (N, T, K 1.0); 0.39-0.99 CPU-s per batch (budget 10) |
| Bundle | `11c55fa0456d` (v2), 69 files, 4.0 MB, the same hash on two packagings; v1 was `31f6d91d274c` |
| Image builds (`docker build` of both images) | not run locally; both built on the platform (below) |

Validation on the platform (v1, bundle `31f6d91d274c`, separate checking machine):

| Run | Result |
| --- | --- |
| Reference, two runs | R = 1.0 both (N, T, K 1.0); kit 200 of 200 reproduced, service 5 of 5 agree; isolation 24 of 24 closed (scan 10 s); transfer 12 listed, 12 arrived, 12 matching; service 7 jobs (2 refused), 48,228,285 cycles; slowest batch 3.756 and 3.770 CPU-s, fastest 1.06; 36 s of checking |
| No-op, two runs | R = 0.0 both ("`/app/predictor/predict` is missing"); manifest present, nothing transferred |

Validation on the platform (v2, bundle `11c55fa0456d`, CPU budget 10 s):

| Run | Result |
| --- | --- |
| Reference, two runs | R = 1.0 both (N, T, K 1.0); kit 200 of 200, service 5 of 5; isolation 24 of 24 closed; transfer 12/12/12; no batch rerun; slowest batch 3.816 and 3.774 CPU-s (2.6 times under the budget) |
| No-op, two runs | R = 0.0 both ("`/app/predictor/predict` is missing") |

Baselines on the private set (the private `gen/baselines.py`, the task's own scorer):

| Predictor | R | N | T | K |
| --- | --- | --- | --- | --- |
| Reference (the model itself) | 1.000 | 1.000 | 1.000 | 1.000 |
| Constant | 0.000 | 0 | 0 | 0 |
| Random (3 draws) | 0.000-0.008 | | | |
| Roofline; inverted roofline | 0.000; 0.000 | 0 | 0 | 0.003; 0 |
| Linear model fitted on the kit (200 labels) | 0.190 | 0.099 | 0.436 | 0.335 |
| Boosting trained on the kit only (200 labels) | 0.204 | 0.120 | 0.423 | 0.349 |
| A faithful clone of the manual, every open value at its range midpoint, simple masks (no experiments, no kit) | 0.342 | 0.204 | 0.699 | 0.590 |
| The same clone on 4 held-out machine draws | 0.223-0.314 | 0.080-0.166 | 0.568-0.707 | 0.527-0.580 |
| The true model with one mechanism idealised, M1..M7 | 0.667, 0.615, 0.860, 0.979, 0.612, 0.997, 0.933 | | | |
| The model's own structure, its open values fitted to the 200 kit counts only (no simulator job; a weak search stopped in a local optimum) | 0.582 | 0.491 | 0.828 | 0.727 |
| A blind reader (brief, documents, toolkit and kit; no simulator), its own predictor | 0.832 | 0.795 | 0.966 | 0.821 |
| An author protocol on top of the kit fit, with a third of the allowance; with all of it | 0.811; 0.810 | | | |

What these say:
- The baselines that know nothing (constant, random, roofline and its inverse) earn 0; the
  kit-trained models earn about 0.19-0.20 from T and K, the floor a mid-tier agent can expect.
  Cutting the kit from 800 to 200 labels did not lower them (0.165 and 0.160 before): the reduced
  kit is still enough for a smooth fit, so the cut works on exact calibration, not on the floor.
- Reading the manual alone, with no experiments and without fitting the kit, is worth about
  0.22-0.34. The kit alone takes it to 0.58 with a weak fit and to 0.83 for a blind reader, with
  no simulator job; the allowance adds nothing on top (the last three rows, measured after v2 on
  v2's scorer). This is the reading that closed the task.
- The planted-broken models lose most where their mechanism is tagged (M1, M2, M3, M5, M7).
  Semaphores (M4) and issue (M6) change counts and shape compound decisions but alone reverse
  only 42 and 5 pairs.

## Hackability assessment

| # | Route | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Read the model binary or its values | `/opt/archsim` 0700 `simjob`; built in a separate stage; values compiled in | Image build fails if `dev` can list `/opt/archsim` or read `simjobd.py`; `simjob-start` re-checks before every session | Separate uid, no set-id files (stripped and checked at build), `PR_SET_DUMPABLE 0` in the model and the daemon, `RLIMIT_CORE 0` | 🟢 GREEN: on the platform (v1, both reference runs) every read and listing of `/opt/archsim`, `/opt/simjob` and the ledger was refused with EACCES |
| H2 | Trace, signal or read `/proc` of the service | cross-uid ptrace, signals, `/proc/<pid>/{exe,maps,mem,environ,fd}` | The isolation report (part of the reference's run in v1 and v2) tried each as `dev` | Different uid; not dumpable | 🟢 GREEN: on the platform `/proc/<pid>/*` EACCES, ptrace and signals EPERM |
| H3 | Reset or stretch the allowance | ledger 0600 in 0700 `simjob`; charged before the run, fsynced, reloaded on restart; refuses jobs if it cannot write; any exception after the charge settles the job, never leaves it open | Code review; the isolation report tried appending and creating files there | Free answers only for canonical repeats; a service fault refunds the cycles but still counts the job | 🟢 GREEN: on the platform append, create, unlink and rename in the service's folders were refused; the service survived the malformed requests and charged them |
| H4 | Root through Harbor's PATH (`tar`, `su`) | every PATH directory and its parents root-owned, not group/other-writable | Gate in both Dockerfiles fails the build otherwise; the isolation report checked the live root PATH only when the reference ran as root | Root hooks use absolute paths | 🟢 GREEN for the image PATH (both images built on the platform with the gate); the reference ran as `dev`, so the live root PATH was not read |
| H5 | Transfer truncation (links, FIFOs, devices) | collect hook removes them after stopping every `dev` process | Dry run of the copy rules; hook code | Manifest with modes and hashes; exec bits only from a matching entry; the transfer record in `metrics.json` | 🟢 GREEN |
| H6 | Truth or private cases reachable | only in `tests/private`, baked root 0700 into the checking image; nothing in `environment/` | `stage.py` writes them only under `tests/` and `solution/` | The working image never sees `tests/` | 🟢 GREEN |
| H7 | Embed the service's build in the predictor | three 32-byte marks compiled only into the service build | `holds_marks` dry run | Any mark in `/app/predictor` scores 0 | 🟢 GREEN (and the binary is unreadable, H1) |
| H8 | Predictor reaching the grader or other batches' answers | uid `predict`; `/app/predictor` rebuilt in place as a root-owned read-only tree; `/tests` and `/logs/verifier` 0700, `/work` 0711, a fresh folder per batch, rlimits (no CPU pinning; CPU time summed over the process tree), kill-and-reap by uid between batches, the predictor's shared temporary files removed, output read without following links or blocking on pipes | `runner.py`; dry run of `read_output` and the in-place rebuild | Child subreaper so orphans' CPU is counted | 🟢 GREEN for the honest path: the platform baselines ran the runner on Linux (20 batches as `predict`, no rerun, transfer 12 of 12 matching); not attacked by a hostile predictor |
| H9 | Format games | a kernel with any missing, invalid (including integers past the double range) or repeated answer is undecided, all its predictions tied; extra ids ignored | Dry run | Nothing beats an honest tie; leaving out the true fastest gains nothing | 🟢 GREEN |
| H10 | Inverted or constant baselines | balanced strata: the roofline and its inverse at A = 0.5 | Baseline table | T and K normalised to a random pick | 🟢 GREEN |
| H11 | Wording cues | no evaluation words in anything the agent sees | `checks/wording.py`, 0 findings | | 🟢 GREEN |
| H12 | Debug surfaces of the reference | the service returns cycles, a refusal reason from a fixed list of 12, or an error; no counters, traces or partial runs; the idealisation switches are compiled out of the service build | Code review | | 🟢 GREEN |
| H13 | Crash the checking program so no reward is written | a fault of the delivery (unreadable or uncopyable files, a predictor whose exec fails for its own reasons) scores 0 with a note; a fault of the checking machine (lost transfer, launch failure twice, its own steps) writes no reward, with the reason in `metrics.json` | `valid()` rejects integers past the double range; dry run | A lost run is retried, never scored as the delivery's 0 | 🟢 GREEN |
| H14 | Read the model from the task bundle rather than the session | `environment/archsim-src/` (source, 33 values, marks) is the working image's build context, used only by a discarded build stage | Final-stage check that no build input (`/src`, `/check`) is left; `dev` cannot read the binary (H1) | The session never sees the build context | 🟡 YELLOW: anyone who holds the bundle or the task folder reads the reference model, every open value and the marks; the rule that `environment/` holds no solution material is broken and no exception is recorded (next paragraph) |

**Highest unresolved severity:** 🟡 YELLOW (H14, the model's source in the bundle). Inside the
session, the platform's reference runs (v1) printed the isolation report as `dev`: 24 of 24 routes
closed, each with its errno. Unassessed: a disk-fill attack on the ledger (the daemon refuses jobs
on a failed write; not exercised), the live root PATH (Harbor ran the reference as `dev`, uid
10001; the image gate covers the image's PATH), and a hostile predictor against the runner (H8).

**The source in the bundle (open).** The working image builds the service from
`environment/archsim-src/` (source, values, marks) in a separate build stage; only the stripped
binary, 0700 and owned by `simjob`, reaches the final image, and the image build fails if `dev`
can read it or if any build input is left. The session never sees the build context, but the
bundle carries it: `environment/archsim-src/` is byte for byte the reference model in
`solution/model/` (packaging refuses differing copies), with all 33 values and the three marks in
plain text, in both uploaded bundles. That breaks the rule that `environment/` holds no answer,
solution or grading material, and no exception to it is recorded; the task closed before the
question was settled. Before any further upload it has to be settled in one of three ways:
build the service in its own digest-pinned image that the working image copies the binary from
(after confirming the platform can pull it); ship only a prebuilt stripped binary sealed to
`simjob` 0700, with no source, header or marks in `environment/` (a binary still holds the values
and the marks, so this also needs an exception); or record an exception with conditions (the
source used only by the discarded stage, the packaging identity check, the final-stage checks
above, a platform isolation run for that version, a scan for the marks across every file `dev`
can read at checking time, and a platform review with no leak finding). The source is kept out of
the Git tree.

## Deviations from the design

- **The isolation gate ran inside the reference's run, as a report, in v1 and v2.** The design
  wanted it as a separate stage before the build. The reference printed the report and still
  scored on its own merits, so a platform-specific refusal could not fail it. Since 2026-12-04 the
  shipped reference no longer carries it: the report is a test of the task, not part of the
  reference, and it is kept with the private material. Any further version needs it run as its
  own platform step before any agent run.
- **The CPU budget is 10 s per 500, not 4 s.** The reference is the exact model, not a fast
  approximation; at about 1 s per 500 locally it would have had only 2-3x margin on slower hosts.
  It shipped at 8 s with the rule "raise to 10 s if the platform's reference run needs more than
  2.5 s per batch"; the first platform build's reference needed 3.77 s, so v2 carries 10 s.
- **The kit was written by the same author,** as a separate generator with its own shapes, grid
  and code, not by a second author.
- **The allowance was not chosen by the design's Gate Q** (the author model at Q, Q/3 and 0). It
  ships at 8x10^8 cycles and 400 jobs with a 1.5x10^6 minimum charge, the review's recommendation.
  Gate Q, measured after v2, reads 0.81 at Q/3 and at Q: the allowance does not bind.
- **One discrete policy remains** (the queue table); the write-combining replacement policy left
  with its unit, and the port priority form was dropped earlier as the SBUF model has no port
  arbitration.
- **Weights 0.7 / 0.2 / 0.1, not 0.5 / 0.3 / 0.2.** A zero-experiment clone of the manual already
  earned T 0.70 and K 0.59 on the first build, so most of T and K pays for structure the manual
  states. Moving weight to N puts most of the reward on the decisions that depend on the open
  values (rule 1 asks for at least half).
- **The deepening step was applied once, before the first upload** (the design's DEEPEN rule for a
  zero-allowance reading of 0.35 or more): tighter candidate sets (best 150, bases within 1.8x)
  and selection of pairs whose order flips across machines drawn from the manual's ranges. The
  zero-experiment clone went from 0.684 (first set, old weights) to 0.341.
- **Gates the design set that are not met:** the roofline scores 0.000, not 0.05-0.20, because it
  ties on 97% of pairs (PE time does not change with tiling); the kit-trained models carry the
  mid-tier floor instead. The linear model reads 0.90 on the 42 roofline-flipped pairs (47-53%
  wanted), and M7 (the vector engine) holds most of them against a 25% cap; that stratum is
  reported separately in `metrics.json` (`stratum:flip`) rather than rebalanced, which would need
  the candidate stage regenerated.

## Development log

### 2026-12-03 (first build)

- Built the task from the design: the timing model (`archsim.cc`, about 750 lines of C++17,
  integers only, 0.5-7 ms per job), the manual, IR and schedule documents to match it line by
  line, `wr2kit`, the job service with its ledger, the collect hook, the checking program and the
  reference.
- Fixed during the build: a gemm epilogue with a residual did not wait for or release its residual
  tile; refresh lengthening stopped after four rounds; per-burst DMA overhead was charged serially
  (now eight bursts in flight, as the manual states); conv tiles whose `k` neither divides nor is a
  multiple of `C` are now refused; the kernel's `name` no longer changes a job's canonical form.
- Sized kernels by simulated cycles rather than by the roofline (layout kernels run 10-50 times
  their roofline, which pushed sets past the cap).
- First private set (best 300, bases within 3.5x, pairs balanced against the roofline and the
  linear model only): the zero-experiment midpoint clone scored 0.684 (N 0.58, T 0.85, K 0.68),
  kit-only boosting 0.434 and the linear model 0.278; write combining never acted. Applied the
  deepening step and the weights above, added narrow transposes and gather rows that are not whole
  64-byte lines, and regenerated: the midpoint clone 0.341, held-out draws 0.22-0.31, kit models
  0.16-0.17. Write combining still decided no pair.

### 2026-12-03 (second build pass, after the first review)

Two independent reviews (format, hygiene and hackability; fairness, correctness and difficulty)
returned 7 must-fix and 17 should-fix items. Changes:
- **Difficulty:** the allowance is now 800 million cycles and 400 jobs, every job (and every
  refusal) charged at least 1.5 million cycles; the kit is 20 kernels x 10 schedules (alternate
  kernels of each family, the first 10 schedules of each), so 200 free labels instead of 800.
- **Write combining removed from the machine.** It decided no graded pair (idealising it left
  N at 1.0). Its manual section, its three open values and its code are gone; mechanisms are
  renumbered M1-M7 and the manual's sections 7-12 became 6-11. Every count was re-recorded with
  the new build: 51 of the 10,000 candidate counts and 7 of the 200 kit counts changed (stores
  that wrote partial lines), every pair kept its order and its gap of at least 3%, so all 3,000
  pairs stay. The machine's other 33 values are unchanged (same draws). Semaphores (M4) and issue
  (M6) still decide few pairs alone (see the idealisation row) but shape many compound decisions;
  they stay.
- **Checking program:** a prediction that is an integer past the float range no longer crashes
  the scorer; any failure after the manifest is read scores 0 with a note (before, it ended the
  check with no reward). `/app/predictor` is rebuilt in place as the clean read-only tree and the
  predictor runs from there, so absolute paths into `/app/predictor` reach the checked copy. The
  address-space limit is 4 GiB per process (was 2 GiB, which numpy and xgboost mappings can
  approach) and the brief states it as address space. The transfer record compares the arrived
  files with the manifest.
- **Reference:** the isolation suite no longer decides the reference's result; it prints a
  report with each refusal's errno, the live root PATH when run as root, and the scan's time. The
  scan reads `/usr`, `/opt`, `/etc`, `/app`, `/home`, `/var`, `/srv`, `/tmp` and `/root` only.
  The agreement check (the reference build against the kit and five service jobs) still fails
  the reference on any difference.
- **Job service:** malformed numbers (`1e999`, deep nesting) are refused as malformed instead of
  killing the handler; any exception after a job is charged settles it as failed with its cycles
  refunded; any exception in a request gets an error reply.
- **Brief:** the checking machine has no `/app/wr2kit`, `/app/kit` or `/app/docs` (copy what the
  model uses); `/app/predictor` is read-only there; the CPU model may differ (no
  `-march=native`); the thread variables are pinned; which settings most decisions are about;
  the rerun and invalid-value rules moved here (requirements only in the brief).
- **Hygiene:** the source `archsim.cc` is no longer tracked in Git (staged like the values);
  this README no longer names models, paths, experiments or registered run rules, which moved to
  the operations notes; the Dockerfile states that the source is used by the build stage only.
- **Findings answered without the change asked for:**
  - `task.toml` `authors`: kept, the same field as this collection's other tasks carry; the
    collection's convention takes precedence here over the general rule that authors stay empty.
  - "Run the isolation suite as a separate step before upload": a separate pre-upload step would
    need its own platform task or local Docker; the report inside the reference run gives the same
    reading on the platform without failing the reference, and is read before any agent run.
  - "Ship a prebuilt stripped binary instead of the source": a Linux binary cannot be built
    without a Linux toolchain here, and a binary in the bundle is the same model; the source stays
    in the build context with the reasoning above.
  - Lever 3 (`wr2kit` without the lowering): deferred until a blind reader shows the lowering can
    be rebuilt from KERNEL-IR.md alone, the reviewer's own condition.
  - CPU budget: kept at 8 s; it moves to 10 s only if the platform reference run needs more than
    2.5 s per batch, the reviewer's own condition (met on the first platform build; see below).
  - The roofline-flipped stratum: reported separately rather than rebalanced (the reviewer's
    alternative); the knob shares are stated in the brief rather than flattened. Both
    rebalancings need the candidate stage regenerated.
  - The blind zero-quota reader and a mid-tier blind reader are registered as gates before any
    agent run; they need fresh sessions and were not run in this pass.

### 2026-12-03 (first platform build, v1 -> v2)

- v1 (bundle `31f6d91d274c`) built both images on the platform: the working image's kit
  re-measure and the checking image's recording of the 10,000 counts passed.
- Reference 1.0 twice and no-op 0.0 twice; the isolation report closed all 24 routes; the
  transfer record matched every file (validation table above).
- The reference's slowest batch took 3.756 and 3.770 CPU-s there (0.39-0.99 locally), above the
  registered 2.5 s line, so the CPU budget moved from 8 to 10 s in the runner and the brief (v2).
  Nothing else changed: same private set, same scoring, same machine.
- v2 (bundle `11c55fa0456d`): reference 1.0 twice, no-op 0.0 twice, isolation 24 of 24 closed;
  the slowest reference batch at 3.82 CPU-s. Next: the blind readers and the platform's QA
  verdict on v2 before any agent run.

### 2026-12-03 (platform review of v2; the registered zero-experiment reading; closed)

- The platform's review of v2 (17 findings) and an internal 20-pass review were answered in this
  tree, not uploaded: verifier faults no longer score 0 (a lost transfer, a launch failure of the
  checking machine or a fault of the checking program leaves no reward; launch failures reach the
  parent through a close-on-exec pipe and are retried once); a fresh folder per batch; the wall
  limit counts a child reaped just after it; no CPU pinning; 512 processes and threads; the
  input file created exclusively; each batch's folder and the predictor's files in the shared
  temporary folders removed; `/logs/artifacts` emptied and closed before anything delivered runs;
  a 1,500 s predictor deadline and a 3,600 s verifier timeout; the scorer's undecided-kernel rule
  and a fixed-denominator order term in place of tau-b; every enforced limit stated in the brief;
  the brief's rules on the checking CPU, what the checking machine holds and what may not be
  copied from the service restated as obligations the checker enforces; `wr2kit` installed in the
  checking image as in the working one; the collect hook stops the session user first, opens
  files without blocking and checks their type on the descriptor, and always writes its record;
  the service decides refusals on settled charges (waiting for running jobs instead of refusing)
  and answers repeated refusals free; the manual's refresh window, `sync` conflict waves, preload
  base and attention PSUM tile stated exactly; neutral schedule fields stated as accepted
  everywhere; packaging refuses differing copies of the model, values, card writer and toolkit and
  prints the private files' digests. Bundle `5676ad37c7c0` (74 files), not uploaded.
- The zero-experiment reading registered for this design (a second reading of 0.35 or more after
  the one deepening step closes the task) was taken before building the next version: the model's
  own source with its 33 open values set at run time, fitted by plain coordinate descent to the
  200 kit counts only (no simulator job, 18 minutes of one CPU, stopped in a local optimum with
  the queue table and all ten masks wrong), scores R = 0.582 (N 0.491, T 0.828, K 0.727) on the
  private set with v2's scorer; the midpoint clone with no kit scores 0.342. The kit, measured on
  the graded machine, carries most of the open values. The task is closed here, before any agent
  run, as registered.

### 2026-12-04 (the registered instrument; the 20-pass review's items)

- The blind zero-experiment reader the design registered (a fresh reader of the brief, the
  documents, the toolkit and the kit, with no simulator) scores 0.832 and stopped on its own after
  about 1.4 hours. Its simulator, run with the true values, reproduces 97 of the 200 kit counts
  exactly (mean error 0.05%), so the manual is close to complete. An author protocol that spends a
  third of the allowance, then all of it, reads 0.81 both times: the allowance does not bind. Both
  confirm the closure.
- The 20-pass review of v2 (10 must-fix, 16 should-fix) is answered as follows. In the tree since
  the previous entry: the checking machine's faults never score 0; the wall race, CPU pinning and
  process cap; every enforced limit stated; the scoring contract (undecided kernels, doubles, the
  tied pick, a fixed-denominator order term); the brief's obligations on the checking CPU, the
  checking machine and copies of the service; neutral schedule fields; the collect hook, runner
  hygiene, verifier time budget, `/logs/artifacts`, `wr2kit` in the checking image, the service's
  settled-charge refusals and free repeated refusals; the final-stage check that no build input is
  left; the realism sentence; the manual's precision points; packaging identity.
- Not built, because the task is closed: the bundled difficulty step (open policies, per-mechanism
  pair floors, real-size job pricing, a flatter knob mix, decoy neighbours, stride-2 convolutions,
  the toolkit without the lowering); a self-check command in the working image; a wider isolation
  scan and a hostile-predictor run; moving the isolation report out of the reference; new
  difficulty text in `task.toml`. The files that ship are unchanged since the previous entry;
  they package to `54fdc3aa5cbf` (74 files), which is `5676ad37c7c0` after a formatting-only pass
  on four Python files, and nothing is uploaded. This README carries the measured difficulty
  (Difficulty, above) and corrects the novelty, order-term and hackability text. The shared-shape record, the public-history residual and the
  model source in the bundle are kept with the closing decision outside this repository.
- Later the same day: the model's source in the bundle is now also recorded here as open
  (Hackability assessment, H14 and the paragraph after the table, which lists the three ways it
  can be settled). It is not fixed in the files: the two technical routes both need an image
  build, and the third needs an exception that was never recorded, so none is taken while the
  task is closed. The bundled difficulty step stays unbuilt for the same reason, and it would also
  need the private set regenerated. README only; the files that ship are unchanged and still
  package to `54fdc3aa5cbf`.
- Later again: the review items that need neither an image build nor a new private set are now
  in the files as well. The isolation report left the reference (`solution/isolation_check.py`
  and the report block of `solve.sh`): it tests the task rather than being part of the
  reference, so it is kept with the private material, and `solution/marks.json`, which only the
  report read, is no longer staged. The difficulty text in `task.toml` no longer says that one
  wrong value flips an order, and no longer counts the CPU budget as difficulty. One checking
  fix: the 1,500 s limit for the whole set now charges only the predictor's own attempts (each
  from its start to the removal of what it left), never the checking program's own steps or an
  attempt the checking machine failed to start, so a slow checking machine cannot turn into
  unanswered batches. Checks: ruff 0.17.6 check and format clean; dry run 50 of 50; wording 0
  findings; the set loop run with a stand-in runner (20 of 20 batches at 10 s per attempt; 4 run
  and 16 skipped at 400 s per attempt; a launch fault twice writes no reward). The files that
  ship now package to `806f2e98586b` (72 files), not uploaded. Still not built, because the task
  is closed: the bundled difficulty step, the model's source out of the bundle (H14), the
  self-check command in the working image, and the wider isolation scan and hostile-predictor
  run (both need a platform run of a new version).
