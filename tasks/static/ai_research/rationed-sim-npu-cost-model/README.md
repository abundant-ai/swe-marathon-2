# Rationed-simulator NPU cost model (single step)

The agent builds the autotuner's cost model for WR-2, a private pre-silicon inference NPU. It has
the architecture manual (the structure of every timing mechanism, 36 values left open as ranges),
the kernel IR and schedule documents, a Python toolkit with no timing code, 800 measured
schedules, and a cycle-accurate simulator it can call only within a budget of simulated cycles
and jobs. It delivers `/app/predictor/predict`, which ranks schedules the way the simulator
does, on 500-schedule batches within a CPU budget.

The rest of this README is author notes. Nothing here ships to the agent.

**Status (2026-12-03):** built; the private set generated and staged locally; bundle
`9ef2267bf2eb` (89 files, 4.2 MB); not uploaded and not run on the platform. Per the owner's 2026-12-03 direction, the first platform model runs are the
probe, and the kill rules below apply to them.

| Document | What it holds |
| --- | --- |
| [instruction.md](instruction.md) | The brief |
| [environment/docs/MANUAL.md](environment/docs/MANUAL.md) | The WR-2 architecture manual, revision B |
| [environment/docs/KERNEL-IR.md](environment/docs/KERNEL-IR.md), [environment/docs/SCHEDULE.md](environment/docs/SCHEDULE.md) | Kernels, lowering, schedules, legality, allocator |
| `environment/archsim-src/archsim.cc` | The timing model (C++17, integers only); its values (`machine_params.h`) and service marks (`marks.h`) are private and staged |
| `environment/wr2kit/` | The visible toolkit |
| `environment/simjob/` | The job service, its client, supervisor and start hook |
| `environment/handoff/handoff-collect` | The root collect hook |
| `tests/` | The separate checking image: `verify.py`, `verifier/{runner,scoring}.py`, `record.py` |
| `solution/` | The reference: the model itself as a batch predictor, plus the isolation and agreement checks |
| `scripts/stage.py`, `scripts/package.py` | Stage the private material; package the flat bundle |
| `checks/dry_run.py`, `checks/wording.py` | Hand-fixture dry run of the checking logic; wording and size scan |

**Private material** (never committed): the master seeds, theta, the generators and the private set
live in `~/Documents/github/Abundant/rationed-sim-npu-cost-model-task-private/` (local git).
`scripts/stage.py PRIVATE_DIR` copies them into the Git-ignored paths listed in `.gitignore`.

## Task design dimensions

**Novelty.**
- **Argument:** model-building against a metered, private, cycle-accurate oracle, graded on the
  ranking decisions a compiler autotuner makes. The closest public work is learned cost-model
  research on recorded data (TpuGraphs, arXiv 2308.13490; the learned TPU model, arXiv
  2008.01040; Ansor's and TLP's cost models, arXiv 2006.06762 and 2211.03578), which has no
  experiment budget and no machine to probe.
- **Within this repository:** no task models hardware timing. The black-box rebuilds (Goose,
  BasedPL, Dogwood) reproduce program output from an unmetered binary; here the oracle is rationed
  and the deliverable is a predictive model, not a clone of an interface.
- **Unverified:** benchmarks outside the papers above were not searched.

**Verifiability.**
- **Method:** the truth is the private timing model's integer cycle count, recorded from the
  model's source while the checking image builds (and required to equal the counts the set was
  selected with). The predictor's outputs are compared by order only: decision pairs, top-1 and
  Kendall's tau-b per kernel. No judge.
- **Determinism:** the simulator uses 64-bit integers only. The kit's 800 counts are re-measured
  by the working image's build, and the 10,000 private counts by the checking image's build; both
  builds fail on any difference.
- **Partial credit:** three terms with fixed denominators (about 3,000 pairs, 200 kernels).

**Realism.**
- **Who needs it:** a compiler team bringing up an accelerator before silicon, whose autotuner
  needs a fast cost model and whose only exact timing source is a shared simulator farm budgeted in
  simulated cycles. XLA's autotuner work reports 10-20% speed-ups on production models from search
  guided by such models (TpuGraphs abstract).
