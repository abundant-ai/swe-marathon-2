# Rationed-simulator NPU cost model (single step)

The agent builds the autotuner's cost model for WR-2, a private pre-silicon inference NPU. It has
the architecture manual (the structure of every timing mechanism, 36 values left open as ranges),
the kernel IR and schedule documents, a Python toolkit with no timing code, 800 measured
schedules, and a cycle-accurate simulator it can call only within a budget of simulated cycles
and jobs. It delivers `/app/predictor/predict`, which ranks schedules the way the simulator
does, on 500-schedule batches within a CPU budget.

The rest of this README is author notes. Nothing here ships to the agent.

**Status (2026-12-03):** built; the private set generated and staged locally; not uploaded and not
run on the platform. Per the owner's 2026-12-03 direction, the first platform model runs are the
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
- **Candidates (50 per kernel):** 2,500 legal schedules drawn across every knob, the roofline's
  best 300 simulated, 30 spread over those within 3.5 times the best (farthest-point in knob
  space), 15 one-step neighbours chosen as decision pairs and 5 more neighbours.
- **Pairs (15 per kernel):** a base and its one-step neighbour, true gap at least 3%, chosen by a
  local search so the roofline is right on exactly as many ordered pairs as it is wrong on, the
  kit-fitted linear model sits at 47-53% within each roofline stratum, and no knob type exceeds 20%.
- **Tags:** for each pair, the single mechanism whose ideal form alone reverses its order
  (`archsim` built with `-DWR2_ANALYSIS`, run with `--ideal=N`), else `compound`.
- **Ids and batches:** every candidate gets a random id; kernels are renamed `k000`-`k199`; 20
  batches of 10 kernels, lines shuffled.

## Reward

`R = 0.5 N + 0.3 T + 0.2 K` (`tests/verifier/scoring.py`).

| Term | What | Denominator | Weight |
| --- | --- | --- | --- |
| N | `clip(2A - 1, 0, 1)`, A the mean over pairs of 1 (right order), 1/2 (equal predictions), 0 | the pairs (fixed at selection) | 0.5 |
| T | `clip(sum_k (q(pick_k) - mean q_k) / sum_k (1 - mean q_k), 0, 1)`, `q = best / cycles`, a tie at the predicted minimum earns the tied mean | 200 kernels | 0.3 |
| K | `clip(mean_k tau_b, 0, 1)`, tau-b 0 when either side is constant | 200 kernels | 0.2 |

- A missing, non-numeric, non-finite or non-positive prediction is one shared value slower than
  every valid prediction of its kernel.
- A batch over 8 CPU-seconds (whole tree, one core) or 30 wall-seconds is rerun once; over again,
  none of its answers count (its kernels become all-tied: 0 for that share of N, T, K).
- A delivery the collect hook refused (over 20,000 entries or 512 MiB, deeper than 32, a path over
  1,000 bytes), a missing or non-executable `predict`, or a predictor holding any of the three
  service-build marks scores 0. A missing manifest is a lost run: no reward is written.

## Validation (local, no Docker)

See the development log for the numbers.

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