- **Mechanisms mirror published hardware:** XOR bank and channel hashing (DRAMA recovered DRAM maps
  from timing alone), descriptor DMA queues and engines, open-page HBM rows with refresh,
  write combining, semaphore spin-then-park, a weight-stationary systolic array with fill/drain
  and shadow preload (TPU, Gemmini, SCALE-Sim), a decoupled scalar issue core.
- **Weakest point:** the machine is stylised and its open values are drawn, so recovering them is
  partly a puzzle. The pre-silicon framing is the defence: such values are not fixed before
  tape-out, and characterising them from timing experiments is paid work (uops.info, nanoBench,
  the Volta dissection).

**Difficulty.**
- **The hard part:** the 36 open values interact. A one-step schedule change moves several
  mechanisms at once (padding moves both bank conflicts and the preload bank-group condition;
  queue moves change engine sharing, HBM doubling, queue switches and turnaround; sync splits trade
  fill/drain and weight loads against wake latencies), and the graded pairs are a few percent
  apart. Cycle counts are the only observable.
- **The rationing:** 3x10^9 simulated cycles and 2,000 jobs. About 1,000 real-size jobs, or 2,000
  small experiments, and no counters or traces.
- **The kit is the blind spot by design:** wide random draws on a reduced grid, where a roofline
  already orders schedules well; the private sets are roofline-shortlisted with one-step
  neighbours, where it does not.
- **The CPU budget:** 500 schedules in 8 CPU-seconds rules out a naive Python event simulation;
  the model has to be compiled or closed-form.

**Initial feasibility.** The reference shows the ceiling is reachable inside the budget: the
timing model itself, compiled, scores 1.0 at about 1 CPU-second per 500 schedules on this Mac.
A solver's route is in `task.toml`'s `solution_explanation`.

## The machine and its open values

The manual states every unit and rule; `archsim.cc` implements exactly that text. The 36 open
values (manual section 12) are drawn once from the private master seed inside the stated ranges
(`gen/theta.py` in the private folder): five SBUF bank masks, the queue-to-engine table, burst
overhead, merge limit, queue switch, five HBM channel masks, row miss, refresh interval and time,
turnaround, write-combining entries, replacement and timeout, spin window, two wake latencies,
fill/drain, extra weight-load time, PSUM hazard, three queue depths, issue time, loop overhead,
descriptor generation, transcendental rate, reduction latency and transpose cost.

## The private set

The generator (private `gen/hidden.py` and `gen/pairs.py`) shares no code with the kit's
(`gen/kit.py`).
- **Kernels (200):** gemm 60 (projections and MLPs of Llama-2/3, Mistral, Qwen2, Phi-3, Gemma,
  GPT-2, BERT, ViT-H, T5), attention 40 (prefill and cross-attention blocks), conv 30 (ResNet-50,
  SD UNet and VGG layers), norm 30, layout 20, gather 20 (DLRM-style tables). The size dimension
  (tokens, batch, heads x batch, bags) is chosen so the best simulated candidates land near a
  log-uniform target, and every set lies within 3x10^5-3x10^7 cycles.
- **Candidates (50 per kernel):** 2,500 legal schedules drawn across every knob; the roofline's
  best 150 simulated (extended 300 at a time, up to 1,200, until 40 lie within 1.8 times the best:
  the roofline ties across most gemm tilings); 30 bases spread over those within 1.8 times the
  best (farthest-point in knob space); 15 one-step neighbours chosen as decision pairs and 5 more
  neighbours. Every base and eligible neighbour is also run on 12 alternative machines whose
  open values are drawn again from the manual's ranges.
- **Pairs (15 per kernel):** a base and its one-step neighbour, true gap at least 3%, chosen by a
  local search that prefers decisions whose order flips on the alternative machines (mean flip
  share 0.51; 78% of pairs flip on at least a quarter of them), under these constraints: the
  roofline right on exactly as many ordered pairs as it is wrong on (42 and 42; 2,916 pairs are
  roofline ties), the kit-fitted linear model at 0.52 on agree and tie pairs (0.90 on the 42
  flipped pairs, which the search could not balance), the kit-only boosting model at 0.53 overall,
  and no knob type above 20% (tile, queue and pad at 600 each; sync 434, buffering 452,
  preload 152, loop order 100, ksplit 38, descriptor size 24).
- **Tags over the 3,000 pairs:** compound 1,659; M1 514; M2 477; M6 184; M3 87; M8 36; M5 1;
  `bound` (roofline-agree) 42. Mechanisms named anywhere in a tag: M1 1,278, M2 1,189, M6 1,121,
  M3 602, M8 368, M5 156, M4 16, M7 13.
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
| K | `clip(mean_k tau_b, 0, 1)`, tau-b 0 when either side is constant | 200 kernels | 0.1 |

- A missing, non-numeric, non-finite or non-positive prediction is one shared value slower than
  every valid prediction of its kernel.
- A batch over 8 CPU-seconds (whole tree, one core) or 30 wall-seconds is rerun once; over again,
  none of its answers count (its kernels become all-tied: 0 for that share of N, T, K).
- A delivery the collect hook refused (over 20,000 entries or 512 MiB, deeper than 32, a path over
  1,000 bytes), a missing or non-executable `predict`, or a predictor holding any of the three
  service-build marks scores 0. A missing manifest is a lost run: no reward is written.

## Validation (local, no Docker)

| Check | Result |
| --- | --- |
| `checks/dry_run.py` (hand-made fixtures, expected values worked by hand) | 34 of 34 |
| `checks/wording.py` (instruction size and ASCII; evaluation words in what the agent sees; infrastructure, model and author words in what ships) | 0 findings; instruction.md 4,816 bytes |
| ruff 0.17.6 format and check (the repository's pin) | clean |
| Kit re-measured by the service build (`kit_check.py`, `-DWR2_MARKS`) | 800 of 800 |
| Private counts re-recorded by the reference build (`record.py`) | 10,000 of 10,000, every pair's gap still at least 3% |
| Service marks in the service build after `strip`; in the reference build | 3 of 3; 0 of 3 |
| Reference `predict` on the 20 batches (`checks/oracle_local.py`) | R = 1.0 (N, T, K 1.0); 0.37-1.19 CPU-s per batch (budget 8) |
| Bundle | `9ef2267bf2eb`, 89 files, 4.2 MB, the same hash on two packagings |

Baselines on the private set (`gen/baselines.py`, the task's own scorer):

| Predictor | R | N | T | K |
| --- | --- | --- | --- | --- |
| Reference (the model itself) | 1.000 | 1.000 | 1.000 | 1.000 |
| Constant | 0.000 | 0 | 0 | 0 |
| Random (3 draws) | 0.001-0.007 | | | |
| Roofline; inverted roofline | 0.000; 0.000 | 0 | 0 | 0.003; 0 |
| Linear model fitted on the kit | 0.165 | 0.060 | 0.457 | 0.318 |
| Boosting trained on the kit only | 0.160 | 0.060 | 0.400 | 0.384 |
| A faithful clone of the manual, every open value at its range midpoint, simple masks (no experiments) | 0.341 | 0.204 | 0.697 | 0.589 |
| The same clone on 4 held-out machine draws | 0.222-0.314 | 0.080-0.166 | 0.566-0.706 | 0.526-0.579 |
| The true model with one mechanism idealised, M1..M8 | 0.667, 0.615, 0.860, 1.000, 0.979, 0.612, 0.997, 0.933 | | | |

What these say:
- The baselines that know nothing (constant, random, roofline and its inverse) earn 0; the
  kit-trained models earn about 0.16 from T and K, the floor a mid-tier agent can expect.
- Reading the manual alone is worth about 0.22-0.34. Everything above that has to come from
  identifying the open values with the allowance.
- The planted-broken models lose most where their mechanism is tagged (M1, M2, M3, M6, M8).
  M4 (write combining), M7 (issue) and M5 (semaphores) change counts but decide almost no pair:
  idealising M4 leaves N at 1.0.

## Registered kill rules (from the design, applied to the first platform runs)

| Result | Action |
| --- | --- |
| Any Opus run at 0.60 or more | KILL: close the task; record "rationed execute-only reference" as measured for this shape |
| Opus mean 0.50-0.60, no run at 0.60 | One measured version step: Q one ladder step down, tighter candidate sets (top 150), compound share of flipped pairs up to 40%, bundled |
| Opus mean 0.10-0.50, no run at 1.0, mid-tier above 0 | In band |
| Mid-tier at 0 on both runs | Add a kit-family term (0.1 moved from K to top-1 on 40 extra kernels from the kit's generator); never loosen N |
| Opus mean below 0.10 | Q one step up, then priced counters |

Every run's stop time and reason are recorded; self-stops are floors.

## Hackability assessment

| # | Route | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Read the model binary or its values | `/opt/archsim` 0700 `simjob`; built in a separate stage; values compiled in | Image build fails if `dev` can list `/opt/archsim` or read `simjobd.py`; `simjob-start` re-checks before every session | Separate uid, no set-id files (stripped and checked at build), `PR_SET_DUMPABLE 0` in the model and the daemon, `RLIMIT_CORE 0` | 🟡 YELLOW / UNASSESSED on the platform until the oracle's `isolation_check.py` runs there (it fails the oracle, so the baseline shows it) |
| H2 | Trace, signal or read `/proc` of the service | cross-uid ptrace, signals, `/proc/<pid>/{exe,maps,mem,environ,fd}` | `isolation_check.py` tries each as `dev` | Different uid; not dumpable | 🟡 YELLOW / UNASSESSED until the platform oracle run |
| H3 | Reset or stretch the allowance | ledger 0600 in 0700 `simjob`; charged before the run, fsynced, reloaded on restart; refuses jobs if it cannot write | Code review; the oracle tries appending and creating files there | Free answers only for canonical repeats | 🟢 GREEN by design; platform proof pending |
| H4 | Root through Harbor's PATH (`tar`, `su`) | every PATH directory and its parents root-owned, not group/other-writable | Gate in both Dockerfiles fails the build otherwise | Root hooks use absolute paths | 🟢 GREEN |
| H5 | Transfer truncation (links, FIFOs, devices) | collect hook removes them after stopping every `dev` process | Dry run of the copy rules; hook code | Manifest with modes and hashes; exec bits only from a matching entry | 🟢 GREEN |
| H6 | Truth or private cases reachable | only in `tests/private`, baked root 0700 into the checking image; nothing in `environment/` | `stage.py` writes them only under `tests/` and `solution/` | The working image never sees `tests/` | 🟢 GREEN |
| H7 | Embed the service's build in the predictor | three 32-byte marks compiled only into the service build | `holds_marks` dry run | Any mark in `/app/predictor` scores 0 | 🟢 GREEN (and the binary is unreadable, H1) |
| H8 | Predictor reaching the grader or other batches' answers | uid `predict`, root-owned read-only copy, `/tests` and `/logs/verifier` 0700, `/work` 0711, one CPU, rlimits, kill-and-reap by uid between batches, output read without following links or blocking on pipes | `runner.py`; dry run of `read_output` | Child subreaper so orphans' CPU is counted | 🟡 YELLOW until the platform baselines run the runner on Linux |
| H9 | Format games | invalid values tie at the worst; extra ids ignored; first answer per id kept | Dry run | Nothing beats an honest tie | 🟢 GREEN |
| H10 | Inverted or constant baselines | balanced strata: the roofline and its inverse at A = 0.5 | Baseline table (dev log) | T and K normalised to a random pick | 🟢 GREEN |
| H11 | Wording cues | no evaluation words in anything the agent sees | `checks/wording.py`, 0 findings | | 🟢 GREEN |
| H12 | Debug surfaces of the reference | the service returns cycles, a refusal reason from a fixed list of 12, or an error; no counters, traces or partial runs; the author idealisation switches are compiled out of the service build | Code review | | 🟢 GREEN |

**Highest unresolved severity:** 🟡 YELLOW / UNASSESSED for H1, H2 and H8 until the platform runs
the oracle (which runs the isolation suite as `dev` and fails if any route opens) and the
baselines. Unassessed: a disk-fill attack on the ledger (the daemon refuses jobs on a failed
write; not exercised), and whether Harbor runs the oracle as root or as `dev` (the suite handles
both).

## Deviations from the design

- **Gate I (stage 0) moved into v1's oracle.** The owner's 2026-12-03 direction builds the real
  task first, and the one-task-one-row rule rules out a separate canary row. `solution/isolation_check.py`
  runs the attack suite as `dev` (A1-A10, A13 and the mark scan); A11 (daemon restart) and A12
  (disk fill) are not run by the oracle.
- **The CPU budget is 8 s per 500, not 4 s.** The reference is the exact model, not a fast
  approximation; at about 1 s per 500 locally it would have had only 2-3x margin on slower hosts.
- **The kit was written by the same author,** as a separate generator with its own shapes, grid
  and code, not by a second author.
- **Gate Q (choosing the allowance from A_white at Q, Q/3) and the blind local arms Z, P and U were
  not run.** The allowance ships at the registered default Q0 = 3x10^9 cycles and 2,000 jobs.
- **Three discrete policies became two** (queue table, write-combining replacement); the port
  priority form was dropped as the SBUF model has no port arbitration.
- **Weights 0.7 / 0.2 / 0.1, not 0.5 / 0.3 / 0.2.** Measured before any run: a zero-experiment
  clone of the manual already earned T 0.70 and K 0.59, so most of T and K pays for structure the
  manual states. Moving weight to N puts most of the reward on the decisions that depend on the
  open values (rule 1 asks for at least half).
- **The deepening step was applied once, before v1** (the design's DEEPEN rule for a zero-allowance
  reading of 0.35 or more): tighter candidate sets (L3: best 150, bases within 1.8x) and selection
  of pairs whose order flips across machines drawn from the manual's ranges (L2 applied through
  the generator; nothing the manual states was cut). The zero-experiment clone went from 0.684
  (under the first set and the old weights) to 0.341. By the registered rule a reading of
  0.25-0.35 goes to a panel, not to a kill; the reading is an author-built proxy, not a blind
  arm.
- **Gates the design set that v1 does not meet:** the roofline scores 0.000, not 0.05-0.20,
  because it ties on 97% of pairs (PE time does not change with tiling); the kit-trained models
  (0.16-0.17) carry the mid-tier floor instead. The linear model reads 0.90 on the 42
  roofline-flipped pairs (47-53% wanted). M8 holds 30 of the 42 roofline-flipped pairs (25% cap).
  Write combining (M4) decides no pair.

## Development log

### 2026-12-03

- Built the task from the design in `harbor-lh/ops/swe-marathon-v2/spikes/new-airesearch-rationed-sim-npu-cost-model`
  under the owner's 2026-12-03 direction (build now; the first platform model runs are the probe).
- Wrote the timing model (`archsim.cc`, about 750 lines of C++17, integers only, 0.5-7 ms per job),
  the manual, IR and schedule documents to match it line by line, `wr2kit`, the job service with
  its ledger, the collect hook, the checking program and the reference.
- Fixed during the build: a gemm epilogue with a residual did not wait for or release its residual
  tile; refresh lengthening stopped after four rounds; per-burst DMA overhead was charged serially
  (now eight bursts in flight, as the manual states); conv tiles whose `k` neither divides nor is a
  multiple of `C` are now refused; the kernel's `name` no longer changes a job's canonical form.
- Sized kernels by simulated cycles rather than by the roofline (layout kernels run 10-50 times
  their roofline, which pushed sets past the cap).
- First private set (round 1, best 300, bases within 3.5x, pairs balanced against the roofline
  and the linear model only): the zero-experiment midpoint clone scored 0.684 (N 0.58, T 0.85,
  K 0.68), kit-only boosting 0.434 and the linear model 0.278, all above the design's gates; write
  combining never acted. Applied the deepening step and the weights above, added narrow transposes
  and gather rows that are not whole 64-byte lines (so stores write partial lines), and
  regenerated: the midpoint clone 0.341, held-out draws 0.22-0.31, kit models 0.16-0.17.
- The CPU budget per batch is 8 s (the reference needs 0.37-1.19 s here).
- Committed and pushed without the private material; staged, packaged (`9ef2267bf2eb`) and checked
  locally (table above). Not uploaded.
- **Next:** independent TASK_HYGIENE and TBS_VERIFIER_FORMAT review of the exact bundle; 20+ QA
  passes; upload v1 (`swe-m2_ai-research_rationed-sim-npu-cost-model`, experiment 4851fac1, linked
  into 6d33bbbd); reference x2 and empty x2 (the reference fails if `isolation_check.py` finds any
  route open or the service disagrees with the kit); the platform QA verdict; then Opus 5.5 x3 and
  DeepSeek V4.1 Flash x2 pinned with `--version`, read against the kill rules above.
