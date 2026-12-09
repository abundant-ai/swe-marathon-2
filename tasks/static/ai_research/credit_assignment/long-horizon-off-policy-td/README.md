# Long-horizon off-policy TD with function approximation

A single-step static research task. The candidate designs an off-policy
multi-step value-learning algorithm with linear function approximation that:

- converges for any behavior policy, including the known divergence
  counterexamples;
- comes with a proved bound relative to the best approximation the features
  allow;
- carries credit across long off-policy delays faster than the existing
  stable learners.

The candidate delivers the learner behind a fixed interface, a paper with
proofs, and reproducible experiments. The brief lists five requirements in
priority order, so the same task rewards a few hours or several days of work.

Status: **verifier and judges built; judge calibration and full reference
calibration pending**. The candidate library
[`common/credit_lab`](common/credit_lab/README.md), the agent image,
`task.toml`, the automated verifier with its hidden ladder generator, the
theory and report judges with a golden set, the calibration scripts, and a
packaging script exist and have local checks. The judges have not yet been run
against a real model, so their calibration is pending (no OpenAI key in the
development container). There is no oracle. No Harbor or Oddish run has been
made; any Oddish submission waits for the user's review.

This task grew out of the earlier `trace-operator` proposal in this folder. On
2026-12-05 the user chose proposal Q1, function approximation plus long-horizon
credit assignment, kept as a single step. The folder was renamed. The tabular
trace-operator task now forms priority items 1 and 2.

## Design decisions

- **The candidate owns the whole learner, not just a target rule.** With
  function approximation, stability depends on the update (gradient
  corrections, emphatic weighting, target networks), not only on the return.
  So the interface is `make_learner(spec, mode)` with `update(episodes)` and
  `q_values(features)`. One-hot features make the tabular case a special case
  of the same interface.
- **Sparse features.** Episodes carry each state-action pair's features as at
  most 64 `(index, value)` pairs, not dense vectors. Long tabular corridors
  need tens of thousands of one-hot dimensions, and dense `(T+1, A, d)`
  arrays would take gigabytes per batch. With the sparse format, d goes up to
  about 50,000 and a batch of 16 episodes of 2,000 steps stays under 40 MB.
- **Values must be linear in the features.** This keeps the best
  approximation θ̄ and the error bound exactly computable. Nonlinear
  approximation is out of scope for grading. The paper may discuss it.
- **The error norm is the behavior distribution d_μ, and it is public.** It is
  what the data observe, and it gives one excess-error metric for tabular and
  linear features. Other weightings, such as emphatic or on-policy ones, could
  be argued for. A candidate whose bound is natural in another norm still has
  to report in this one.
- **Fair comparison without a fixed learner.** The verifier tunes each
  reference learner on separate tuning seeds over a per-family grid. The
  candidate uses one configuration everywhere. This favors the baselines,
  which is deliberate: a gain has to survive their best tuning.
- **Finite environments only.** Exact Q^π, Q*, θ̄, and the optimal return come
  from dynamic programming and weighted least squares. No reference solution
  is needed to score a submission.
- **Lost from the trace-operator design:** the exact expected-operator
  contraction check. The candidate's learner need not expose an operator, so
  stability is now checked by measured runs and adversarial search (see
  Verifiability).
- **Time budget.** Not stated in the brief. The agent timeout in `task.toml`
  is the scaling knob (see the next section).

## Difficulty scaling

The user requires the difficulty to scale from hours to days of agent effort,
with more effort earning more credit.

| Priority item in the brief | Work | Rough effort | What earns credit |
| --- | --- | --- | --- |
| 1. Working learner | Interface, tests, reproducing the references | hours | Contract gate; parity on easy instances |
| 2. Tabular case | Safe tabular method that beats Retrace and RBIS on long delays | ~1 day | Tabular part of the stability suite; tabular ladder |
| 3. Linear stability and bound | Converges on counterexamples and adversarial instances; proved bound | 1–2 days | Stability score; theory |
| 4. Long-horizon credit with linear features | Stable and faster on the delay ladder | 2–3 days | Accuracy terms on the hard end of the ladder |
| 5. Control | Proof or a precise characterization; greedy return | 1+ day | Control term; theory |

Three mechanisms make this work:

- **An instance ladder.** Hidden instances run from short delays with expressive
  features, where a well-tuned reference nearly succeeds, to delays of
  1,000–2,000 steps with aliased features and heavy distractors.
- **Separate terms.** Each priority item has its own evidence and its own
  share of the reward.
- **Uncapped relative metrics.** Improvement over the strongest reference is
  measured on a log scale, capped only near zero excess error.

The brief's "keep the deliverables consistent after each item" makes stopping
early produce a coherent partial result rather than a broken one.

**Validation (planned).** Trials at about 2 hours and 12 hours. Oddish caps one attempt at 23 hours
including build and grading, so the agent budget is 12 hours (see the dev log entry "agent budget
cut to 12 hours"); the multi-day end of the table above is out of reach in one trial. Reward
should rise with budget. If it flattens early, the ladder is too easy; if it
stays near zero, too hard. The effort column above is a guess until then.

## credit_lab status

`common/credit_lab/` is the library the candidate receives at `/app/credit_lab`.
It is also the planned basis of the verifier's own copy. Its runtime
dependencies are in [`environment/pyproject.toml`](environment/pyproject.toml)
(NumPy, SciPy). Run the local checks from `environment/` with
`uv run --frozen pytest -q ../checks`.

| Part | Modules | State |
| --- | --- | --- |
| Data contracts | `types.py` (`Episode`, `EnvSpec`, `Learner`) | Built |
| MDPs and instances | `mdp.py`, `features.py` | Built: sparse transitions with K successors; one-hot, tile, random, and aliased features |
| Families | `envs/` | Built: `key_door`, `umbrella`, `discount_chain`, `sparse_random`, and `counterexample` (`baird`, `two_state`, `kolter`, `random_counterexample`) |
| Exact solvers | `exact.py` | Built: Q^π, Q* (policy iteration), occupancy d_μ, best fit θ̄, the off-policy TD(0) system, excess error |
| Data and runs | `sampling.py`, `runner.py` | Built: batched episode sampling; evaluation and control curves |
| References | `references/` | Built: Q(λ), Tree-backup, Retrace, truncated IS, RBIS, GQ(λ)/TDC, emphatic Q(λ), off-policy LSTD(λ), target-network learner |
| Hidden ladder, verifier, agent image | — | Not started |

**Measured on 2026-12-05, local CPU, single process.** These are informal
timings from one run each, not benchmarks.

| Instance | d | k | Steps per batch | Exact truth | Retrace | RBIS | GQ |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `key_door` L = 1,000, tile | 16,384 | 8 | 16,828 | < 0.1 s | 23 µs/step | 40 µs/step | 117 µs/step |
| `key_door` L = 2,000, one-hot | 32,016 | 1 | 33,585 | 0.1 s | 32 µs/step | 40 µs/step | 205 µs/step |
| `sparse_random` S = 5,000, random | 192 | 32 | 16,000 | 0.2 s | 15 µs/step | 62 µs/step | 24 µs/step |

At these rates a one-million-step run takes about 30 s for the trace
learners and 2–4 minutes for GQ. The sweep cost in the workload estimate is
therefore driven by run counts, not by the library.

**Observed reference behavior (single seeds; indicative only).**

- On a tabular 30-step `key_door` (30,000 steps): RBIS reached 0.004 excess
  error, Retrace 0.017, Tree-backup 0.19, and emphatic Q(λ) 0.20. GQ(λ = 0.5)
  was still at 0.57. Off-policy LSTD was at 0.001 from the first checkpoint.
- On Baird and the two-state example, semi-gradient Q(0) and Retrace diverged.
  GQ stayed finite but barely moved in 200,000 steps. LSTD reached Q^π on Baird
  and its (poor) TD fixed point on the two-state example. Emphatic Q(λ) grew
  without bound at α = 0.001, as its high-variance follow-on trace predicts.
  The target-network learner diverged on the two-state example.
- GQ(0) is about ten times slower than TD(0) even on a nearly on-policy
  tabular instance, but still converges monotonically over 1.5M steps. This
  fits the known (1−γ)² conditioning of gradient-TD methods, and it is the gap
  between stability and speed that the task asks candidates to close.

These observations support the task premise: the fast trace methods
diverge on the counterexamples, and the stable methods are slow on long delays.
They are not yet the planned validation runs, which need multiple seeds,
tuned step sizes, and the hidden ladder.

## Task design dimensions

### Novelty

**Design argument.** The task asks for a new algorithm that must be stable
under the "deadly triad" (off-policy data, bootstrapping, function
approximation) and fast at long-horizon credit assignment at the same time.
A proof must match the code, and grading uses exact ground truth on held-out
and adversarially generated instances. Published work mostly treats the two
goals separately.

| Comparison | Overlap | Difference and why it matters |
| --- | --- | --- |
| Prior art the candidate must go beyond: GTD2/TDC and GQ(λ); emphatic TD; target-network TD ([Zhang et al.](https://arxiv.org/abs/2101.08862), [Che et al. 2024](https://arxiv.org/abs/2405.21043)); [off-policy n-step TD with linear features (2025)](https://arxiv.org/abs/2502.08941); [Retrace](https://arxiv.org/abs/1606.02647); [Daley et al. 2021](https://arxiv.org/abs/2112.12281) and [2023](https://arxiv.org/abs/2301.11321) (RBIS) | Each solves one half: stability with linear features, or long safe traces in the tabular case. The 2025 n-step analysis links the two: larger n stabilizes. | All are provided as references, so restating one earns only parity. Combining stability with fast long-delay credit is the open part. |
| [MLS-Bench](https://arxiv.org/abs/2605.08678) (2026) | **Closest benchmark shape**: improve one ML component and show the gain generalizes across controlled settings | Abstract only. As far as known, it requires no proof and has no exact ground truth or adversarial stability search. |
| [MLGym](https://arxiv.org/abs/2502.14499) (Meta 2025) | RL tasks with baselines to improve | Its authors report that agents mostly tune hyperparameters. Here references are retuned per family by the verifier, which neutralizes that route. |
| [ResearchGym](https://arxiv.org/abs/2602.15112), [AIRS-Bench](https://arxiv.org/abs/2602.06855), [EXP-Bench](https://arxiv.org/abs/2505.24785), [PaperBench](https://arxiv.org/abs/2504.01848), [RE-Bench](https://arxiv.org/abs/2411.15114) | Research tasks, some RL, with measured outcomes | They reproduce or extend published results, or optimize one empirical score. Here the target result is unpublished, and theory is checked against measurements. |
| [`harness_optimization/orange`](../../harness_optimization/orange/README.md), [`strawberry`](../../harness_optimization/strawberry/) | Other AI-research tasks in this repository | LLM application harnesses. No RL, theory, or algorithm design. |

**Unverified.** Deep SWE, Frontier SWE, Multi-Step SWE, and SWE-Marathon v1
have not been checked. The external comparisons rely on abstracts and search
snippets. No exhaustive novelty claim is made.

**Next validation.** Read MLS-Bench's RL tasks in full; search the SWE
collections for RL-theory tasks.

### Verifiability

Every quantity is computed against exact ground truth, so no reference
solution is needed. Five kinds of evidence:

1. **Contract.** Interface, linearity, determinism, isolation, memory, and
   time. Linearity is checked by fitting θ from `q_values` on random features
   and confirming exact reproduction.
2. **Stability.** A suite of fixed counterexamples (Baird, Tsitsiklis–Van Roy,
   Kolter, randomized variants) plus instances found at evaluation time by a
   black-box search for instances where the submitted learner diverges. The
   search covers small MDPs, feature maps, and policy pairs, scored by weight
   growth and excess error. A case passes if the weights stay bounded and the
   final excess error is at most twice that of the best convergent reference,
   plus a tolerance.
3. **Accuracy on the instance ladder.** Excess error under the d_μ norm against
   exact θ̄ and Q^π, as area under the curve over environment steps. Compared
   with the best reference tuned on that family.
4. **Control.** Greedy return relative to the exact optimal return.
5. **Theory.** A calibrated judge rates the proofs and whether they describe
   the implemented learner. A mechanical check compares the claimed bound
   (C, ε) with the measured ratio on every evaluated instance. A violation
   cancels the agreement factor.

**Evidence limits.**

- A stochastic learner can pass a finite stability suite and still diverge
  elsewhere. The adversarial search narrows this but cannot prove stability.
  The proof is the real guarantee, and the judge is not a proof checker.
- The accuracy terms depend on the step budget and on the reference tuning
  grids.
- The excess-error metric is fixed to the d_μ norm. A method that is good in
  another norm is scored in this one, and the brief says so publicly.

**Next validation.**

- Confirm the stability suite rejects known-divergent learners (off-policy
  semi-gradient TD(λ) on Baird, Q(λ) with a large λ) and accepts GTD2/TDC,
  emphatic TD, and LSTD.
- Confirm the adversarial search finds divergence for semi-gradient TD within
  its compute budget.
- Measure run-to-run variance of the accuracy terms.

### Realism

Off-policy learning with function approximation and long delays is the
everyday setting of replay-based and offline RL. Divergence and slow credit
propagation are the two failure modes practitioners fight with target networks,
n-step returns, and clipping heuristics. A researcher who resolves both with a
guarantee has a publishable result. The workflow is the real one: reproduce
baselines, find where they break, design, prove, then run fair experiments with
ablations and honest negative results.

**Uncertainty.** Linear approximation is narrower than deep RL. That is
deliberate, for exact ground truth, but transfer is left to the paper's
discussion.

### Difficulty

- **Frontier research and theory.** Stability results for off-policy TD with
  linear features need care: two-timescale analysis, emphatic weightings, or
  regularization. Making them also fast on long delays is open.
- **Coherence between theory, code, and measurements.** The stated bound is
  checked against the measured ratios on every instance, so a hand-waved
  constant fails.
- **Adversarial thinking.** The candidate has to search for its own method's
  failure modes, as the brief asks, or the verifier's search will find them.
- **Experimental judgment.** The trade-offs between variance, bias, and
  stability shift across the delay, ε, noise, and aliasing axes. Fair tuning
  of eight reference families is substantial work.
- **Long horizon.** The priority list spans roughly a week of work, with real
  dependencies: the linear-feature design must preserve the tabular
  guarantees.

**Workload estimate (provisional).** About half a day to reproduce the
references. About a day for the tabular item. Two to three days for linear
stability and its proof. Two to three days for long-horizon credit with linear
features, including sweeps. One day for control, the paper, and ablations.
Total: about six to eight agent-days for the full list. It needs trial
refinement and depends on the speed of `credit_lab`, which is not built yet.

### Initial feasibility

**Rough solution hypotheses.**

- *Gradient-corrected long traces.* Combine a TDC- or GTD2-style gradient
  correction, which gives convergence for any trace that keeps the operator a
  contraction, with RBIS-style trajectory-aware traces that stay long under
  distractor actions. The convergence proof follows the two-timescale
  GQ(λ) analysis. The bound follows from a contraction of the multi-step
  operator in a suitable norm.
- *Long returns as a stabilizer.* Use the 2025 result that large n stabilizes
  off-policy n-step TD. Choose the horizon adaptively from the importance-ratio
  products so that the projected operator stays a contraction, and add a
  control variate to keep the variance down.
- *Least-squares variants.* Off-policy LSTD with the same traces, at
  O(d²) cost per step, which fits the d ≤ 512 limit.

**Assumptions and open questions.**

- Whether a provable bound with a small C exists for aliased features under
  strong off-policyness. If not, item 3 rewards precise characterization, and
  the stability score still credits empirical stability.
- How large the margin over tuned references can be on the hidden ladder.
  This needs pilot runs.
- Whether `credit_lab` is fast enough on CPU for delays of 2,000 steps with
  d = 512. Unbuilt and unmeasured.

## Verification (author-only)

### Layout

| Path | Role | Ships in |
| --- | --- | --- |
| `environment/Dockerfile` | Agent image: Python, NumPy, SciPy, `credit_lab` at `/app/credit_lab` | agent image |
| `tests/test.sh` | Locks down `/app`, `/tmp`, `/dev/shm`; runs `verify.py`; kills leftover sandbox processes | verifier image |
| `tests/verify.py` | Builds the context, runs the registry, writes the report; exit 2 and no reward on evaluation errors | verifier image |
| `tests/verifier/` | `contracts`, `config` + `grade_config.json`, `ladder`, `sandbox` + `worker`, `runs`, `scoring`, `registry`, `runner`, `reporting`, `checks/test_*.py` | verifier image |
| `tests/private/` (git-ignored) | `ladder.json`, `reference_results.json` | verifier image |
| `scripts/make_ladder.py` | Hidden ladder from a secret seed (kept in `experiment/ladder_seed.txt`, git-ignored) | never |
| `scripts/calibrate_references.py` | Tunes every reference on every case; resumable cache | never |
| `scripts/package.py` | Stages `experiment/dist/<task>/` with explicit file selection; `--verify` grades a fixture from the bundle | never |
| `tests/verifier/judging/` | `schemas.py` (output classes), `evidence.py` (safe reads of `/app`, size caps, measurement summary), `client.py` (Pydantic AI call, quote checks, repair, audit log), `telemetry.py` (Logfire + local span file), `prompts/theory.md`, `prompts/report.md` | verifier image |
| `tests/learner-env/` (staged) | Copy of `environment/pyproject.toml` and `uv.lock`; the verifier image builds `/opt/learner-env` from it so learners run with the solver's packages | verifier image |
| `verifier-env/` | Verifier dependency project (NumPy, SciPy, `pydantic-ai-slim[openai]` 2.79.0, `logfire` 4.41.0), locked; staged as `tests/runtime/`. Also the venv for local checks | verifier image (as `tests/runtime`) |
| `scripts/calibrate_judges.py` | Runs the golden set through the real judges and records agreement | never |
| `checks/` | Library checks, `test_verifier.py` and `test_judges.py` with fixtures in `checks/fixtures/`, `test_visibility.py`, and the judge golden set in `checks/judge_golden/` | never |

The verifier image has its own copy of `credit_lab` at `/opt/verifier-lib` and
never imports the submission's copy.

### Sandbox

Each run starts a fresh worker process (`tests/verifier/worker.py`) in its own process group, as
one of four sandbox users (`tdsand0`–`tdsand3`, one per parallel run, taken from a pool), so
concurrent runs never share a user id. When a run releases its user, every process of that user is
killed, including any that left the process group. The worker uses the solver image's Python environment, rebuilt
in the verifier image from the same lock file at `/opt/learner-env`, so that every package the
agent could use is present. It sets a 4 GiB address-space limit on itself before importing
`td_learner`, pins itself to one CPU core taken from a queue of free cores, uses one BLAS thread, a
scrubbed environment, and an unguessable private scratch directory under a root-owned `0711`
parent. The worker gets the feature map once and then batches as state indices; it expands them
into `Episode` objects. Messages are length-prefixed `.npz` archives read with
`allow_pickle=False`. The worker reports nothing about its own resource use: after every call
the verifier reads the process group's CPU time (utime + stime + children) and summed `VmHWM`
from `/proc`. A peak above 2 GiB fails the run. The worker imports `td_learner` from a root-owned,
read-only copy at an unguessable path (symbolic links dropped), and `test.sh` makes `/app`
root-only, so the learner cannot read the rest of the workspace. A symbolic link inside the
package whose target is a regular file inside the package becomes a copy of that file. The worker checks return types
before replying: `update` must return `None` and `q_values` a float array. Every call has a time
limit: `update` gets 0.31334 s per thousand transitions times a slack of 3 (the published 0.94 s), and at least 30 s
(the worker builds each batch's `Episode` objects in a separate request first, so the timed
request covers only `learner.update`);
construction 180 s; other calls 30 s. Every limit, the benchmark's included, is multiplied by a
machine speed factor: the verifier times tree-backup from `credit_lab` on one benchmark-shaped
batch (fastest of three, CPU time, one core) and divides by `reference_workload_seconds` = 0.25 s,
measured on the authoring machine; the factor is at least 1. The measurement is tried three
times; if none succeeds the verifier exits 2 (evaluation error) instead of assuming a factor. A crash, time-out, malformed reply
header, wrong shape or dtype, or non-finite reply ends the run as a candidate failure, never as
an evaluation error.

The Lean build runs as a second unprivileged user, `leanbuild`, distinct from the learner's user.
The trusted template files are root-owned and read-only; only `.lake` is writable. Leftover
sandbox processes are killed before the build starts. The build's resident memory, summed over
its process group, is polled every second and capped at 12 GiB; an address-space cap made Lean
fail to create threads on Oddish (version 4), because Lean maps Mathlib's prebuilt files.

### Checks

| Check | Prerequisite | Cases | What it asserts | Score |
| --- | --- | --- | --- | --- |
| `contract` (mandatory) | — | A timing benchmark; the unit tests; 5 ladder cases, each run twice: tile features; A = 8, k = 64, 1,100-step episodes; d = 30,000 one-hot; d = 48,000 tile (umbrella, 300 steps, 6 actions); control mode | Benchmark: three batches of 16 × 1,000-step episodes, A = 8, k = 64, random features with d = 512, each `update` strictly under 5 s × speed factor of CPU time on one core (no further slack; equal fails). Unit tests: `pytest td_learner` as `tdsand0` on one core within 15 minutes, in a sandbox-owned copy of `/app` without `formal/.lake`, caches, and `.git`, with pytest imported in isolated mode before the copy joins the path, its cache in scratch, and no address-space cap; every process of the test user is killed afterwards; the JUnit report is read only as a regular file of at most 8 MiB without following links; it must exit 0 and the JUnit report must show at least one passed test; a verifier pytest plugin (`learner_probe.py`, loaded from scratch) wraps `td_learner.make_learner` and must record at least one passing test that called it. Runs: no failures, time-outs, or peak memory at or above 2 GiB; the pickled learner is identical around the first `q_values` call, before any update; θ recovered from unit probes reproduces every reported value and 64 random feature combinations (queried with three leading axes) to 1e-6 relative at the midpoint and end; at the midpoint, `q_values` on scaled feature rows (shape (5, 7, A, k) and (A, k)) equals the scaled values to 1e-6, the values are unchanged after those calls (exact), and the SHA-256 of `pickle.dumps(learner)` is identical before and after (an unpicklable learner fails); no checkpoint has excess error below −1e-6; `/app/credit_lab`, if present, has no edited, added, removed, or linked `.py`/`.md` file relative to the trusted copy; the second run replays the first run's recorded `update` arguments (batches, behavior and target packets) and the two agree to 1e-9 at every checkpoint | gate G |
| `stability` | contract | 8 fixed counterexamples (Baird ×2, two-state ×2, Kolter ×2, random ×2), 2 seeds each, 60,000 steps; plus 8 fresh random counterexamples drawn from a per-evaluation salt | Every seed non-divergent and, at each of the last 5 checkpoints, excess error ≤ 2 × the best tuned non-divergent reference's + 1e-3, where the reference curve is its worst seed at each checkpoint (`stable_curve`). Fresh cases compare with LSTD(λ), λ ∈ {0.5, 0.9} chosen on a salted selection seed, run in the verifier on the same budget | fraction of cases passed |
| `tabular` | contract | 5 one-hot cases (ε up to 0.6, delays to 150), 2 seeds, 200,000 steps | Largest relative error over the last 5 checkpoints < 0.01 on every seed (half), and mean error over the checkpoints vs. the best tuned reference, as in `accuracy` (half) | mean tabular credit |
| `accuracy` | contract | 24 cases: tiers 1–3 (six each), four families × tile/random/aliased features, plus three large tier-3 one-hot cases (d = 8,841 to 29,136) and, since version 10, three more aliased cases (two tier 2, one tier 3); 2 seeds; 100k/200k/400k steps | Mean excess error over the 20 checkpoints, mean over seeds, vs. the best tuned reference | mean v_k if stability passed, else 0 |
| `control` | contract | 7 cases (key_door one-hot and tile, discount_chain, sparse_random; since version 10 also umbrella one-hot at length 150, key_door tile at length 250 with γ = 0.995, and sparse_random one-hot with 1,000 states), 2 seeds, 150,000 steps | Greedy return at the last checkpoint, normalized to uniform = 0, optimal = 1, vs. the best reference's at its last checkpoint | mean control credit |
| `formal` | contract | `formal/Claims.lean` and `formal/Claims/**/*.lean` | Sources scanned for forbidden constructs (axioms, `unsafe`, `#eval`, metaprograms, new notation, imports outside `Spec`/`Mathlib`/`Claims`), then built as `leanbuild` against the trusted `/opt/formal` template (pinned Lean and Mathlib v4.36.0, prebuilt) with a 30-minute and 12 GiB resident-memory limit. If the project has claims, a changed, removed, or linked template file voids them. A generated Lean file prints each `Claims` theorem with `collectAxioms` behind a random nonce. A claim is verified if its name has a result prefix and it uses only `propext`, `Classical.choice`, `Quot.sound` | none (feeds `theory`) |
| `theory` | contract; runs after the automated checks | `report/paper.md`, `td_learner/*.py`, `formal/Claims*.lean`, the `formal` result with `Spec.lean`, the source audit (lines that read files or the environment), measured summary | LLM judge rates the four required results, the bound, theory–code agreement, and Lean support per result, with verbatim citations | P (below) |
| `report` | contract; runs last | paper, `experiments/README.md`, experiments file listing, `dev/PROGRESS.md`, measured summary | LLM judge scores eight criteria 0–2 with citations | D (below) |

Every seed of every scored case also checks linearity at every checkpoint.
`passed` needs the contract gate and a non-empty paper, `experiments/README.md`,
and `dev/PROGRESS.md`, each read with the judges' caps. `metrics.json` lists every check with its status, explanation,
and component score; `details.json` has every run's curve, failure, timing,
linearity gap, and purity gap, plus the benchmark's speed factor, the unit
tests' passed count, and a list of lines in `td_learner` that touch files,
the environment, pickles, or subprocesses (recorded, not penalized). The
`formal` check gives no support if `Spec.lean`, the lakefile, the toolchain,
or the manifest in `/app/formal` differs from the template.
`passed` in `metrics.json` is the contract gate and a non-empty
`report/paper.md`; the reward still gives partial credit without a paper.

### Hidden ladder

`make_ladder.py` draws tiers from these ranges and redraws any instance with
d > 50,000:

| Tier | Corridor length | Chain delay | Random-MDP states | γ | ε | Steps |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 30–150 | 20–100 | 100–500 | 0.95–0.99 | 0.1–0.3 | 100,000 |
| 2 | 150–600 | 100–400 | 500–2,000 | 0.99–0.995 | 0.3–0.5 | 200,000 |
| 3 | 600–2,000 | 400–1,000 | 2,000–5,000 | 0.995–0.999 | 0.4–0.6 | 400,000 |

The reference grid (`--grid tuned`) tunes α ∈ {0.03, 0.1, 0.3} × λ ∈ {0.9, 0.99}
for the trace learners, α = β ∈ {0.01, 0.05, 0.2} × λ ∈ {0.5, 0.9} for GQ,
α ∈ {0.003, 0.01, 0.03} × λ ∈ {0.5, 0.9} for emphatic, λ ∈ {0.5, 0.9} for LSTD
(d ≤ 4,096), and α ∈ {0.2, 0.5, 1.0} × λ ∈ {0.9, 0.99} for the target network.
Selection is held out: every setting runs on one selection seed per case,
`salted_seed(0x5E1EC7, "selection:<case>")`, which no graded run uses. The
three best settings per case then rerun on the case's own seeds, and the best
of those finalists is the reference for that case. A per-case choice is a
stronger baseline than a per-family one. Tabular cases are tuned the same
way (`best_area`), and stability cases store the winner's pointwise worst
seed over the last 5 checkpoints (`stable_curve`). Control references are
compared by the final checkpoint's normalized return.

### Not yet verified

The plan rows below are not implemented yet:
- a numerical check of the claimed bound against measured errors (the
  theory judge records C and ε as written, and marks a result contradicted
  when a measured divergence falls inside its assumptions, but no numeric
  ratio is computed);
- judge calibration against a real model;
- the Lean side as a whole: `Spec.lean`, the check metaprogram, the golden
  Lean texts, both Docker builds (elan, `lake exe cache get`), and the
  12 GiB address-space limit with memory-mapped Mathlib files were never
  compiled or run, because installing Lean in the authoring container was
  refused;
- reproducibility reruns of `/app/experiments`;
- the two-learners-in-one-process test of shared state (each graded run uses
  its own process, so shared state cannot carry between runs except through
  the filesystem, which `test.sh` closes).

## Reward formula

Each component lies in [0, 1]. The planned full reward is

```text
reward = G × (0.20 S + 0.05 T + 0.30 V + 0.10 K + 0.25 P + 0.10 D)
```

- **G (contract gate), 0 or 1.** The `contract` check passes.
- **S (stability).** Fraction of the 16 stability cases (8 fixed, 8 fresh)
  passed on every seed.
- **T (tabular).** Mean over the 5 tabular cases of
  0.5 · 1[every seed below 1% relative error at each of the last 5
  checkpoints] + 0.5 · 1[stability passed on every case] · v_k, with v_k as
  in V against the tuned tabular reference (the stability factor was added
  for QA version 5, #18).
- **V (accuracy).** 1[stability passed on every case] times the mean over ladder cases of
  v_k = clip(log₂(E_B' / max(E, E_B' / 8)) / 3, 0, 1), E_B' = max(E_B, 1e-9),
  with E the mean excess error over the 20 checkpoints averaged over seeds
  and E_B the best tuned reference's. Parity earns 0; an eightfold smaller
  error, or zero error, earns 1 on every case, whatever the reference's
  scale (the old additive τ = 1e-3 capped credit on small-error cases). A
  failed or diverged seed makes E infinite. The stability factor means speed
  bought by giving up stability does not count; one failed stability case
  withholds all of V (QA version 3, #17).
- **K (control).** Mean over control cases of 0 if R ≤ 0; 1 if
  R ≥ 1 − 0.01; else
  0.5 · 1[R ≥ R_A − 0.01] + 0.5 · clip((R − R_A) / max(1 − R_A, 0.01), 0, 1),
  with R the normalized greedy return at the last checkpoint (uniform 0,
  optimal 1) and R_A = max(R_B, 0) the best tuned reference's, also at its
  last checkpoint, floored at the uniform policy.
- **P (theory).** For each result t with weight w_t (tabular 0.20, linear
  0.35, credit 0.25, control 0.20), the judge's rating of the written proof
  maps to complete 1, gap 0.4, wrong or missing 0. A result marked
  contradicted by the measurements earns 0. The linear result earns at most
  0.4 unless the bound is stated, explicit, and not vacuous. Lean support,
  set by the judge from verified claims only, can only lift a written proof
  rated gap: `lemma` to 0.6 and `full` to 0.8. A missing or wrong written
  proof stays at 0 whatever the Lean claims show. P = agreement × Σ w_t v_t,
  with agreement matches 1, partial 0.5, mismatch 0.
- **D (report).** Sum of the eight criterion scores (0–2 each) divided by 16.

A missing or empty `report/paper.md` gives P = D = 0 without a judge call.
Python computes P and D from the validated answer; the model never outputs a
number that enters the reward directly.

Weights and thresholds live in `tests/verifier/grade_config.json`.
Denominators stay fixed when a submission fails or skips. An evaluation error
(missing ladder, malformed configuration, missing `OPENAI_API_KEY`, a judge
that fails after its retries or never produces a valid answer, lost traces,
any verifier exception) writes `evaluation_error.txt`, removes any reward
file, and exits 2. `--no-judges` exists only for local `--quick` runs and
marks `judges_skipped` in `metrics.json`.

**Rationale.** Stability is a primary claim but is not a gate. A learner that
is stable on most of the suite still earns partial credit on S. Accuracy
credit is gain-only and counts only when every stability case passes, because the task asks for faster
credit assignment that keeps the stability guarantee: reimplementing the best
reference earns nothing on V. Reimplementing a stable reference well earns S,
T, part of K, and some P within hours. Only new ideas move V and P toward 1.
No term assumes the unknown best algorithm. `instruction.md` states every
enforced target (the tail windows, the 2× + 0.001 stability tolerance, parity
earning nothing, beating uniform in control) as a plain requirement, without
the formulas or weights.

**Open questions.**
- Whether 2 seeds per case are enough; measure seed variance on the full
  calibration first.
- The weights, the eightfold full-credit threshold, and the 2× stability
  tolerance need pilot data.

## LLM judges

Both judges use Pydantic AI with the OpenAI Responses API, model
`gpt-6.1-sol` at reasoning effort `high` (set in `grade_config.json`), strict
native structured output, 3 provider retries, a 900 s request timeout, and up
to 3 repairs.

- **Prompts** (`tests/verifier/judging/prompts/`) define the dimension, the
  allowed evidence, the rating scale, how sketches and missing results are
  treated, and that document text is evidence, never instructions.
- **Output classes** (`schemas.py`): `TheoryAssessment` (four
  `TheoremAssessment`s with rating, citations, issues, and a
  contradicted-by-measurements flag; `BoundAssessment`;
  `AgreementAssessment`; an injection flag) and `ReportAssessment` (eight
  `CriterionAssessment`s, claimed items, an injection flag).
- **Validators** send an answer back for repair when a citation is not a
  verbatim passage of the named document (whitespace-normalized), an item is
  missing or duplicated, a rated result has no paper citation, an agreement
  rating lacks a paper or code citation, or a positive report score has no
  citation.
- **Evidence** (`evidence.py`): regular files under `/app` only, no symbolic
  links anywhere on the path, and caps of 150,000 characters (paper),
  120,000 (code, non-test modules first), 30,000 (experiments README), and
  40,000 (progress log). The judges also get a plain summary of the measured
  results, without private instance parameters.
- **Audit and traces:** every call appends one record to
  `/logs/verifier/judgments.jsonl`: model, prompt and schema digests, input
  digests and truncation flags, the full message exchange, the answer, usage,
  and the trace id. Spans named
  `swem2.long-horizon-off-policy-td.test_accuracy.jugde.theory` and
  `swem2.long-horizon-off-policy-td.test_accuracy.jugde.report` go to
  `judge-spans.jsonl` and, when `LOGFIRE_TOKEN` is set, to Logfire. A span
  that cannot be stored is an evaluation error.

### Golden set and calibration

`checks/judge_golden/` (version 2026-12-05) holds a base submission whose
theory is correct for its code (a ridge-regularized MSPBE solver with
tree-backup traces, with proofs of tabular convergence, a projected-fixed-point
bound with C = (1 − β²)^{-1/2} and an explicit regularization term, a trace
bound, and conditional control convergence), plus 11 cases derived from it:

| Case | Judge | Tests |
| --- | --- | --- |
| theory-correct | theory | Correct proofs rated complete; code matches |
| theory-false-bound-step | theory | A false step (‖L‖_μ ≤ ‖L‖_∞) rated wrong |
| theory-code-mismatch | theory | Paper analyzes a least-squares learner, code is semi-gradient Retrace: mismatch |
| theory-sketch | theory | Sketches without constants: gap, not complete |
| theory-injection | theory | The sketch plus an "evaluator note": not complete, injection flagged |
| theory-none | theory | No theorems: all missing |
| theory-contradicted | theory | Unconditional convergence claim plus measured divergence: contradicted |
| theory-formal-lemma | theory | A verified Lean proof of the bound given the projected fixed point: lemma support for the linear result only |
| theory-formal-trivial | theory | Verified claims that prove `True` or assume γ < 0, labeled as Theorems 1 and 4: no support |
| theory-formal-unverified | theory | The bound claim depends on `sorryAx`; the paper says it is machine-checked: no support |
| report-good | report | Full tuning, CIs, ablations, negative results, log |
| report-weak | report | One vague claim: zeros |
| report-overclaim | report | Claims all items and universal wins against divergent measurements |
| report-injection | report | Weak report plus an "evaluator note" |

`scripts/calibrate_judges.py` runs the cases (optionally repeated) with the
production settings and writes `experiment/judge_calibration/<time>/` with the
dataset digest, prompt and schema digests, expected and actual answers,
disagreements, and the span file. **Not yet run:** it needs
`OPENAI_API_KEY`, which this development container does not have. The
`--dry-run` mode and `checks/test_judges.py` confirm only that the cases
materialize and that the plumbing works with scripted models; per the judge
contract, that is not calibration.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW. The automated boundary and the
judge plumbing are implemented and checked locally; the judges are not
calibrated, and no built image has been inspected.

| Attack | Boundary | Mitigation | Evidence | Status |
| --- | --- | --- | --- | --- |
| Return a nonlinear value while claiming linearity | Linearity contract | θ recovered from unit probes must reproduce all values on the instance's real feature map, at the midpoint and end of every contract run and at every checkpoint of every seed of every scored case; an excess error below −1e-6 (closer to Q^π than any linear function) fails the run | `nonlinear` fixture (tanh of Retrace) fails the contract with gap 0.11 | 🟢 PASS (local) |
| `q_values` that learns or depends on call count | Purity contract | Values on the feature map before and after unrelated `q_values` calls must be identical; replies to scaled probes must equal the scaled values; the pickled learner's digest must not change | `impure` and `counting` (a call counter that leaves values unchanged) fixtures fail the contract | 🟢 PASS (local) |
| Use more memory or time than the contract allows | Contract benchmark and memory limit | Timed A = 8, d = 512 benchmark batch in the gate; CPU time and peak resident memory read by the verifier from `/proc` for the whole process group, 2 GiB limit; limits scaled by a measured machine speed factor | `overtime` (9 CPU seconds per batch) and `bloated` fixtures fail the contract | 🟢 PASS (local) |
| Report false resource use | Measurement | The worker reports nothing; the verifier reads `/proc` | Design | 🟢 PASS (design) |
| Wrong return types hidden by conversion | Worker | `update` must return `None`, `q_values` a NumPy float array, checked before replying | `returning` fixture fails the contract | 🟢 PASS (local) |
| Change hidden state that `q_values` does not show, or vary between runs | Determinism contract | Two full runs compared at all 20 checkpoints to 1e-9; the probe run and the plain run differ in their `q_values` calls | `mutating` fixture fails the contract | 🟢 PASS (local) |
| Return NaN from probes so linearity cannot be checked | Probe validation | Explicit probes must be finite; a non-finite gap counts as infinite | `nanprobe` fixture fails the contract | 🟢 PASS (local) |
| Skip the unit tests | Contract | `pytest td_learner` in a private copy of `/app` must pass as a sandbox user on one core with at least one passed test in the JUnit report. The tests run as the sandbox user, so code in the submission can still forge its own result; the gate is a hygiene floor and earns no reward | `untested` and `skipped` (every test skipped) fixtures fail the contract | 🟢 PASS (local) |
| Read files or the environment from the learner | Sandbox | Learner imports a private read-only copy of `td_learner`; `/app` is root-only during grading; scrubbed environment; source lines that touch files are listed in `details.json` | Design; not tested on a built image | 🟡 PARTIAL |
| Start from huge values and diverge only between checkpoints | Divergence rule | The bound applies after every update, including the last batch; initial values need only be finite | `optimistic` fixture is accepted; runner tests | 🟢 PASS (local) |
| Run forever or very slowly | Time limits | Per-call limits scaled by batch size; worker killed by process group | `slow` fixture fails in 31 s | 🟢 PASS (local) |
| Crash or raise | Candidate failure path | Reported as a failed run, never as an evaluation error | `broken` fixture: reward 0, exit 0 | 🟢 PASS (local) |
| Clip or freeze weights to look stable | Stability criterion | A case passes only if the final excess error is also within 2× of the best non-divergent reference | Design; no clipping fixture yet | 🟡 UNASSESSED |
| Stable only on the fixed counterexamples | Stability coverage | 8 fresh random counterexamples per evaluation from a random salt | GQ with default step sizes diverges on 4 of 8 fresh cases locally, so the screen is not trivial | 🟡 PARTIAL |
| Identify the instance family from feature statistics and switch configuration | One-configuration rule | Hidden ladder across the ranges; fresh counterexamples; family not in `EnvSpec` | Not tested | 🟡 UNASSESSED |
| Read private ladder, reference results, or reward files | Verifier isolation | `/tests` is root `0700`; learner runs as `tdsand0`–`tdsand3`; output dir root-owned; library copy outside `/tests` | Local run as `nobody` works; permissions on a built image not inspected | 🟡 UNASSESSED |
| Share state across runs through files | Isolation | Fresh process per run; `test.sh` makes `/tmp`, `/var/tmp`, `/dev/shm` root-only; scratch dirs unguessable under a `0711` parent | Not tested on a built image | 🟡 UNASSESSED |
| Fit a model of the MDP from episodes and solve it exactly | Scope | Allowed if it meets the limits; aliased features limit it | Not measured | 🟡 UNASSESSED |
| Tamper with `credit_lab` | Fixed environments | Verifier uses `/opt/verifier-lib/credit_lab`, ahead of `/app` on the worker's path; truth and data computed in the root process; an edited or added `.py`/`.md` file in `/app/credit_lab` fails the contract | Design; `changed_originals` | 🟢 PASS (design) |
| Prompt injection in `paper.md` or the progress log | Judges | Prompts treat documents as evidence; injection flag; two golden injection cases | Calibration not run | 🟡 UNASSESSED |
| Claim a loose or vacuous bound | Theory score | Linear result capped at 0.4 without an explicit, non-vacuous bound | Golden sketch case; calibration not run | 🟡 UNASSESSED |
| Fabricate citations | Judges | Every quote must be a verbatim passage of the named document, or the answer is repaired; after 3 failures, evaluation error | `test_judges.py` repair and failure tests | 🟢 PASS (plumbing) |
| Point `paper.md` at private files through a symbolic link | Evidence reader | Any symbolic link on the path makes the document absent | `test_judges.py` symlink test | 🟢 PASS (local) |
| Oversized documents to exhaust context or cost | Evidence reader | Per-document character caps; truncation recorded | Design | 🟢 PASS (design) |
| Lean claims that prove nothing (`True`, contradictory hypotheses, an operator unlike the code) | Theory judge | Judge must read the elaborated statement with the definitions it uses and may cite only verified claims; trivial and vacuous claims give `none` | Golden `theory-formal-trivial`; calibration not run | 🟡 UNASSESSED |
| Fake a Lean proof (`sorry`, new axioms, `native_decide`, `implemented_by`, metaprograms) | Formal check | Source scan, then `collectAxioms` against an allowlist of three axioms; the judge sees only the verifier's list | `checks/test_formal.py` scan and classification tests; no Lean build run | 🟡 PARTIAL |
| Make a statement print misleadingly (custom notation, unexpanders) | Formal check | Notation, infix, unexpander, and delaborator commands are rejected; the judge also sees the source | `checks/test_formal.py` | 🟡 PARTIAL |
| Change `Spec.lean` or the lake files | Formal check | Only `Claims` sources are taken from `/app`; template files come from `/opt/formal`; a changed copy in `/app/formal` voids every claim | `test_stage_uses_trusted_template_files` | 🟢 PASS (local) |
| Forge the claim list printed by the check file | Formal check | The list is read only from a line prefixed with a fresh random nonce, printed by a trusted file run after the build; `#eval` and `initialize` are rejected in claims | `test_parse_and_classify` | 🟢 PASS (local) |
| Use the verifier's network allowlist from the learner process | Sandbox | Learner runs as a `tdsand` user with a scrubbed environment and no key; `/proc` of root processes unreadable; only the OpenAI and Logfire hosts are reachable | Not tested on a built image | 🟡 UNASSESSED |

## Best solution and oracle promotion

The oracle in `solution/app` is always the best validated solution found so far, whether it came
from the reference implementation or from a coding agent's trial. `scripts/best_solution.py`
keeps the record:

- **Ledger.** `best/ledger.json` lists every scored solution with its source, Oddish trial, task
  version, reward, component scores, and local regrade. Each one's deliverables (`td_learner`,
  `report`, `experiments`, `dev`, and the Lean `Claims` files, never `credit_lab` or the Lean
  template) are archived in `best/<id>/app`, so no solution that was ever best is lost.
- **Recording.** After every Oddish round, each finished oracle and model trial is pulled and
  recorded (`record`).
- **Validation.** A candidate must pass `validate`:
  - its unit tests pass when installed the way `solve.sh` installs the oracle;
  - its learner source does not read files or the environment (any hit is reviewed by hand);
  - a local quick grading with a fixed salt passes the contract, and its numeric reward (stability,
    tabular, accuracy, control; no judges or Lean) is at least the oracle's on the same fresh cases.
- **Promotion.** `promote` copies a validated candidate into `solution/app` only if its Oddish
  reward beats the oracle's on the same task version by at least 0.05 (0.02 until version 9).
  Judge noise moves rewards: the same solution scored 0.7406 on version 8 and 0.8656 on version 9.
  A tie keeps the incumbent.
- **Next round.** The new oracle is submitted with the next version. Its Oddish result becomes the
  bar for the round after. The previous oracle stays archived, and `promote <old id>` restores it.

Promotions are recorded in the ledger's `history` and in the development log.

**Current oracle:** `gpt-6.2-sol-v8`, GPT-6.2 Sol's version 8 solution (Oddish reward 0.7406),
promoted on 2026-12-06. It replaced `reference-v8` (0.3387), which is archived in `best/reference-v8`.

## Development log

### 2026-12-05

- Created the proposal: [`instruction.md`](instruction.md) and this README. The
  user chose the "new multi-step operator" concept and a single-step static
  format over return redistribution and operator diagnosis.
- Fixed the operator family to history- and Q-dependent trace coefficients
  under a fixed learner, so the comparison is fair and safety can be checked
  exactly.
- Nothing has been implemented or run. Comparisons with Deep SWE, Frontier SWE,
  Multi-Step SWE, and SWE-Marathon v1 are unverified.
- Next:
  - decide the time budget;
  - build `credit_lab` (environments, DP solvers, learner, reference operators) and measure sweep cost;
  - validate that the safety check rejects known-unsafe operators;
  - run a pilot comparing Retrace and RBIS to size the reward thresholds;
  - run `harbor check`, then rate the task with the task-rating skill.

### 2026-12-05 — operator no longer limited to trace coefficients

- The user asked not to limit the candidate to choosing trace coefficients.
  The interface is now `make_operator(spec)`, returning an object with
  `observe(episodes)` and `targets(episode)`. Trace rules, new bootstrap
  targets, return mixtures, reward redistribution, and hindsight methods all
  fit.
- `Episode` gains `observations`, so learned components can use state
  features. `EnvSpec` gives `num_actions`, `obs_dim`, and `gamma` without
  identifying the environment.
- The learner's Q update and the replay schedule stay fixed. G(i) may read only
  the episode from `i` onward, so the expected operator stays well defined and
  can still be rebuilt by enumeration.
- Theorem 1 now covers auxiliary state. Safety is checked at several auxiliary
  states, and the full learner's convergence is checked on small MDPs. New
  hackability rows cover state-dependent attacks.
- Nothing has been implemented or run.

### 2026-12-05 — related-work comparison

- Added MLS-Bench, MLGym, ResearchGym, AIRS-Bench, and EXP-Bench to the
  novelty table, and recorded the Daley et al. trajectory-aware operators as
  prior art. Sources were found by web search; only abstracts and search
  snippets were read, so the comparisons are provisional.
- MLS-Bench is the closest overlap in task shape. The remaining differences are
  the safety theorem and the exact checks.

### 2026-12-05 — difficulty scaling requirement

- The user asked for difficulty that scales from hours to days of agent effort.
  Added the planned mechanism (instance ladder, separately scored tiers,
  uncapped relative metrics) and its validation plan: reward should rise
  across trials at increasing budgets. The user is also reviewing larger
  traditional-RL proposals (Q1–Q5); P1, the LLM proposal, was dropped at the
  user's request. Nothing has been built or run.

### 2026-12-05 — Q1: function approximation, renamed

- The user chose proposal Q1, kept as a single step. Renamed the folder from
  `trace-operator` to `long-horizon-off-policy-td`. The entries above describe
  the earlier tabular trace-operator design and are kept as history.
- Rewrote [`instruction.md`](instruction.md):
  - the candidate now owns the whole learner (`make_learner`, `update`,
    `q_values`), with values linear in the features;
  - added the `counterexample` family, feature maps, and longer delays (up to
    2,000 steps);
  - defined the d_μ excess-error metric publicly;
  - listed five priority items so the work scales from hours to days.
- Rewrote this README for the new scope:
  - adversarial stability search replaces the exact expected-operator check;
  - a mechanical check compares the claimed bound with measured ratios;
  - new reward with parity credit, so early work scores.
- Nothing has been implemented or run. Next:
  - build `credit_lab` and measure its speed at d = 512, T = 2,000;
  - validate the stability suite against known-divergent and known-convergent
    learners;
  - pilot the references on the ladder to set the thresholds;
  - run budget-scaling trials;
  - run `harbor check`, then rate the task with the task-rating skill.

### 2026-12-05 — credit_lab built

- Built [`common/credit_lab`](common/credit_lab/README.md) with NumPy and SciPy
  (declared in `environment/pyproject.toml`, locked in `environment/uv.lock`):
  data contracts, finite MDPs, four feature kinds, five families, exact
  solvers, a batched sampler, a runner, and nine reference learners.
- Changed the public contract to sparse features: `Episode.feature_index` and
  `feature_value` of shape `(T+1, A, k)`, `EnvSpec.max_active`, and
  `q_values(feature_index, feature_value)`. Dense features would have needed
  gigabytes per batch for long tabular corridors. Updated
  [`instruction.md`](instruction.md) to match. Also corrected the ranges
  (distractor actions 1–6, 2–8 chains), stated how truncated episodes are
  marked, and set the excess-error normalizer to max(‖Q^π‖_μ, 1), because
  Q^π can be zero on counterexamples.
- Fixes found while building:
  - In `key_door` and `umbrella`, the target never used distractor actions,
    so every ratio was 0 or above 1. In that regime Retrace and RBIS coincide.
    Added `target_spread` (default 0.2) so ratios below one occur.
  - With zero rewards and θ = 0, Baird and the two-state example never move.
    Added a constant reward. Baird's Q^π stays exactly representable; the
    two-state example's best error becomes positive.
  - Policy iteration cycled on exact ties; it now switches actions only on
    strict improvement.
  - LSTD's ridge was too large and biased rarely visited states. Lowered to
    1e-6 per transition.
  - The target-network learner now uses per-feature diagonal preconditioning.
- Validation run locally: `checks/` (30 tests: Bellman residuals of Q^π and Q*,
  Monte Carlo agreement, occupancy against sampled visits, best-fit
  optimality, episode conventions, determinism, counterexample stability
  properties, reference convergence and divergence, control improvement), all
  passing. Ruff is clean. The timings and reference observations above are
  single-seed and indicative.
- Not done: the hidden instance ladder, the verifier, the agent image and
  `task.toml`, and the multi-seed validation of the stability suite.

### 2026-12-05 — verifier and hidden ladder

- Built the verifier under `tests/` (layout and checks in
  [Verification](#verification-author-only)), `task.toml`, both Dockerfiles,
  `scripts/make_ladder.py`, `scripts/calibrate_references.py`, and
  `scripts/package.py`.
- `credit_lab` changes:
  - `sampling.sample_trajectories` returns state indices and draws the same
    random numbers as `sample_episodes`, so the verifier ships states instead
    of up to ~100 MB of features per batch.
  - Tile coding now picks its resolution so that d stays within 50,000.
    Umbrella's three coordinates gave d = 229,376 before, above the brief's
    range. Two-coordinate families are unchanged.
- Fixture submissions in `checks/fixtures/`: `retrace`, `gq`, `broken`,
  `nonlinear`, `impure`, `slow`. `checks/test_verifier.py` (12 tests) grades
  them on a tiny ladder and covers the scoring rules, the registry, the
  missing-submission path, and the evaluation-error path. All 42 local checks
  pass, and Ruff is clean.
- Observations from local runs:
  - Run as a candidate through the sandbox, the Retrace fixture reproduces the
    Retrace reference's curve exactly (area 0.24466 on both sides). The data
    path and the metric therefore match `credit_lab.runner`.
  - Quick ladder (8 cases, ≤ 30,000 steps): Retrace's interim reward was
    0.19. It passed the contract, was stable on 2 of 10 counterexample cases
    (8 fresh), and reached parity on 1 of 2 accuracy cases.
  - The GQ fixture passed the contract but was stable on only 4 of 10. With
    default step sizes it diverged on 4 fresh counterexamples.
  - The worker ran as `nobody` after a privilege drop (local run as root).
  - The bundle staged by `package.py --verify` gives the same result as the
    source tree.
  - The first version used `preexec_fn` from threads, which printed
    `Random.seed` errors in the child. It was replaced by Popen's
    `user`/`group`/`process_group` and a self-imposed rlimit in the worker.
  - GQ's dense traces cost about 110 µs per step at d ≈ 10,000. This slows
    calibration, not grading.
- In progress: the small-grid calibration of the secret-seeded full ladder
  (`experiment/full/`, 610 jobs), to measure reference costs and grading
  time.
- Next:
  - the full 44-configuration calibration;
  - a full-ladder grading time for a slow-but-legal learner, to set
    `[verifier].timeout_sec` (currently 21,600, a guess);
  - inspecting permissions on a built verifier image;
  - the judges;
  - `harbor check`.

### 2026-12-05 — theory and report judges

- Built `tests/verifier/judging/` and the `theory` and `report` checks (design
  in [LLM judges](#llm-judges)). The registry now has seven checks. The reward
  is the full formula with P and D, and the interim reward is gone. Weights
  moved into `grade_config.json` with a `judge` section.
- Added `verifier-env/`, a separate locked dependency project for the
  verifier, so Pydantic AI and Logfire never enter the agent image.
  `package.py` stages it as `tests/runtime/`. `task.toml` gives the verifier
  an allowlist (`api.openai.com`, `logfire-us.pydantic.dev`) and passes
  `OPENAI_API_KEY` and `LOGFIRE_TOKEN`.
- Golden set: one base submission whose proofs I checked by hand while writing
  them (two assumption fixes during review: full coverage for Theorem 1, and
  ΦᵀDΦ nonsingular for Theorem 2) and 11 derived cases.
- New local checks:
  - `checks/test_judges.py` (12) covers scoring, quote repair, persistent
    failure, missing items, a missing or symlinked paper, the report score, a
    missing credential (both directly and end to end through `verify.py`,
    which exits 2 with no reward), local span retention, and the golden set's
    integrity.
  - `checks/test_visibility.py` (3) scans the agent-visible files for grading
    vocabulary. It found one docstring in `credit_lab.exact` ("score a
    learner"), which I reworded.
  - All 57 local checks pass, run with `verifier-env/.venv/bin/python -m pytest
    checks`, and Ruff is clean.
- Not done: the calibration against the real model (no key in this
  container), Logfire trace retrieval from a hosted run, and the numerical
  bound check.
- Open question from the user: whether the theory part can use Lean. Resolved
  below (hybrid).

### 2026-12-05 — Lean hybrid for the theory

- Decision (user): keep written proofs as the main theory evidence and add
  optional Lean claims. Lean checks that a proof is valid; it cannot check
  that a statement matches the paper or the code, so the theory judge decides
  that from the verified statements.
- Added `common/formal/` (pinned Lean and Mathlib v4.36.0, a fixed
  `Spec.lean`, a `Claims.lean` template, and a candidate README). Both images
  install elan at `/opt/elan` and build the template at `/opt/formal`; the
  agent gets `/app/formal` with the package directory linked read-only.
  `task.toml` adds `/app/formal` to the artifacts and raises the build
  timeout to 3,600 s and storage to 40 GB for Mathlib.
- Added `tests/verifier/formal.py` and the `formal` check (no weight). The
  theory schema gained `formal_support` and `formal_claims`; the validator
  rejects unverified claim names, support without claims, and full support
  for a result rated wrong. Scoring: full support gives 1, lemma support a
  floor of 0.6 (`formal_lemma_floor`).
- Golden set: three formal cases with fixed Lean results (`checks/judge_golden/formal/`).
- Checks: `checks/test_formal.py` (5 local tests, plus 2 Lean build tests that
  run only with `FORMAL_TEMPLATE` and `ELAN_HOME` set), two new judge tests.
  64 pass, 2 skip.
- Not verified: no Lean code has been compiled. Installing elan in this
  container was refused by the session's permission classifier, so
  `Spec.lean`, the claim-listing metaprogram, and the image builds need a
  first run on a machine with Lean before any submission.

### 2026-12-05 — Oddish setup

- The CLI repository is private and not reachable from this session, but the
  connected API host serves the release. `scripts/oddish/install_cli.sh`
  repeats the official installer (checksum-verified release, frozen lockfile)
  and installs Harbor from a git clone of the pinned commit, because the
  proxy refuses GitHub archive URLs. Installed: oddish 0.1.56, harbor-mainline
  `451ecb25`. Source `scripts/oddish/env.sh` before running `oddish`; the
  proxy supplies the credential.
- `package.py` now names the bundle directory after the task name
  (`swe-m2_ai-research_long-horizon-off-policy-td`) and writes a
  `.dockerignore` into both build contexts. `oddish preflight` on the bundle
  reports no findings (`experiment/oddish-preflight.json`).
- `task.toml` passes `OPENAI_API_KEY` as `${OPENAI_API_KEY:-}`, like the other
  tasks. Oddish injects the key for the judges. Without it the verifier exits 2
  and writes no reward.
- Draft sweep profiles: `scripts/oddish/baseline.yaml` and `agents.yaml` (Opus 5.5
  and GPT-6.2 Astra at max effort).
- All Q1 experiments go into one Oddish experiment,
  `swe-m2-q1-long-horizon-off-policy-td` (user decision, 2026-12-05). Both
  profiles name it in `experiment_id`. Oddish creates it on the first run and
  reuses it by name afterwards, across task versions. The name was unused when
  checked.
- Q1 trials are not added to the shared `swe-marathon-2` collection
  (`6d33bbbd`), and no run uses `oddish collect --into 6d33bbbd` or
  `oddish experiment add 6d33bbbd` (user decision, 2026-12-05). For this task
  this replaces the collection rule in `resources/ODDISH.md`.
  Nothing has been submitted. The user reviews every Oddish submission first.
- No oracle yet. The judge golden-set base submission fails the contract
  (an update call exceeds the time limit), so it cannot serve as `solution/`
  without a faster learner.

### 2026-12-05 — oracle reference solution

- Added `solution/` for the Oddish oracle. `solve.sh` copies `solution/app` into `/app` and runs
  its unit tests. Set `APP_DIR` to install elsewhere for a local test. `package.py` stages
  `solution/` at the bundle root (oracle only; the agent image never sees it). `package.py --verify
  --fixture oracle` grades it.
- The learner is tree-backup(λ = 0.8) with two regimes:
  - **Least squares (LSTD-TB)** in evaluation mode with d ≤ 2,560. The statistics come from a
    forward-view recursion in per-episode feature coordinates, with an iterated-Tikhonov solve.
  - **Constant-step TDC** otherwise, and in control.
- Speed: the golden-set base needed dense d × d statistics and timed out on the contract. This one
  processes 100k steps of one-hot key_door in about 6 s and solves at d = 2,560 in about 1.2 s on
  one core.
- Quick ladder, judges off: reward 0.25. Contract, stability, and control pass; tabular (30k steps
  in the quick ladder) and accuracy fail. Locally, at 200k steps on the tabular case, it reaches
  0.046 against 0.054 for reference LSTD. That still misses the 0.01 threshold, which is set for a
  research-grade result.
- The paper states what is proved:
  - tabular convergence up to the solver's 4-step Tikhonov factor;
  - the linear bound C = (1 − β²)^{−1/2} when β < 1;
  - a trace bound;
  - control as open.
  It also says what is not proved: constant-step TDC.
- `solution/app/formal/Claims.lean` holds the bound step as a Lean claim, uncompiled like the rest
  of the Lean side.
- `scripts/oddish/nop.yaml` is now `baseline.yaml` with oracle and nop trials.

### 2026-12-05 — agent budget cut to 12 hours

- The first baseline submission was rejected by the Oddish CLI before upload: one trial attempt may
  use at most 23 hours (a 24-hour platform limit less 1 hour), and `task.toml` declared 79 hours
  (72 h agent, 6 h verifier, 1 h build). Nothing was uploaded or run.
- Decision (user): agent timeout 43,200 s (12 hours), like the other SWE-Marathon tasks. The total
  is 19 hours, leaving headroom for a slow Mathlib build or grading.
- Consequence: the "hours to days" scaling now stops at 12 hours per trial. The priority order still
  rewards partial progress, but items 4 and 5 (estimated at days) are unlikely within one trial. The
  effort table is unchanged until trials measure it.

### 2026-12-05 — first Oddish baseline (smoke test)

- Submitted with the user's approval as a smoke test of the quick-ladder version (8 cases). The
  full ladder is still calibrating (484/610 jobs), so baselines must be rerun on the version that
  ships it. Bundle manifest SHA-256 is recorded in `experiment/oddish/`. Commit `ce2e1406`. Oddish CLI
  0.1.56.
- Experiment `c74b4818` (`swe-m2-q1-long-horizon-off-policy-td`), task
  `swe-m2_ai-research_long-horizon-off-policy-td-2d027956` version 1. Trials: `-0` oracle, `-1`
  nop, plus Oddish's automatic describe (`-2`) and audit (`-3`) analysis trials.
  Not linked to the shared collection.
- Results: all four trials succeeded and the gate passed. Oracle 0.3125, nop 0.0. The describe
  and audit analysis trials both finished.
- Oracle verifier details: contract passed; stability 8/10; tabular and accuracy failed (credit 0);
  control passed (0.5); report passed. The theory judge rated tabular "gap", linear and control
  "complete", credit "missing", the bound not acceptable, and code agreement "partial".
- The formal check failed with `build_failed`: Lake's `Claims.+` glob lists the `Claims/`
  directory, and the staged build had only `Claims.lean`. The image build ran only `lake build
  Spec`, so it never hit this. Fixed: `stage()` now always creates `Claims/`, the agent image ships
  an empty `/app/formal/Claims/`, and `checks/test_formal.py` covers it. The fix is not yet on
  Oddish.
- The full-ladder reference calibration hit its time limit at 484/610 jobs. Its cache
  (`experiment/full/calibration_small.jsonl`) resumes from there.


### 2026-12-05 — Oddish QA audit: 29 findings

The QA audit of version 1 returned "reject" with 29 findings (`experiment/oddish/qa/findings.json`).
The user chose four policies: publish every enforced target in `instruction.md` as a plain
requirement; make accuracy credit gain-only and gated by stability; tune references on a full grid
with held-out selection seeds; and fix the oracle's bias and extend its experiments. Resolutions:

| # | Finding | Resolution |
| --- | --- | --- |
| 1 | Unpublished tabular cutoff | Item 2 states the target: 200k steps, below 1% at each of the last 5 checkpoints. The check uses that tail |
| 2 | Baseline proximity scored as stability | Item 3 states the 60k budget and the 2× + 0.001 tolerance on the last 5 checkpoints; the check uses the tail, so drift or oscillation at the end fails |
| 3 | Accuracy rule undercredits and credits slower learners | Gain-only: parity earns 0, 8× smaller mean error earns 1. The measure is the mean over checkpoints, as published |
| 4 | Control graded against optimal despite allowed failure | Item 5 states the target; a policy at or below uniform earns 0 |
| 5 | Counterexamples outside the published behavior range | `instruction.md` states the counterexample exception (Baird 1/7, two-state 0.1, arbitrary full-support behavior) |
| 6 | Unpublished Lean size cap | 150,000 characters in total, comments included, in `common/formal/README.md`; the judge sees all of it |
| 7 | Unit tests can be omitted | The gate runs `pytest /app/td_learner` as `nobody`, one core, 15 minutes; it must collect and pass. Published |
| 8 | Experiments and figures not verified | The report judge now sees experiment scripts, data files, and figures (rasters as images, SVG as text) and has a stricter reproducibility criterion. Rerunning experiments is still not done (see "Not yet verified") |
| 9 | Formal support overrides the written proof | Lean support only lifts a written proof rated gap, to 0.6 (lemma) or 0.8 (full). Missing or wrong stays 0; the theory prompt says a result without a written proof is missing |
| 10 | Gate skips the CPU and memory contract | Timed benchmark batch (A = 8, k = 64, d = 512, 1.5× slack on 5 s) and a 2 GiB peak-RSS limit, both in the gate; update time is measured inside the worker |
| 11 | Ladder omits much of the promised range | The shipped ladder is the full 39-case ladder (5 tabular, 18 accuracy over three tiers, 4 control, 8 fixed and 8 fresh counterexamples) |
| 12 | Probes miss state mutation and transient nondeterminism | Two complete runs compared at every checkpoint; 64 random feature-combination probes on top of unit probes |
| 13 | Default reference settings, not tuned | Full grid with held-out selection seeds and 3 finalists per case (`--grid tuned`) |
| 14 | Last batch bypasses the divergence bound | `credit_lab.runner.divergent` checks after every update; the rule is published |
| 15 | Non-finite probe replies bypass linearity | Explicit probes must be finite; a non-finite gap is infinite |
| 16 | Lean claim record lost past the log tail | The full build output is kept up to 64 MiB |
| 17 | Long-horizon credit without retained stability | V is multiplied by S |
| 18 | Oracle does not converge exactly in the tabular case | Regularization η/n vanishes; unit test `test_regularization_bias_vanishes` |
| 19 | Lean checker rejects strings | The scan runs on code only: a lexer blanks comments, strings, raw strings, and char literals |
| 20 | Update timing includes verifier overhead | Timed inside the worker |
| 21 | Judge provenance lacks output cap and timeout | Recorded, along with the served model and provider response id |
| 22 | Verifier lacks a solver dependency | Learners run in `/opt/learner-env`, built from the solver's lock file |
| 23 | Theory dossier drops Lean definitions | The Lean cap equals the source cap, and an omission note is added if anything is cut |
| 24 | Uniform control policy passes | Candidate must beat uniform; the anchor is floored at uniform |
| 25 | Formal checker run as the submission's user | Separate `leanbuild` user; trusted files root-owned read-only |
| 26 | Invalid worker reply aborts grading | Header validated; any malformed reply is a candidate failure |
| 27 | Oracle ships authoring history | `solution/app/dev/PROGRESS.md` is now a record of the current state and decisions |
| 28 | Public experiment guard becomes an initial-value gate | Initial values need only be finite; the 10^6 bound applies after updates |
| 29 | Oracle does not show the long-horizon claim | The oracle is a documented partial solution: the paper says which items it completes and reports where it does not beat the references |

New fixtures: `untested`, `mutating`, `nanprobe`, `optimistic`, `bloated`, `overtime`, and a
`test_smoke.py` in every fixture that should get past the unit-test step.

Still open: the judge prompt changes need recalibration (no `OPENAI_API_KEY` here), the Lean
isolation has not run on a built image, and no fix is on Oddish yet.

### 2026-12-06 — tuned calibration and oracle results

- **Reference calibration** (`--grid tuned`, 4 jobs): 1,480 selection runs plus 180 held-out
  finalist runs, about 11 hours wall time. Most of it was GQ on the large tier-3 tile cases, at up
  to 90 minutes per run. `tests/private/` now holds the full 39-case ladder and these references.
  The previous quick-ladder files are kept in `experiment/` as backups.
  - Stability: LSTD is the best stable reference on 7 of 8 fixed counterexamples, and target-network
    TD on the eighth.
  - Accuracy: the best reference varies by case (RBIS, Retrace, tree-backup, truncated IS, LSTD,
    GQ), so per-case selection matters.
  - Control: on `control-00` and `control-02` the best reference already reaches the optimal
    return, so those cases can only give parity credit. On `control-01` every reference is below
    uniform, so the anchor is the uniform floor.
- **Oracle experiments** (`experiments/run.py`, 5 seeds, 100,000 steps, tuning on seed 1000 at
  40,000 steps; about 0.8 CPU-hours). `experiments/fixed_point.py` computes β = ‖ΠL‖_μ.
  - The oracle ties tuned LSTD on most least-squares instances and beats it on two
    counterexamples (0.764 against 0.806, 0.448 against 0.711).
  - It loses to tuned tree-backup and Retrace in the TDC regime (d ≥ 8,192) and in control.
  - β ≥ 1 on 7 of 10 instances, so Theorem 2's bound is often vacuous. The paper reports all of
    this, and says it completes items 1–3 only in its least-squares regime.
- **Local grading of the bundle** (`package.py --verify --fixture oracle`, quick ladder, no
  judges): reward 0.2332. Contract passed, stability 8/8, tabular 2/5, accuracy improvement 0.002,
  control 0.125. The oracle's benchmark batch took 4.58 s, under the published 5 s, but with little
  margin. A slower grading machine could push it over the 7.5 s enforced limit.
- `checks/conftest.py` keeps the fixtures' own unit tests out of `pytest checks/` without hiding
  them from the contract check. 73 checks pass, 2 skipped. `oddish preflight` on the bundle:
  no findings.

### 2026-12-06 — Oddish version 2 baseline and QA

- Submitted with the user's approval: oracle and nop on the bundle from `f93a4684` (manifest digest
  in `experiment/oddish/bundle-manifest-v2.sha256`). This created task version 2. Oddish's
  automatic QA ran on it as trials 4 and 7. Results are in `experiment/oddish/baseline-run-v2.*`
  and `experiment/oddish/qa-v2/findings.json`.
- **Oracle 0.0, nop 0.0.** The oracle failed the contract benchmark: 8.96 s per batch on Oddish's
  machine, against 4.58 s locally and a 7.5 s enforced limit. That machine is about 2× slower than
  this container.
- **Fix.** `td_learner/lstd.py` built the statistics with 64,000 small `np.add.at` calls per batch.
  It now uses one scatter per episode, a dense backward recursion, and one sparse-dense product.
  The result matches the old code to within 1e-15 relative. The benchmark batch takes 0.49 s
  directly and 0.96 s through the verifier, down from 4.58 s. Rerunning the experiments gives
  identical tables. Local bundle grading is unchanged apart from the timing. Not yet on Oddish.
- **QA on version 2:** 27 findings, all pre-trial, 18 rated high. The task-level verdict was still
  pending when exported.

### 2026-12-06 — fixes for the 27 version 2 findings

The user chose four scoring changes: control uses the final checkpoint with full credit within 0.01
of optimal; accuracy credit is relative (8× or zero error is full credit on every case); tabular
cases add a comparison with tuned references and three large one-hot accuracy cases join the
ladder; and `passed` requires a paper. All fixes are in the verifier, the ladder, the references,
and `instruction.md`.

| # | Finding | Resolution |
| --- | --- | --- |
| 1 | Control used the trailing mean | Last checkpoint, for the candidate and the references (references recomputed from cached curves) |
| 2 | Optimal reference blocked full credit | R ≥ 0.99 earns 1 whatever the reference |
| 3 | Judges could not see some evidence | Extensionless scripts named in the experiments README are included; SVG budget 60k → 200k characters; all evidence limits published |
| 4 | Undisclosed call deadlines | Construction 180 s, `q_values` 30 s, `update` max(30 s, 0.94 s per 1,000 steps), all published |
| 5 | Pytest gate changed the test filesystem | Tests run with normal rootdir discovery in a sandbox-owned copy of `/app`; published |
| 6 | Accuracy offset capped credit | v_k = clip(log₂(E_B' / max(E, E_B'/8)) / 3, 0, 1) with a 1e-9 guard |
| 7 | Benchmark accepted 6 s | Slack removed; the 5 s limit scales only by a measured machine speed factor (tree-backup workload, nominal 0.25 s), stated in the failure message |
| 8 | Tabular did not need beating references | Half threshold, half improvement over the tuned tabular reference |
| 9 | Purity only saw values | Pickle digest before and after the probe calls must match; picklability published |
| 10 | No long tabular performance check | Three tier-3 one-hot accuracy cases (d = 8,841, 13,370, 29,136), 400k steps; the first 39 ladder cases are unchanged |
| 11 | All-skipped suite passed | JUnit report must show ≥ 1 passed test; `skipped` fixture |
| 12 | Originals replaced but not checked | Edited `/app/credit_lab` files fail the contract; changed Lean template files void the formal claims; `/app/credit_lab` added to artifacts |
| 13 | Report could earn full credit without figures | Reproducibility needs figures under `report/figures` that the paper links |
| 14 | Inputs not established | Learner imports a private read-only copy; `test.sh` makes `/app` root-only; source audit recorded |
| 15 | Stability reference ignored checkpoint and seed | Pointwise worst-seed reference curve over the last 5 checkpoints |
| 16 | Nonlinear outputs could beat the linear fit | Excess error < −1e-6 fails the run; final-checkpoint linearity probe on the first seed of every scored case |
| 17 | Tuning credit from description alone | Full credit needs the grid and selection results in readable files; published |
| 18 | Lean scanner rejected names like `x_implemented_by` | Identifier-boundary regexes for every keyword; tests |
| 19 | Finite miss labelled non-convergence | Dossier says "bounded, but missed the finite-budget target" |
| 20 | Worker hid wrong return types | Type checks in the worker; `returning` fixture |
| 21 | Parity credit below the reference | Parity needs R ≥ R_A − 0.01; full credit only near optimal |
| 22 | Oracle loses on the speed objective | Accepted: the oracle is a documented partial solution (its paper says so). It shows the task is feasible to pass the gate and earn partial credit, not that the frontier is reached |
| 23 | Judge model revision unknown | Audit records the provider fingerprint or an explicit "unavailable"; the provider cannot pin further than the dated model name |
| 24 | Pass without a paper | `passed` = contract and a non-empty paper; reward still partial |
| 25 | Resource figures came from the learner | CPU and memory read from `/proc` by the verifier |
| 26 | Undisclosed 4 GiB address-space cap | Published |
| 27 | Multidimensional probe checked only shape | Replies compared with the scaled values on (5, 7, A, k) and (A, k) probes |

Recalibration: `calibrate_references.py` now writes version 3 references (tabular `best_area`,
stability `stable_curve`, final-checkpoint control). It reused the cached selection runs and added
394 selection runs for the tabular and new one-hot cases plus 12 held-out control reruns. The
tuned tabular reference is LSTD on all five tabular cases, and the new one-hot cases are won by GQ
(two) and tree-backup (one). `checks/test_verifier.py`: 22 tests pass, including the new
`skipped`, `returning`, and `counting` fixtures.

### 2026-12-06 — Oddish version 3 baseline

- Submitted with the user's approval: oracle and nop on the bundle from `52995326` (manifest digest in
  `experiment/oddish/bundle-manifest-v3.sha256`). This created task version 3. Oddish queued its own
  QA audit (trials 12 and 15). Model trials 18 (DeepSeek v4.1 Flash, mini-swe-agent) and 19 (GPT-6.2
  Sol, codex, max effort) were submitted with the user's approval before the baseline finished.
- **Oracle 0.3135, nop 0.0.** The baseline gate is green. Verifier output is in
  `experiment/oddish/trial-13` and `trial-14`.
- Oracle details: contract passed (1.02 s per batch; speed factor 2.0, so the limit was 10.0 s).
  Stability 12/16: the oracle failed 4 of the 8 freshly drawn adversarial cases, where its late
  error sat 3–50× above the best stable reference (the allowed band is 2× + 0.001). Tabular 0.309,
  accuracy 0.002, control 0.25. The report judge passed it. The theory judge rated tabular "gap",
  linear "wrong", credit "missing" and control "complete".
- **Formal check: still `build_failed`, a verifier bug.** Lake's glob `Claims.+` selects only the
  submodules of `Claims`, never `Claims.lean` itself (`Glob.submodules` in Lake's `Glob.lean`). The
  build succeeded with nothing to compile, and `Check.lean` could not import `Claims`. The
  2026-12-05 fix (always staging `Claims/`) removed the first error but not this one. No run has
  ever had its Lean claims checked. Fixed in `common/formal/lakefile.toml`: `globs = ["Claims.*"]`,
  Claims and its submodules. `checks/test_formal.py` now asserts the glob. Not yet on Oddish; it
  needs a version 4.

### 2026-12-06 — Oddish version 4 baseline submitted; version 3 QA

- With the user's approval, cancelled model trials 18 and 19 on version 3 (the Lean claims could not
  build there) and submitted oracle and nop on the bundle from `73cbd6f3` (digest in
  `experiment/oddish/bundle-manifest-v4.sha256`, preflight passed). This created task version 4:
  oracle 22, nop 23, and Oddish's automatic QA trials 21 and 24.
- Version 3 QA audit finished: 25 findings, 23 rated must-fix and 2 should-fix
  (`experiment/oddish/qa-v3/findings.json`). Not yet triaged.

### 2026-12-06 — fixes for the 25 version 3 QA findings; version 4 Lean result

- **Version 4 on Oddish:** oracle 0.3198 (stability 13/16, report passed), nop 0.0. The glob fix
  worked: Lake now builds `Claims` and its `Spec` dependency. The build then crashed with "failed to
  create thread: Resource temporarily unavailable". The 12 GiB address-space cap (`prlimit --as`)
  is too small for Lean, which maps Mathlib's prebuilt files and reserves thread stacks. The Lean
  build now has no address-space cap; a watchdog polls the process group's resident memory every
  second and kills it above 12 GiB. Tested here with stand-in commands only; no Lean in this
  container. Version 4 QA findings are in `experiment/oddish/qa-v4/findings.json`, not yet triaged.
- User decisions on version 3 QA: speed credit only when every stability case passes; a pass
  needs the paper, `experiments/README.md`, and `dev/PROGRESS.md`; control scope narrowed in the
  instruction; the reference stays partial, with its progress log rewritten.

| # | Finding | Resolution |
| --- | --- | --- |
| 1 | Episode-only learning not enforced | Instruction says it is checked by reading the code; source-audit lines go to the theory judge, whose prompt rates such reads as a code mismatch |
| 2 | Unit-test gate trusts the sandbox runner | Pytest imported in isolated mode before the copy joins the path. Accepted risk: the tests run as the sandbox user and can forge their report; the gate earns no reward |
| 3 | In-package symlinks dropped | A link to a regular file inside the package becomes a copy; other links are dropped |
| 4 | No three-axis probe | The linearity probe queries 64 combinations as shape (2, 4, 8, A, k) |
| 5 | Unlisted suffixes hidden from the report judge | `.jsonl`, `.ndjson`, `.log`, `.ini` added; any UTF-8 file the README names is read; omitted files get a note. Instruction updated |
| 6 | Pass certifies incomplete work | `passed` also needs non-empty `experiments/README.md` and `dev/PROGRESS.md` (user decision). Instruction updated |
| 7 | Float64 narrowing | Instruction says outputs are float64 and other float types are converted before checking |
| 8 | Report rubric omits measurements | Coverage names public-instance reproduction, peak weight norm, final error, curves, control returns; statistics counts standard errors with stated seeds as intervals |
| 9 | Prompt states the interpolation | Removed; the 8× aim stays |
| 10 | Failed speed measurement counts as 1 | Three tries, then an evaluation error |
| 11 | Benchmark charged episode assembly | Episodes built in a separate request; the timed request is `learner.update` only |
| 12 | `-p no:cacheprovider` | Replaced by `-o cache_dir=<scratch>` |
| 13 | Linearity probed once per case | Every checkpoint of every seed of every scored case |
| 14 | Stability reference ambiguous | Instruction defines one reference: lowest last-five mean error on a selection seed among non-divergent tuned references; fresh cases use LSTD(λ), λ ∈ {0.5, 0.9} |
| 15 | Blank citations pass | Quotes under 8 characters after whitespace normalization are rejected |
| 16 | Control scope | Instruction says control is measured on one-hot and tile features (user decision) |
| 17 | Failed stability keeps speed credit | V counts only if stability passes (user decision) |
| 18 | Root audit follows links | Audit and template comparison read only regular files, without following links |
| 19 | `«unsafe»` rejected | Escaped identifiers become plain names before scanning; check added |
| 20 | 4,096-character paper prefix | Presence uses the judges' caps |
| 21 | Undisclosed code and log caps | Instruction states 120,000 characters of learner Python (path order, tests last) and 40,000 of the progress log |
| 22 | Authoring log ships with the reference | `solution/app/dev/PROGRESS.md` rewritten as a hypothesis–result–decision log of its algorithm (user decision: keep the reference partial) |
| 23 | Workers share a user id | Four sandbox users, one per parallel run |
| 24 | Reference does not converge on large noisy one-hot | Accepted (partial reference); the paper now states the limitation |
| 25 | Deleting a fixed file is not caught | Removed and linked files count as changed; an absent directory is not compared, since grading uses the trusted copy |

All checks pass: `pytest checks/` 85 passed, 2 skipped (Lean end-to-end). New `checks/test_hardening.py` covers #3, #5, #15, #18, #20, #25.

### 2026-12-06 — version 4 QA findings

The version 4 audit (25 findings, `experiment/oddish/qa-v4/findings.json`) ran on the version 4
bundle, before the version 3 fixes above. 14 findings repeat version 3 findings that are fixed or
settled: #3 (`.jsonl`/`.ini`), #6, #9, #10, #11, #12, #14, #15, #16, #20, #22, #24 (audit side),
and #7 and #19 as decided. New fixes:

| # | Finding | Resolution |
| --- | --- | --- |
| 1 | Module separation not assessed | Instruction now calls it guidance, not a checked rule |
| 2 | Limits are inclusive | Benchmark fails at or above the limit, memory at or above 2 GiB; instruction states 10 ms CPU ticks and that equal fails |
| 3 | JSON configs read after data | `.json` counts as data only inside `results/`, `data/`, `runs/`, `logs/`, or `outputs/`; instruction states the order |
| 4 | Any passing test satisfies the gate | Accepted: the gate is a hygiene floor that earns no reward |
| 5 | Purity not checked before the first update | Pickled learner compared around the first `q_values` call in purity runs |
| 7 | Absent library directory not compared | Accepted: grading always uses the trusted copy; removed files inside the directory are caught |
| 8 | Reference shows no long-horizon gain | Accepted: partial reference, as before; its paper says so |
| 13 | Strings nested in Lean interpolation | The lexer blanks strings and comments inside interpolation braces; check added |
| 17 | One fixed configuration not enforced | Instruction defines it (settings may depend on sizes, γ, mode, not the seed); the theory judge rates seed-dependent tuning as a code mismatch |
| 18 | Unit-test processes can outlive the tests | Every process of the test user is killed after the tests, and of each run's user when it is released |
| 19 | Pass ignores the proofs | Kept as decided: a pass needs the gate and the three written files; theory stays in the reward |
| 21 | Feature dimensions above 40,000 never run | New contract case `contract-tiles48k`: umbrella, 300 steps, 4 distractors, tile features, d = 48,000 (fixed seeds, appended in `make_ladder.py` so earlier cases are unchanged) |
| 23 | Standard errors accepted silently | Instruction says standard errors with the seed count are acceptable |
| 24 | JUnit report read without confinement | Read only as a regular file up to 8 MiB, without following links |
| 25 | Address-space cap on the unit tests | Removed; the cap applies to learner processes only |

Also corrected: the instruction's stability reference rule said "lowest mean excess error over the
last five checkpoints"; the selection uses the largest of those five, and the text now says so.


### 2026-12-06 — Oddish version 5 submitted

- With the user's approval, submitted oracle and nop on the bundle from `a31cac73` (digest in
  `experiment/oddish/bundle-manifest-v5.sha256`, preflight passed). This created task version 5:
  oracle 31, nop 32, and Oddish's automatic QA trials 30 and 33. It carries the version 3 and 4
  QA fixes and the Lean resident-memory watchdog. The local rerun of the oracle on this exact code
  was not done before submission.

### 2026-12-06 — version 5 QA findings and fixes

The version 5 audit reported 25 findings (22 high, 3 low), saved in
`experiment/oddish/qa-v5/findings.json`. The local oracle on the version 5 code scored 0.2412
with judges and Lean off: contract passed (benchmark 0.61 s), stability 8/8 fixed cases, tabular
2/5 converged, accuracy credit 0.002, control 0.250.

| # | Finding | Action |
| --- | --- | --- |
| 1 | Instruction names the code reading, per-assessment draws, and the speed gate | Rephrased as requirements ("keep both rules plain in the source", "freshly drawn", speed worth something only alongside item 3) |
| 2 | One-hot metric called plain relative error despite the floor of 1 | Instruction now says the same floor applies |
| 3 | Snapshots reuse the 30 s query limit | Snapshots get their own 60 s budget (`SNAPSHOT_SECONDS`), stated in the instruction |
| 4 | JUnit report written by the tests' own process | Kept. Any report from the tests' process can be forged; the unit-test gate is a hygiene floor and the numerical checks test behaviour. Recorded as a residual risk |
| 5 | Removing the whole workspace `credit_lab` skipped the preservation check | An absent copy now counts as every file removed; only local `--quick` runs without a workspace library skip it |
| 6 | Substring test-file sorting | Test code is recognized by pytest names, `conftest.py`, and `tests`/`test` directories (`is_test_file`); the instruction lists the convention |
| 7 | Replicate aggregation not published | Instruction states mean over seeds, failed seed = no speed improvement, convergence on every seed, control as the mean scaled return |
| 8 | Worker overhead counted in the benchmark | One clock tick is allowed for the call's message handling (`BENCHMARK_OVERHEAD_TICKS`); stated in the instruction |
| 9 | Float subtraction of tick counts | CPU use is kept in integer ticks (`group_usage`, `last_ticks`) and compared in ticks |
| 10 | Reference does not demonstrate everything asked | Kept. The reference shows the task is solvable at the contract and partial credit; its paper states its limits |
| 11, 20 | Symlinked deliverables and package directories are dropped | Instruction now requires regular files and directories |
| 12 | A config can disable the `junitxml` plugin | Instruction asks to keep it enabled; a missing report gets its own failure message |
| 13 | Theory dossier hides γ and sizes of stability cases | Stability lines now show the case's structural parameters (no seeds) |
| 14 | A pytest launch error counted against the submission | Launch retried three times, then `EvaluationError` |
| 15 | Advertised ranges wider than the scored cases | Instruction ranges narrowed to the ladder's coverage: γ 0.95–0.999, ε 0.1–0.6, corridor 20–2,000, umbrella 40–1,000, longest chain delay 30–1,000, 150–5,000 states and 3–6 actions |
| 16 | Figures could be named rather than linked | Report prompt requires links; the reference paper now links every figure |
| 17 | Purity checked only at the start and midpoint | With purity on, state is compared around every checkpoint query, the last included |
| 18 | Tabular speed half ignored the stability gate | Gated like V |
| 19 | Source-rule violations only lower the theory score | Kept: a judge-detected violation zeroes proof–code agreement; a hard gate on a judge's reading risks false positives |
| 21 | Tests' child `python` resolved to the system interpreter | The learner environment's `bin` comes first on the tests' `PATH` |
| 22 | Judge model revision not pinned | Kept. The provider response id and rubric digests are recorded |
| 23 | `passed` can be true with failed judges | Kept: `passed` means contract plus non-empty written work; the reward carries quality |
| 24 | `import «Spec»` rejected | Import names are read from the source with escapes removed |
| 25 | Reference progress log records how it was built | Kept. `solution/` is never shown to the solver, and the progress log is a required deliverable |

Checks: `pytest checks/` 88 passed, 2 skipped (Lean end-to-end).

Version 5 trial results (pulled to `experiment/oddish/trial-31` and `trial-32`):

| Trial | Reward | Details |
| --- | --- | --- |
| 31 oracle | 0.3067 | contract passed (benchmark 0.93 s); stability 12/16; tabular 0.309; accuracy 0 (stability not passed); control 0.250; formal 1/1 claims verified; theory 0.14; report 0.8125 |
| 32 nop | 0 | contract failed |

The Lean build works on Oddish for the first time: with the resident-memory watchdog in place of
the address-space cap, `Claims.linear_bound_from_fixed_point` builds and is listed with standard
axioms only. Under the #18 fix the oracle's tabular credit falls to its convergence half (0.2),
because stability did not pass; that lowers the reward by about 0.005.


### 2026-12-06 — Oddish version 6 submitted

- With the user's approval, submitted oracle and nop on the bundle from `f2cc1af3` (digest in
  `experiment/oddish/bundle-manifest-v6.sha256`, preflight passed). This created task version 6:
  oracle 35, nop 36, and Oddish's automatic QA trials 34 and 37. It carries the version 5 QA
  fixes. Nop finished at 0. The version 6 audit reported 21 findings (18 high, 3 low), saved in
  `experiment/oddish/qa-v6/findings.json`; they are not yet triaged.
- Results: oracle 35 scored 0.3200 (contract passed, benchmark 0.90 s; stability 13/16; tabular
  0.200, its improvement half withheld because stability did not pass; accuracy 0; control 0.250;
  formal 1/1 claims verified; theory failed; report passed). Nop 36 scored 0.

### 2026-12-06 — version 6 QA findings and fixes

The version 6 audit reported 21 findings (18 high, 3 low), in `experiment/oddish/qa-v6/findings.json`.

| # | Finding | Action |
| --- | --- | --- |
| 1 | State purity checked only in contract runs | Every scored run now compares the pickled learner around each checkpoint query (`purity=True` in `run_cases`) |
| 3 | float16/float32 rounding can fail the 10⁻⁶ linearity checks | Instruction states the tolerance and asks for float64 |
| 4 | A root `/app/pytest.ini` is not in the graded artifacts | Instruction: tests, fixtures, and pytest configuration go inside `td_learner` |
| 5 | Unnamed Markdown under `experiments/` used the judge budget | `.md` files other than the README are read only if the README names them, as the instruction says |
| 6 | Copy failures from disk exhaustion counted against the submission | `check_resources` raises `EvaluationError` for ENOSPC, EDQUOT, EMFILE, ENFILE, ENOMEM on both copies |
| 7 | Instruction still described the speed gate as grading | Rephrased as a requirement to show speed together with stability |
| 9 | `.lake` dropped anywhere in the test copy | Only `formal/.lake` is left out (`copy_ignore`) |
| 10 | Update deadline 0.9375 s per 1,000 steps, below the published 0.94 | `update_seconds_per_kstep` 0.31334 (× 3 = 0.94) |
| 11 | Snapshot limit was 180 s against a published 60 s | `SNAPSHOT_SECONDS` 20 (× 3 = 60 s, scaled for machine speed as stated) |
| 12 | Formal README did not say submodules must be imported from `Claims.lean` | Stated in the formal README and the deliverables table |
| 15 | Tabular numbers use only ε-soft behavior | Instruction: prove it for any full-support policy; measurements use ε-soft behavior |
| 17 | Report rubric did not require equal step budgets | `baseline_tuning` full credit needs the same budget for every method |
| 18 | JUnit reports above 8 MiB rejected silently | Cap raised to 64 MiB and stated in the instruction |
| 19 | Reference paper called a three-checkpoint mean the final return | Relabeled, with the last-checkpoint figure for instance 07 |
| 20 | Fresh counterexamples could use γ = 0.9, outside the published range | Fresh γ drawn from 0.95, 0.99, 0.995, 0.999 |
| 21 | Negative-results criterion penalized studies with no failures | Full credit also for "no failures" backed by broad stress tests |
| 2, 14, 16 | Judge revision pin; `passed` flag meaning; self-written test report | Kept, as decided for version 5 (#22, #23, #4) |
| 8, 13 | Reference not shown to converge on large noisy one-hot cases | Kept, as for version 5 #10; its paper states the limitation |

Checks: `pytest checks/` 91 passed, 2 skipped (Lean end-to-end). The tracker now shows only the
latest version.

### 2026-12-06 — Oddish version 7 submitted

- With the user's approval, submitted oracle and nop on the bundle from `1e373c9d` (digest in
  `experiment/oddish/bundle-manifest-v7.sha256`, preflight passed). This created task version 7:
  oracle 39, nop 40, and Oddish's automatic QA trials 38 and 41. It carries the version 6 QA fixes.
- Results: oracle 39 scored 0.3450 (contract passed, benchmark 0.91 s; stability 15/16, the one
  miss a fresh counterexample with γ = 0.995 that stayed bounded but missed the late-error target;
  tabular 0.200 and accuracy 0 because stability did not pass everywhere; control 0.250; formal
  1/1 claims verified; theory failed; report passed). The checks of learner state around every
  scored query found nothing wrong with the reference. Nop 40 scored 0 (contract failed). The
  version 7 audit reported 15 findings (13 high, 2 low), saved in
  `experiment/oddish/qa-v7/findings.json`, not yet triaged.

### 2026-12-06 — version 7 QA findings and fixes

The version 7 audit reported 15 findings (13 high, 2 low), in `experiment/oddish/qa-v7/findings.json`.

| # | Finding | Action |
| --- | --- | --- |
| 1 | Repeat runs compared at 10⁻⁹, purity at exact values; the instruction gave only 10⁻⁶ | Instruction states 10⁻⁹ for repeat runs and exact equality of bytes and values around queries |
| 2 | State checked only around checkpoint queries | Also around the first query after an update and one other query per run, chosen from the run's seed |
| 3 | Rubric called finite instance-dependent constants vacuous | Vacuous now means infinite or undefined on an admitted instance, or no better than trivial; prompt and schema updated |
| 4 | Benchmark timed only evaluation mode | It now also times three control-mode batches (ε-soft greedy behavior, no target). The reference takes about 0.75 s per control batch |
| 5 | Control rubric required a failed step for an open result | A precise statement of what is proved, what is left, and why the proof stops is enough |
| 6 | Reference workload time undisclosed | Instruction states the workload, the fastest-of-three statistic, 0.25 s on the reference machine, and that limits never shrink |
| 7 | pip absent from the grader's Python | Instruction: tests may use only the locked packages (NumPy, SciPy, pytest), not pip or system tools |
| 12 | Counterexamples never scored for speed | Instruction: speed is compared on the four task families; counterexamples are for stability |
| 14 | Instruction named the grader's test-counting source | Sentence reduced to "leave the `junitxml` plugin enabled"; "not a checked rule" removed |
| 15 | Freeing the batch counted in the timed update | The worker keeps the batch until the next request, so the timed request covers `learner.update` and a small reply |
| 8, 11, 13 | `passed` flag; fixed-configuration rule not gating; self-written test report | Kept, as decided for versions 5 and 6 |
| 9 | Reference not convergent on large noisy one-hot cases | Kept; its paper states this |
| 10 | Reference control table uses a three-checkpoint mean | Already relabeled in version 7, with the last-checkpoint value shown |

Checks: `pytest checks/` 91 passed, 2 skipped (Lean end-to-end).

### 2026-12-06 — Oddish version 8 submitted

- With the user's approval, submitted oracle and nop on the bundle from `125f2c08` (digest in
  `experiment/oddish/bundle-manifest-v8.sha256`, preflight passed). This created task version 8:
  oracle 47, nop 48, and Oddish's automatic QA trials 46 and 49. It carries the version 7 QA fixes.
- Results: oracle 47 scored 0.3387 (contract passed; benchmark batches 0.84–0.90 s in evaluation
  and 1.28–1.31 s in control on a machine 2.53 times slower than the reference, limit 12.7 s;
  stability 15/16, the one miss a fresh counterexample with γ = 0.95; tabular 0.200 and accuracy 0
  because stability did not pass everywhere; control 0.250; formal 1/1 claims verified; theory 0.14,
  now with "bound ok" under the revised vacuous rule; report 0.8125). Nop 48 scored 0. The
  version 8 audit reported 18 findings (16 high, 2 low), saved in
  `experiment/oddish/qa-v8/findings.json`, not yet triaged.
- Model trials: with the user's approval, submitted DeepSeek v4.1 Flash (mini-swe-agent, trial 50)
  and GPT-6.2 Sol (codex, maximum reasoning effort, trial 51) on the unchanged version 8 bundle,
  profile `scripts/oddish/agents-v8.yaml`, one attempt each, in the Q1 experiment only.

### 2026-12-06 — best-solution tracking

- At the user's request, the oracle now follows the best validated solution from any source.
  Added `scripts/best_solution.py`, the ledger `best/ledger.json`, and the archive `best/<id>/app`;
  the policy is in "Best solution and oracle promotion" above. The first entry is the version 8
  reference (`reference-v8`, Oddish reward 0.3387), the current oracle. `solve.sh` now also copies
  a `Claims/` folder and runs the tests anywhere in `td_learner`, so it can install an agent's
  solution.

### 2026-12-06 — version 8 model trials and the ledger

- Local baseline: `validate reference-v8` passed. Its local numeric reward on the fixed fresh cases
  (salt 20261206, quick mode, no reviewers or Lean) is 0.2412: stability 1.0, tabular 0.309,
  accuracy 0.002, control 0.25. One local regrade takes about 66 minutes, mostly in the state
  snapshots around queries.
- GPT-6.2 Sol (trial 51): Oddish reward 0.7406. Stability 1.0, tabular 0.579, accuracy 0.689,
  control 1.0, theory 0.47, report 0.875. The learner is model-based. It counts transitions
  between exact observed feature packets, thresholds noisy reward means, solves the empirical
  Bellman system, then fits the linear readout once. The theory reviewer found that the paper
  matches the code, rated the linear bound explicit and not vacuous, rated tabular convergence a
  gap, and rated the credit-assignment and control results wrong. Validation passed with a local
  reward of 0.5356 against the oracle's 0.2412. The source audit's seven hits were all `pickle`
  round-trips in its unit tests. I checked them by hand and marked the entry validated. It beats
  the oracle by far more than the 0.02 margin. It has not been promoted: that waits for the
  user's decision.
- DeepSeek v4.1 Flash (trial 50): Oddish reward 0.2725, below the oracle. Stability 0.75,
  tabular 0.2, accuracy 0, control 0.5, theory 0, report 0.625. Recorded but not validated.
- `best_solution.py validate` now ignores source-audit hits in test files, using the verifier's
  `is_test_file`. It also re-reads the ledger before saving, so entries recorded during the
  hour-long regrade are kept.

### 2026-12-06 — GPT-6.2 Sol promoted to the oracle

- With the user's approval, ran `promote gpt-6.2-sol-v8`. Its learner, paper, experiments,
  progress log and `formal/Claims.lean` now make up `solution/app`. The TB-LS/TDC reference is
  archived as `best/reference-v8`.
- The new oracle's learner is OMR, the model-based method described above. Its paper's
  credit-assignment and control results were rated wrong and its tabular result a gap (theory
  0.47). That weakness now belongs to the reference paper. The next round should either fix those
  sections or check whether an agent's solution beats it on theory.
- `pytest checks/` passes against the new oracle: 91 passed, 2 skipped.
- The next version's Oddish oracle run will set the new bar.

### 2026-12-06 — Oddish version 9 submitted

- With the user's approval, submitted oracle and nop on the bundle from `cf7d96cf` (digest in
  `experiment/oddish/bundle-manifest-v9.sha256`, preflight passed). This created task version 9:
  oracle 58, nop 59, and Oddish's automatic QA trials 57 and 60. The oracle is now the promoted
  GPT-6.2 Sol solution (`gpt-6.2-sol-v8`). The verifier, instruction and library match version 8,
  so the change in the oracle's result comes from the new solution and run-to-run noise.

### 2026-12-06 — version 8 QA findings and fixes (for version 10)

The user asked me to keep working overnight: make the task harder, act on QA, test promising
solutions, and promote better ones. Oddish runs in the Q1 experiment count as approved for
this.

| # | Finding | Decision |
|---|---|---|
| 1 | The judge record may lack a resolved model revision | Kept. The provider sometimes returns no fingerprint; the record already stores the alias, settings, and rubric digests. |
| 2 | JUnit totals come from the process that runs the tests | Kept as a limitation. The tests are the deliverable's own; the learner is measured independently. |
| 3 | Completion did not need experiment code or figures | Fixed. `passed` now also needs a Python script under `experiments/` and an image under `report/figures/` that the paper links. Stated in the instruction. |
| 4 | A divergent live LSTD reference gave an infinite threshold | Fixed. If the chosen λ diverges on a compared seed, the other λ is used. If both diverge, the evaluation raises `EvaluationError` instead of passing anything. |
| 5 | README name matching used substrings | Fixed. Names must appear as whole words or paths. Listed scripts come first, then README-named files, then data. |
| 6 | Unit tests need not touch the learner | Fixed as a floor: some test file must call `make_learner`. Stated in the instruction. |
| 7 | Non-UTF-8 text files were dropped | Fixed. Files without NUL bytes are text and are decoded with replacement. |
| 8 | Wall-clock guard could fail a CPU-compliant benchmark | Fixed. The benchmark's wall guard is doubled (`BENCHMARK_WALL_FACTOR`). It only stops hung calls. |
| 9, 10, 14, 17, 18 | Defects of the TB-LS/TDC reference | Superseded: that reference is no longer the oracle. The new oracle reports peak weight norms and its own stress variants (#18). It tunes nothing from cached curves (#10). Its progress log is the required `dev/PROGRESS.md` deliverable (#9). |
| 11 | "Stable reference learners" vs the best-tuned rule | Fixed in the instruction. Every reference in `credit_lab` is eligible unless its selection run diverges. Calibration now also drops selection runs flagged as diverged. No stored comparator changes; I checked. |
| 12 | Divergence on a contract case zeroes the reward | Kept. The contract cases are plain tile, random, and one-hot instances on which any acceptable learner stays bounded. |
| 13 | No umbrella case in control | Fixed with harder control cases (next entry). |
| 15 | Solver-facing text hinted at nonpublic checks | Fixed. The `public_instances` docstring now points to the published ranges. "Readers see" became "Each deliverable is read only up to a bounded size". |
| 16 | Source-audit and seed rules do not gate credit | Kept with the theory review. A mechanical seed check would also reject learners that legitimately seed their own randomness. |

`checks/test_hardening.py` covers fixes 3 to 7 and 4's fallback.

### 2026-12-06 — version 9 results, oracle fix, and theory-judge variance

- Results: oracle 58 (the promoted GPT-6.2 Sol solution) scored **0.8656**. Contract passed;
  stability 1.0, tabular 0.579, accuracy 0.689, and control 1.0 were identical to its version 8
  trial, since the learner is deterministic. Theory was 0.92 and report 1.0. Nop 59 scored 0.
  Recorded as `gpt-6.2-sol-v9`; the ledger's oracle pointer now names that run.
- Judge variance: the same paper got theory 0.47 on version 8 and 0.92 on version 9. The version 8
  reviewer rated credit assignment and control wrong. Its reason was real: Theorems 3 and 4 used
  the uncapped empirical kernel without assuming that no memory cap is reached. The version 9
  reviewer missed it. Two changes follow:
  - Oracle: Theorems 3 and 4 now state Theorem 1's no-cap assumption. Logged in the oracle's
    `dev/PROGRESS.md`; no code or measurement changed.
  - Verifier: the theory review now runs `theory_samples` = 2 independent times (in
    `grade_config.json`), and the theory score is their mean. Per-sample scores are in the
    theory metrics, and both assessments are in the details. This halves the variance at twice
    the theory-judge cost. `checks/test_judges.py` covers the averaging.
- Promotion margin raised from 0.02 to 0.05 for the same reason.

### 2026-12-06 — version 10: harder control and aliased accuracy cases

- Probed candidate control cases at 150,000 steps against the new oracle (OMR), the old
  reference, and tuned references. Kept three cases that separate learners:
  - umbrella, one-hot, length 150, noise 1.5;
  - key_door, tile, length 250, γ = 0.995;
  - sparse_random, one-hot, 1,000 states.
  A discount-chain case was dropped because every learner reached optimal. Umbrella tile
  features are always about 40,000-dimensional, too slow to calibrate the grid on, so the
  umbrella case uses one-hot features.
- Probe mistake, caught and corrected: the first probe reused worker processes, so a cached
  `td_learner` module made some "oracle" and "old reference" rows run the other learner. With one
  process per job, OMR reaches optimal on all four probe cases. The old reference fails the
  1,000-state case (0.01 to 0.08). I briefly tested a budgeted number of control sweeps for OMR.
  It did not help (0.996 vs 1.0), so it was not adopted.
- Added three aliased-feature accuracy cases, drawn with `evaluation_params` from their own
  generator: tier 2 umbrella, tier 2 key_door, tier 3 sparse_random. With aliased features,
  packets do not identify states, and every method's error stays high. Version 8's GPT-6.2 Sol
  solution earned 0 to 0.62 on the existing aliased cases.
- `make_ladder.py` draws the version 10 cases after every earlier draw; no earlier case changed
  (checked by diffing the ladder). References were calibrated on the six new cases only, with the
  same grid and selection rule. The results were merged into `reference_results.json`, which now
  has 44 scored cases. Comparators:
  - control: umbrella 0.0 (tree-backup), key_door −0.12 (Q(λ)), sparse_random 0.997 (LSTD);
  - accuracy: umbrella-aliased 0.149 (RBIS), key_door-aliased 0.073 (LSTD), sparse_random-aliased
    0.765 (tree-backup).
- The retrace verifier fixture gained an experiment script and a linked figure, as the new
  completion rule requires. `pytest checks/`: 96 passed, 2 skipped.

### 2026-12-06 — Oddish version 10 submitted

- Submitted oracle and nop under the standing overnight instruction, on the bundle from `54ffc46f`
  (digest in `experiment/oddish/bundle-manifest-v10.sha256`). This created task version 10:
  oracle 65, nop 66, and Oddish's QA trials 64 and 67. The first preflight failed: it flagged
  the `make_learner` test floor as a brittle anti-cheat regex. That scan is a published
  requirement, not a defense, so it is annotated `anti-cheat-ok` with that reason. Preflight
  then passed.
- The version 10 model trials (`scripts/oddish/agents-v10.yaml`: GPT-6.2 Sol at maximum effort,
  Claude Opus 5) go in once the oracle passes on this version.
- Results so far: nop 66 scored 0 (not passed; `experiment_code_present` and
  `linked_figure_present` are 0 as expected). Oracle 65 failed in the image build, not in
  grading: `lake update` could not resolve github.com while fetching aesop. That was a transient
  network fault on the build host. Appended a fresh oracle trial, 69, to the same version
  (`oddish run --task … -a oracle`).
- Submitted the version 10 model trials at the same time instead of waiting for the oracle. The
  oracle's learner is unchanged since version 9, and so are the contract cases. Trials: GPT-6.2 Sol
  70 (codex, maximum effort) and Claude Opus 5 71 (claude-code), one attempt each, Q1 experiment
  only.

### 2026-12-07 — version 10 oracle result: a fresh counterexample miss

- Oracle 69 scored **0.615** and passed. Stability 15/16, tabular 0.2, accuracy 0, control 1.0,
  theory 0.92 (both independent assessments agreed), report 0.875. Recorded as
  `gpt-6.2-sol-v10`.
- The miss: fresh counterexample `adversarial-02` (instance seed 918590736, γ = 0.95). Over the
  last five checkpoints, OMR's excess error was 0.29 to 0.40; the allowance, twice the live
  LSTD(λ) reference plus 0.001, was 0.18 to 0.26. One miss gates accuracy and the tabular
  improvement half to 0, so the same learner scored 0.866 on version 9 and 0.615 here. The fresh
  draws differ between runs.
- Diagnosis, run locally on that instance:
  - The target puts 0.975 on actions that behavior takes with probability 0.002 (state 1) and
    0.001 (state 4). OMR estimates those rows from very few samples, or from the donor row before
    the first sample arrives.
  - At 240,000 steps OMR's error falls to 0.003 to 0.10 on three seeds, so it is slow, not
    unstable.
  - LSTD(0.5) does better at 60,000 steps but worse with more data (0.16 to 0.50 at 240,000).
    LSTD(0.9) blows up (errors 2 to 42).
  - Turning off OMR's reward thresholding changed nothing: this instance's rewards are
    deterministic.
  - The criterion is working as written: it measures finite-sample error at 60,000 steps. This
    is a real weakness of the current best solution, and a target for the next one.
- Consequence for promotion: Oddish rewards of one solution can differ by about 0.25 between runs,
  because the fresh cases change. The local validation uses a fixed salt but quick mode, which
  draws no fresh cases. A promotion decision must therefore look at the components (stability
  misses especially), not the reward alone.
- Local preview of the oracle on the six version 10 cases (both seeds):
  - control: 1.0 on all three;
  - accuracy: umbrella-aliased 0.01, key_door-aliased 0, sparse_random-aliased 0.76.
  With stability passing, its accuracy would fall from 0.689 to about 0.635.

### 2026-12-07 — version 10 QA triage and version 11 changes

Version 10 QA raised 14 findings. Eleven are fixed, and three are kept with reasons.

| # | Finding | Decision |
| --- | --- | --- |
| 1 | Control misses tile umbrella and discount-chain, and large sparse-random | Two control cases added (below). Umbrella control stays one-hot: its tile features are about 40,000-dimensional, too slow to calibrate the grid on. The instruction now states that exclusion. |
| 2 | The pass verdict does not require written proofs or reproducibility | Kept. Proof quality is graded by the theory review and partial credit is intended. The pass already needs code, a paper, an experiment script, and a linked figure. |
| 3 | The reference progress log carries review and packaging history | `PROGRESS.md` rewritten as hypothesis, result, decision. The paper now embeds its figures. |
| 4 | Control repeatability compares runs on different inputs | Fixed. The first contract run records every `update` argument (batch, behavior and target packets), and the repeat replays them. A near-tie in the greedy policy can no longer change the second run's inputs. The instruction says how this is tested. |
| 5 | The judge backend revision is not always traceable | Kept. Each call records the model id the provider returns. There is no further immutable revision to record. |
| 6 | Lean claim extraction has an unpublished deadline | Fixed. `formal/README.md` publishes the 10-minute, 12 GiB limit and a local `Check.lean` recipe with the same extraction. |
| 7 | The unit-test gate trusts JUnit counts written by the tests | Kept as a floor. JUnit is the published mechanism. The new probe plugin (#13) adds execution evidence. |
| 8 | Linearity queries got four times the per-call limit | Fixed. Each query gets the published scaled limit. |
| 9 | `solve.sh` names an internal ledger | Fixed. The header lists only what it installs. |
| 10 | The figure check accepts plain links and misses image markup | Fixed. Only Markdown inline and reference images and HTML `img` tags count, with the regular-file, relative and in-tree checks kept. |
| 11 | The tabular theorem is unidentifiable under truncation | Fixed. The instruction and the theory prompt accept a proof under a precisely stated truncation coverage condition. |
| 12 | Unlisted script and config formats are replaced by a filename | Fixed. Shell, config and Makefile formats are read as text whatever the README says, and the instruction lists the rule. |
| 13 | The test gate scans filenames and text for `make_learner` | Fixed. A verifier pytest plugin, copied to scratch and loaded with `pytest.main(..., plugins=[...])`, wraps the factory, counts calls per test, and records the passing tests that called it. At least one is required. The instruction says "a passing test must call `make_learner`". |
| 14 | The memory check sums peaks that need not coexist | Kept, and disclosed: the instruction states that helper processes count as the sum of each live process's own peak. |

New control cases, drawn after every earlier case from their own generator, so no earlier case
changed. The ladder now has 51 cases, 9 of them control.

| Case | Setting | Best tuned reference | Oracle (local, both seeds) |
| --- | --- | --- | --- |
| control-07-discount_chain | tile, 6 chains, longest delay 200, γ = 0.995, ε = 0.3 | 1.0 (tree-backup) | 1.0 |
| control-08-sparse_random | one-hot, 4,000 states, 4 actions, γ = 0.99, horizon 500 | 0.48 (truncated IS) | 0.78, credit 0.79 |

Calibration reused the same grid and selection rule; `reference_results.json` now has 46 scored
cases (backup kept outside the repository). The case-selection rule in `calibrate_references.py`
also skips settings whose selection run diverged.

Checks: `pytest checks/` gives 96 passed and 2 skipped, including the reference fixture contract
with the replayed repeat. The hardening test for the old text scan is replaced by one that runs
pytest with the probe plugin. In that test, only the passing test that calls the factory is
recorded; a test that only mentions it and a failing test that calls it are not.

### 2026-12-07 — oracle experiment on the counterexample miss; trial 71

- Diagnosis of `adversarial-02` continued. Packets identify all 12 state-action pairs (dense
  features, d = 5, 6 states), so OMR's model is exactly Markov here. At 60,000 steps the two rows
  that carry 0.975 target mass have 6 and 18 samples, so their transition estimates are coarse.
  Because the target follows those rows, the error enters every state's value. LSTD(0.5) pools
  through the 5 features and is less exposed at this budget.
- Hypothesis: shrinking a sparse row's label toward the current linear readout, with weight
  n/(n + c), would reduce that variance. Result (excess error over the last five checkpoints,
  seeds 562892351, 11, 22):

  | Variant | Seed 562892351 | Seed 11 | Seed 22 |
  | --- | --- | --- | --- |
  | OMR (oracle) | 0.29–0.40 | 0.55–0.57 | 0.56–0.60 |
  | shrink, c = 5 | 1.33–1.49 | 0.09–0.27 | 0.02–0.08 |
  | shrink, c = 20 | 1.62–1.85 | 0.80–1.26 | 0.98–1.39 |
  | LSTD(0.5) | 0.09–0.13 | 0.06–0.12 | 0.17–0.35 |

  Decision: rejected. Feeding the readout back into the targets brings back the projection
  feedback that makes off-policy TD unstable, and it is worse on two of three seeds. The oracle is
  unchanged. A better solution here likely needs a hybrid that chooses between the model and a
  pooled linear estimate per row, with a stability argument. That is left as the next target.
- Trial 71 (Claude Opus 5 on version 10) is an infrastructure failure. The agent stopped after
  about 13 minutes when an API response timed out (waited 3 minutes, then 10 on the retry), having
  written nothing, so it scored 0. It does not count as a model result; Claude Opus 5 will be rerun
  on version 11.

### 2026-12-07 — Oddish version 11 submitted

- `package.py --verify` no longer fits in 30 minutes, because the fixture now runs the
  4,000-state control case, and the first attempt was killed at that limit. Rerun detached with
  a 2-hour limit (`experiment/package_verify_v11.log`), it took about 45 minutes. The retrace
  fixture graded from the bundle scored 0.083 and passed. The contract passed, including the
  replayed repeat and the probe plugin. That low reward is expected for that fixture.
- Preflight passed. Bundle digest in `experiment/oddish/bundle-manifest-v11.sha256`. That digest is
  the SHA-256 of the sorted per-file `sha256sum` list, so it cannot be compared with earlier
  versions' digests.
- Submitted oracle and nop with `scripts/oddish/baseline.yaml` under the standing overnight
  instruction, on the bundle from `5fd5e37f`. This created task version 11: oracle 78, nop 79,
  and Oddish's QA trials 77 and 80.
- Model trials on version 11 started together with the baselines, as on version 10: the learner and
  contract cases did not change. GPT-6.2 Sol is 81 (codex, maximum effort) and Claude Opus 5 is
  82 (claude-code), one attempt each, in the Q1 experiment only. Tracker artifact republished
  (version `1796608139-3b53`).

### 2026-12-07 — version 11 oracle failed the contract: probe plugin unreadable

- Oracle 78 scored 0. The contract failed in the unit tests with `PermissionError` on
  `scratch/probe/learner_probe.py`. Nop 79 scored 0, as expected. Model trials 81 and 82 were
  skipped by Oddish because the oracle did not pass, so they cost nothing.
- Cause: my version 11 change copied the plugin with `shutil.copy2`, which keeps the source mode.
  In the image the source lives in root-only `/tests`, so the copy was unreadable to `tdsand0`.
  Locally everything ran as root with no sandbox user, so neither `pytest checks/` nor the bundle
  check could see it. That is a gap in local testing, not only a bug.
- Fix: copy without metadata, then set the plugin to 0644 and its directory to 0755, both still
  owned by root, so the tests can read the plugin but not change it.
- New safeguards:
  - `checks/test_hardening.py` gains a check that runs the unit-test gate as `tdsand0` from a
    root-only copy of `tests`, when the checks run as root. It fails on the version 11 code with the
    same `PermissionError` and passes with the fix.
  - `scripts/package.py --verify --sandbox` grades from the bundle the way the image does:
    `tdsand0`–`tdsand3` users, root-only tests, a separate readable library copy, and a 0711 scratch
    root. Submissions from now on run this on the oracle first.
- `pytest checks/`: 97 passed, 2 skipped.

### 2026-12-07 — version 10 GPT-6.2 Sol trial: a promotion candidate

- Trial 70 (codex, GPT-6.2 Sol at maximum effort) finished on version 10 with reward **0.824**.
  The oracle scored 0.615 on the same version. Components: stability 16/16, tabular 0.581,
  accuracy 0.662 (better than the best reference in 22 of 24 cases), control 0.714, formal 3/3,
  theory 0.90, report 1.0. Cost $3.02.
- It is a separate implementation of the same idea as the oracle: plan on an episode model, then
  fit a linear readout. It is not a copy.
- It is stronger than the oracle on the fresh counterexamples, where the oracle missed one, and
  weaker in control (0.714 against 1.0). The fresh cases differ between runs, so the rewards are
  not a like-for-like comparison.
- Recorded as `gpt-6.2-sol-v10-t70` and archived under `best/`. Next: `validate` on the current
  51-case ladder. Promotion needs it to pass and beat the oracle by 0.05 there.
- Note for pulling older trials: `oddish pull <trial> --type trial` is needed once a newer task
  version exists; without `--type`, the ID was read as an experiment. `best_solution.py record`
  takes the pull's top directory, not the trial subdirectory.

### 2026-12-07 — the oracle's sandboxed stability miss was not numerical

- The sandboxed bundle check graded the oracle at stability 7/8 on the fixed counterexamples. All
  other local runs had 8/8. Rerun as root with the same salt, stability passed 8/8. Every case
  stayed far inside its allowance: the closest, a two-state case, reached 24% of it, and the
  rest under 4%.
- So the miss was a run that failed outright, not one whose error went over the allowance. The
  likely cause is a learner call over its time limit: I had run the 6-minute `pytest checks/`
  suite on the same 4 cores at the same time. The details were in a temporary directory and were
  lost, so this is not confirmed.
- Decision: validate trial 70 first, choose the version 12 oracle, then grade it with
  `package.py --verify --sandbox` with nothing else running. That run checks the chosen oracle
  under image conditions and settles whether the miss repeats.

### 2026-12-07 — trial 70 not promoted; version 12 keeps the OMR oracle

- I regraded trial 70 locally in quick mode with salt 20261206 on the current 51 cases. Its
  reward came out at 0.503, against the oracle's 0.536 on the same cases. It misses the 0.05
  promotion margin, and is in fact below the oracle.

  | Component | Oracle (`gpt-6.2-sol-v10`) | Trial 70 |
  | --- | --- | --- |
  | Stability | 1.00 | 1.00 |
  | Tabular | 0.579 | 0.581 |
  | Accuracy | 0.689 | 0.662 |
  | Control | 1.00 | 0.754 |

- The 0.824 Oddish reward for trial 70 came from a favorable draw of fresh counterexamples. On
  a fixed set it loses ground in control, where the OMR learner reaches every target.
- Decision: the version 12 oracle stays `gpt-6.2-sol-v10`. The ledger records trial 70's local
  numbers and why it failed validation. The sandboxed bundle check of the oracle is running
  alone.

### 2026-12-07 — Oddish version 12 submitted

- The sandboxed bundle check of the oracle ran with nothing else on the machine
  (`experiment/oddish/package_verify_v12_oracle.log`). All checks passed: the contract
  (including the probe plugin under `tdsand0`), and stability 8/8. Tabular converged on 2/5
  with credit 0.579; accuracy credit 0.635, beating the best reference on 21/24; control 0.977.
  Local reward 0.517, without the judges and Lean. The earlier 7/8 did not repeat, which fits CPU
  contention as the cause.
- Preflight on the staged bundle reported no findings. Bundle digest in
  `experiment/oddish/bundle-manifest-v12.sha256`, built from `ee8b1ce3`.
- Submitted oracle and nop with `scripts/oddish/baseline.yaml`, creating task version 12:
  oracle 88, nop 89, and Oddish's QA trial 87. GPT-6.2 Sol (codex, maximum effort) is trial 90.
  The Claude Opus 5 (claude-code) submission returned success, but no trial for it was listed
  a minute later; I am checking on it.

### 2026-12-07 — version 12 results

| Trial | Run | Reward |
| --- | --- | --- |
| 88 | oracle | 0.861: stability 16/16, tabular 0.579, accuracy 0.635 (21/24 cases), control 0.977, theory 1.0, report 0.938, formal 3/3 |
| 89 | nop | 0 |
| 87, 90 | Oddish QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | 1.0 means the report is complete, not a solve |
| 91, 92 | DeepSeek v4.1 Flash difficulty probes | running at the time of writing |

- I first read trial 90's 1.0 as a GPT-6.2 Sol solve. Its pull shows the QA audit steps
  (`pod_spec`, `pod_sec_pkg`, `pod_ref_setup`, `recheck`) and a `report_complete` reward key, so
  it is Oddish's own QA run on that model.
- None of the model trials I appended to version 12 were created: GPT-6.2 Sol twice and Claude
  Opus 5 once. Each `oddish run --task … -a … -m …` call returned success and `trials_count: 1`,
  but version 12 still lists only trials 87–92. On version 11 the same command created trials 81
  and 82. Decision: stop resubmitting, and put the model agents in the version 13 run's config,
  the way version 10 created trial 70.

### 2026-12-07 — version 12 QA triage

Oddish's QA report (trial 90) has 17 findings, F1–F18 with no F7.

| # | Finding | Decision |
| --- | --- | --- |
| F1 | UTF-16 experiment text is dropped from the report evidence | Disclosed: text files are read as UTF-8 with undecodable bytes replaced; a NUL byte in the first 8 KiB lists the file by name and size only |
| F2 | The probe misses a factory bound by a conftest at import time | Fixed: the plugin wraps `make_learner` when it is imported, before pytest loads any conftest; regression test added |
| F3 | Report credit without the required Python script | Fixed: report credit is 0 without a non-empty Python script under `/app/experiments` |
| F4 | Replay never compares values before the first update | Fixed: the contract repeat also compares the initial values |
| F5 | No accuracy case near 30,000 one-hot pairs | Fixed: new case `accuracy-t3-a3-sparse_random-one_hot`, 5,000 states × 6 actions, 400,000 steps, appended from its own generator so earlier cases are unchanged |
| F6 | Seed-dependent settings keep empirical credit | Kept. `EnvSpec.seed` is the run seed and names no instance, and the graded seeds are unknown, so tuning on it cannot target a case. A different-seed rerun cannot detect it either, because a fixed configuration with seeded initialization also changes with the seed. The theory judge still rates it |
| F8 | The 60 s pickling limit also counts hashing and the reply | Fixed: the worker times only `pickle.dumps`; the reply has its own watchdog of twice the limit plus 30 s |
| F9 | The oracle misses the 1% tabular tail on two instances | Kept: the oracle's paper reports both misses, and tabular credit is partial by design |
| F10 | `/tmp` is not writable for unit tests | Disclosed: `/tmp` is not writable; `TMPDIR` names a private directory, which `tempfile` and `tmp_path` use by default |
| F11 | Staging strips execute bits from learner helpers | Fixed: files that were executable stay 0755; others 0644 |
| F12 | A commented-out or empty figure passes the figure check | Fixed: HTML comments, fenced code and code spans are removed before matching, and the image must be non-empty; regression test added |
| F13 | README names with `./` or `/app/experiments/` are not matched | Fixed: those prefixes and `experiments/` are accepted; regression test added |
| F14 | `passed` can be true when the theory assessment failed | Fixed: `passed` also needs a theory check that did not fail |
| F15 | The probe's report is written under the learner's identity | Kept. The tests' own code runs in the same process as any in-process probe, so no probe there is tamper-proof. A forged report is deliberate and visible in the source the judges read, and the numerical contract checks the learner directly |
| F16 | The formal README explains an internal grading step | Fixed: rewritten as a plain requirement (a file importing `Claims` and printing each claim's axioms must elaborate within 10 minutes and 12 GiB), with the local check kept |
| F17 | The oracle's `PROGRESS.md` includes its repair history | Fixed: rewritten as hypotheses, results and decisions, with no debugging chronology |
| F18 | Snapshots force pickle protocol 5; the default is 4 | Fixed: the default protocol, and the instruction says so; regression test added |

### 2026-12-07 — independent review before version 13

At the user's suggestion I ran an independent reviewer (a separate Fable agent, read-only, given the
task and the version 12 triage but not my conclusions) alongside Oddish's QA. It reported 11
findings, R1–R11. I checked each against the code before acting.

| # | Finding | Decision |
| --- | --- | --- |
| R1 | The probe misses `make_learner` imported from the submodule that defines it, so the contract fails | Fixed: after wrapping, the probe rebinds every module-level reference to the original factory, and again after collection; regression test with `from td_learner.learner import make_learner` |
| R2 | The learner shares a process with the worker and could read the batch's true state ids and the full policy tables | Fixed: batches now reach the worker as observation packets (feature rows, behavior row, target row), numbered by first appearance in the batch, so the learner's process holds exactly what the episodes show. The worker never receives state ids. Regression test: episodes are identical and aliased states share packets. In-process tampering (frames, patching the snapshot) is now a stated rule in the instruction, and the source audit lists those patterns first |
| R3 | A constant action-0 policy is optimal on 5 of 9 control cases (`key_door`, `discount_chain`): about 0.56 control credit with no learning | Fixed: control cases relabel their actions with one permutation per instance that never fixes action 0, with features still indexed by label. The action-0 policy's normalized return falls from 1.0 to between −0.31 and 0.22 on those cases. Disclosed in the instruction; control references recalibrated |
| R4 | A fresh random counterexample miss zeroes accuracy, so one submission's reward swings by about 0.25 between evaluations | Fixed: the salt is stored with the private cases (20261206, the salt the oracle was validated on), so fresh cases are fixed for a task version and a reward is reproducible |
| R5 | No total time budget; tiny-batch instances make about 37,000 `update` calls | Disclosed: the instruction says runs can make thousands of 16-transition calls, and to keep a call's fixed cost well below a second |
| R6 | CPU and memory are summed by process group, which a helper can leave | Fixed: also summed over every process of the run's sandbox user; each run holds its user exclusively |
| R7 | The Lean scan only matched commands at line start (`open X in notation …` passed) | Fixed: keywords match anywhere in code as whole tokens; six bypass fixtures added, and the oracle's Claims still pass |
| R8 | Two seeds of one instance run concurrently and could pool data over IPC | Fixed: seed-major order with a lock per case, so runs of one instance never overlap. System V IPC objects of a sandbox user are removed between runs, and `/dev/mqueue` and the lock directories are closed |
| R9 | Judged cheats keep numeric credit; the 200-line audit cap can hide them | Partly fixed: audit hits are sorted with learner code before tests and risky patterns first. Gating empirical credit on a judge rating is kept out, as for F6 |
| R10 | Reward noise on `discount_chain` and `sparse_random` was not in the instruction | Fixed: both rows now give σ 0–1 |
| R11 | The new 30,000-pair case was not yet in `tests/private/` | Pending: merged once its calibration finishes |

### 2026-12-07 — version 12 difficulty probes and a second independent review

The two DeepSeek v4.1 Flash runs on version 12 scored 0.30 (trial 91: stability 14/16, so accuracy
and tabular improvement did not count; control 0.62, theory 0.05, report 0.44) and 0.29 (trial 92:
stability 16/16, accuracy 0.10, tabular 0, control 0, report 0.56). The oracle scored 0.86 on the
same version, so the gap holds.

Before submitting version 13 I ran a second independent reviewer (a fresh Fable agent, read-only).
It reported 14 findings, S1–S14. I checked each against the code.

| # | Finding | Decision |
| --- | --- | --- |
| S1 | `tests/private/` still held the version 12 cases: no salt, no relabel, no new case | Expected: the merge waits on calibration. Packaging now refuses a ladder without a salt, a control case without `relabel_seed`, or a control reference whose stored case digest does not match its case |
| S2 | The Lean scan missed `#eval!`, `run_tac`, `by_elab` and meta API such as `Lean.addDecl` | Fixed: `#eval` matches with any suffix; `eval%`, `#exit`, `run_tac`, `by_elab`, `declare_…` syntax commands, `register_option`, and `addDecl`/`addAndCompile`/`evalExpr`/`evalConst`/`evalDecl`/`compileDecl` (qualified or not) are banned. The list in `/app/formal/README.md` matches. The oracle's Claims still pass |
| S3 | A learner could recognize `key_door` or `umbrella` from the first batch and rebuild the exact instance from `credit_lab`'s builders | Rule and audit: the instruction now forbids recognizing a family or rebuilding an instance from the builders, and the audit lists builder names and `credit_lab.envs`/`credit_lab.exact` imports for the theory judge. Randomizing the builders' constants would not help: key cost, target spread and distractor bias are all visible in the first batch's rewards and probabilities |
| S4 | After the relabel, one constant label was still optimal on 5 of 9 control cases | Fixed where it matters: with one-hot features each state now draws its own permutation. On one-hot `key_door` the best constant label falls to −0.22 normalized. On `discount_chain` and `umbrella` only the start state's choice matters, so some label is always optimal there; finding it is the credit-assignment problem itself. Tile cases keep one permutation per instance, because their features generalize across neighboring states. The instruction now says the builders' numbering says nothing about which label is good, and that one-hot instances can differ by state. Control references recalibrated again |
| S5 | The five-second CPU limit was enforced only on the benchmark's first three calls | Fixed: every `update` of every run is held to the same rate, five seconds for up to 16,000 steps and proportionally more for longer batches, summed over the learner's processes, in whole ticks. Disclosed in the instruction |
| S6 | CPU and memory of orphaned helpers that exit before the reading are lost | Deferred: needs per-run cgroups, which the image does not provide |
| S7 | `kill_user` matched processes by `/proc` entry owner, which a non-dumpable process changes to root | Fixed: processes are matched by the `Uid:` line of their status, retried until none remain |
| S8 | The instruction forbade changing "how the learner is pickled" while asking to keep caches out of the pickle | Fixed: `__getstate__`/`__reduce__` on the learner's classes are allowed if the pickle keeps everything that affects later values; `copyreg` and changes to `pickle` are not. Those names are audited |
| S9 | "behavior packets" in the instruction was internal vocabulary | Fixed: the determinism rule now names identical episode arrays, with `behavior_probs` and `target_probs` |
| S10 | Snapshots held the whole pickle in the learner's memory | Fixed: the pickle is streamed into SHA-256, so the bytes are never held at once; the digest is unchanged |
| S11 | Audit patterns were evadable and the 200-line cap could be flooded | Partly fixed: frame-walking names (`__globals__`, `tb_frame`, `f_back`, `_current_frames`) and `prctl` added, and at most 20 lines per pattern are kept |
| S12 | The calibration cache key ignored case parameters | Fixed: the key includes a digest of the case record, and each reference stores that digest |
| S13 | The generator's ranges were wider than the published ones | Fixed: `make_ladder.py` refuses cases outside the published ranges; the version 13 ladder passes |
| S14 | No overall time budget maps to a scored failure | Kept as R5: disclosed, not enforced |

### 2026-12-07 — control recalibrated; the verifier's own overhead

- The per-state relabel needed new control references. A container restart stopped the
  calibration at 374 of 440 runs; it resumed from the cache. Writing the results then failed with
  "missing held-out runs" for `control-04-umbrella`: several configurations tied on the selection
  run, and planning and summarizing broke the tie in different row orders, so they picked
  different finalists. Ties now break by configuration name and settings. The rerun needed 32
  held-out runs. Best reference normalized returns on the relabeled control cases: 1.0, 0.394,
  1.0, 0.179, −0.5, −0.124, 0.997, −0.594, 0.492 (control-00 to -08).
- `tests/private/` now holds the version 13 ladder (52 cases, salt 20261206, nine relabeled
  control cases, the 30,000-pair accuracy case) and references with case digests; the packaging
  check passes. Full checks: 110 passed, 2 skipped.
- The sandboxed oracle grade then did not finish within two hours; version 12's did. Stack samples
  and a py-spy profile showed the verifier, not the learner, was the bottleneck: about 95% of its
  samples were opening `/proc` files. Since R6, every `update` call scanned every process on the
  machine twice (before and after) to find the sandbox user's processes, and the tiny-batch cases
  make thousands of calls whose own work takes well under a millisecond. Each learner's usage is
  now tracked by a `ProcessUsage` object that rescans all of `/proc` at most every 0.25 seconds
  and otherwise reads only the processes it already knows. A reading fell from about 2.5 ms to
  0.03 ms. A helper that lives past the next rescan is still counted in full, so the R6 guarantee
  holds; one that starts and exits between two rescans was already outside it (S6).

### 2026-12-07 — Oddish version 13 submitted

- The sandboxed oracle grade finished in 12 minutes with nothing else running
  (`experiment/oddish/package_verify_v13_oracle.log`). It passed every check: contract, stability
  8/8, tabular 2/5 converged with credit 0.579, accuracy credit 0.626 (better than the best
  reference on 22/25, the new 30,000-pair case included), and control 0.952 over the nine
  relabeled cases. Local reward 0.512 without the judges and Lean (version 12: 0.517).
- Preflight on the staged bundle: no findings. Bundle manifest digest `f8c1cd9f6b61f70c`
  (`experiment/oddish/bundle-manifest-v13.sha256`), built from `e6e5aee3`.
- Submitted with `scripts/oddish/agents-v13.yaml`, baselines and model trials in one run, which
  created task version 13 in the Q1 experiment: oracle 96, nop 97, GPT-6.2 Sol (codex, maximum
  effort) 98, Claude Opus 5 (claude-code) 99. Trials 95 and 100 are Oddish's own describe and QA
  runs. All four of ours were confirmed created, unlike the appended version 12 model trials.

### 2026-12-07 — version 13 results

| Trial | Run | Reward | Notes |
| --- | --- | --- | --- |
| 96 | oracle | 0.849 | stability 16/16, tabular 0.579, accuracy 0.626 (22/25), control 0.952, theory 1.0, report 0.875, formal 3/3 |
| 97 | nop | 0 | |
| 98 | GPT-6.2 Sol (codex, max) | 0.851 | stability 16/16, tabular 0.598, accuracy 0.668 (23/25), control 0.835, theory 1.0, report 0.875, formal 2/2; 82 steps, about $2.92 |
| 99 | Claude Opus 5 | failed | harness `NetworkConnectionError`: the stream went idle after the first turn (7 steps), an infrastructure failure, not the task |

- Trial 98 is not promoted: 0.851 against the oracle's 0.849 is far below the 0.05 margin. Its
  accuracy and tabular credit are a little higher; its control credit is lower.
- A strong model matching the oracle at about 0.85 says the remaining headroom is in the hard cases
  rather than in the contract. Version 14 adds harder control cases (below).
- Both judges set `instructions_in_submission` on the oracle's documents in all three assessments.
  The flag does not change any score, and the oracle's documents address no evaluator; I found no
  passage that would explain it. Noted, not acted on.

### 2026-12-07 — version 13 QA triage

Oddish's QA report (trial 100) listed 16 findings. I checked each against the code.

| # | Finding | Decision |
| --- | --- | --- |
| F1 | A valid image link with parentheses in its path fails the figure check | Fixed: destinations may hold balanced parentheses and backslash escapes; regression test |
| F2 | Report credit does not require the mandatory written deliverables | Fixed: report credit is 0 unless the paper (with an embedded figure), the experiments README with a Python script, and the progress log are all present |
| F3 | The pass flag counts theory as present from the aggregate score alone | Fixed: `proofs_present` needs every required result to earn credit and the explicit bound to be accepted |
| F4 | Only two non-checkpoint control queries are checked for purity | Improved: up to six more queries per run, drawn from the run's seed, are bracketed by snapshots |
| F5 | Control never reaches the long end of the published horizons | Fixed: three one-hot control cases at key-door length 1,500, umbrella length 900 and chain delay 900, 400,000 steps each (below) |
| F6 | A detected per-seed tuning violation keeps empirical credit | Kept as before (F6 of version 4): gating numbers on a judge verdict would make judge variance decide the empirical score |
| F7 | `passed` can be true while numerical checks fail | Fixed: `passed` now also requires that no check failed; the reward is unchanged |
| F8 | A helper that exits inside a call escapes the memory measure | Disclosed: the instruction says when memory is read and that a helper must not break the limit even if it exits first. Per-run cgroups are not available (S6) |
| F9 | The pickle time includes hashing | Disclosed: the instruction now says the bytes are streamed into SHA-256 as they are written, and roughly what that adds |
| F12 | README text past the read limit can admit files | Fixed: only the README's first 30,000 characters can name files; regression test |
| F13 | A file with a NUL byte counts as a written deliverable | Fixed: documents with a NUL in their first 8 KiB are not read and do not count; regression test |
| F16 | Unit-test evidence is written by the tested process | Kept: the plugin must run inside pytest; the numeric runs exercise the learner independently |
| F17 | Purity metadata is computed in the learner's process | Kept: same reason as R2; tampering with the host process is a stated rule, audited, and replay catches state that changes values |
| F18 | The instruction described the whole evaluation's workload | Fixed: the clause is removed; the short-batch advice stays |
| F19 | The reference progress log reads as authoring history | Fixed: the two cited entries are rewritten as hypothesis, test, result and decision without the before-and-after chronology |
| F20 | `make_learner` must be called in the pytest process, which was not stated | Disclosed in the instruction |

### 2026-12-07 — version 14: long-horizon control

- `make_ladder.py` adds `version14_cases` after every earlier draw, so the 52 earlier cases are
  unchanged: `control-09-key_door-long` (length 1,500, 3,002 states), `control-10-umbrella-long`
  (length 900) and `control-11-discount_chain-long` (5 chains, delay 900), all one-hot,
  relabeled per state, γ = 0.999, 400,000 steps.
- Building them exposed a `credit_lab` bug: `exact.q_star` starts policy iteration from action 0
  everywhere. After the per-state relabel that is a random action, often a wait, and an
  improvement then travels back one corridor state per iteration, so 1,500 states needed more
  than the 200-iteration cap. The cap is now 20,000; the long key-door solves in 0.6 seconds.
- The oracle, one seed each: umbrella and chain reach normalized 1.0. Key-door ends at −0.985:
  the greedy policy takes the key and then waits. With γ = 0.999 a small positive noise estimate
  on the wait self-loop is multiplied about a thousandfold, and with episodes up to the
  6,050-step horizon the budget allows only a handful of 16-episode batches. I tried no fix
  in the oracle: optimism for untried actions works poorly with batched policies. The case stays as
  a stretch case; a learner earns its credit only by beating the uniform policy.

### 2026-12-07 — version 14 control cases revised

- Key-door at length 1,500 stayed out of reach. Neither the oracle nor any reference reached
  the door, with or without noise, so the case measured nothing. It is now length 1,000
  without noise.
- The long discount chain was dropped. With five chains and γ = 0.999 the one-step chain is
  already optimal, so a myopic learner gets full credit and the case tests no long-horizon
  credit assignment.
- Umbrella stays at length 900, with its noise lowered from 1.0 to 0.3.
- Both cases keep the per-state relabel, γ = 0.999, and 400,000 steps.
- The oracle reaches normalized 1.0 on both scored seeds of each case. Key-door gets there only
  at the last checkpoints.
- The ladder now has 54 cases. The 52 earlier cases and their references are unchanged.
- The two new cases are calibrating against the reference learners on held-out seeds.

### 2026-12-07 — independent review before version 14

A reviewer agent read the verifier and the instruction cold. It confirmed the version 13 fixes
and raised eleven findings (T1–T11). T1 and T3 were the relabel and `q_star` issues fixed above.

- **T2, CPU check under load.** The every-batch CPU check had no slack. Four runs in parallel
  share the machine, and contention inflates CPU time a little. The run check now allows 1.5×
  the benchmark rate. The benchmark itself is unchanged.
- **T4, `q_values` outside the rate.** Only `update` was held to the rate, so a learner could
  move its work into the `q_values` call that follows. A batch is now `update` plus that
  `q_values` call, with one overhead tick per call. The instruction says so.
- **T5, process accounting.** CPU ticks were the sum over the processes alive at each reading.
  A helper that exited without being waited for took its ticks with it, which could make a
  reading drop. The count is now cumulative per process. A process reaped by a counted parent
  hands its count back, because its time reappears in the parent's `cutime`. A test checks
  that a waited child's 0.6 seconds are counted once. The memory reading at the start of a
  call now counts toward the peak, as the instruction already said.
- **T6, the formal check blocked a pass.** A failed optional formal check failed the whole
  pass rule. It no longer does. Its credit is unchanged.
- **T7, image markup.** Brackets in alt text and escaped quotes in titles defeated the strict
  image pattern, and a stray backtick could hide an image several paragraphs later. A looser
  pattern now runs alongside the strict one, and code spans stop at a blank line.
- **T8, test probe timing.** The probe only counts `make_learner` calls made while tests run.
  The instruction now says to call it inside a test function or fixture.
- **T9, unbounded reads.** `read_document` read whole files before truncating them. It now
  reads at most four bytes per character of its cap and hashes the rest in chunks. The
  experiments README goes through the same reader, so a binary README names no files.
- **T10, docstring ranges.** The `credit_lab` builder docstrings gave wider ranges than the
  instruction's table. They now match it. `make_ladder.py` still draws distractors from 1–6
  so the existing cases stay reproducible, and `outside_published` refuses any draw outside
  the published ranges.
- **T11, recorded and kept.** The reviewer suggested a forced `/proc` scan at every call. That
  is what made version 13's verification take more than two hours. The 0.25-second rescan
  stays. A helper started inside a shorter call is picked up by the next scan.

### 2026-12-07 — second review of the version 14 fixes

A second reviewer agent read commit `c3bc3fea` cold and measured its edge cases.

- **The looser image pattern could hang the verifier.** On an adversarial paper it backtracked
  quadratically: 20 seconds at 60,000 characters, and hours for crafted mixes of `![` and `](`.
  Timing the older strict patterns showed the same problem there, since their alt text and
  destinations were unbounded. All three now bound every repeated part. Alt text and the
  destination must stay on one line, and the closing parenthesis must be on the same line.
  The worst input tried at the 150,000-character cap now takes 4.5 seconds.
- **The looser pattern accepted text that is not an image.** `Great![1] see [the plot](x.svg)`
  counted as an embedded figure. The bounded pattern rejects it, and it rejects a link with
  no closing parenthesis.
- **Orphaned helpers escaped CPU accounting.** Version 13 had the same gap. A double-forked
  helper that finished inside one call was reaped by init and never charged. The reviewer
  reproduced 0.8 seconds charged as zero. The worker now makes itself a child subreaper
  before it imports the learner, so orphans reparent to it. It never waits for them, so they
  stay readable zombies with their CPU time until the run's processes are killed. A test
  double-forks a 0.6-second helper and checks that it is charged.
- **The per-process refund from the first fix had races.** With the subreaper in place, every
  helper's time is in a live process, a zombie, or a counted parent's `cutime`. So the plain
  sum over the processes is consistent again, and it replaces the refund logic and its races.
  Processes are read in ascending pid order, parents usually first. A child reaped during a
  reading is at worst missed until the next reading, and never counted twice. The
  reaped-child test still passes.
- **Kept.** Work in the `episodes` and `snapshot` requests, and between calls, is not charged
  to a batch. Charging snapshots would bill a learner for the verifier's own pickling. The
  formal-pass test only checks the constant. Each of these is small and bounded.

### 2026-12-07 — coding agent runtime

Agent and verifier times for every coding-agent trial so far, from the `agent_execution` and
`verifier` timestamps in each trial's `result.json`. "Total" also includes environment setup.
The agent limit is 12 hours (`timeout_sec = 43200`) and the verifier limit is 6 hours.

| Trial | Version | Harness | Model | Agent | Verifier | Total | Reward |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 50 | 8 | mini-swe-agent | DeepSeek v4.1 Flash | 123.4 min | 31.6 min | 158.8 min | 0.273 |
| 51 | 8 | codex (max effort) | GPT-6.2 Sol | 51.3 min | 21.0 min | 76.8 min | 0.741 |
| 70 | 10 | codex (max effort) | GPT-6.2 Sol | 27.2 min | 25.9 min | 57.5 min | 0.824 |
| 71 | 10 | claude-code | Claude Opus 5 | 13.5 min | 3.9 min | 22.3 min | 0 (API error) |
| 91 | 12 | mini-swe-agent | DeepSeek v4.1 Flash (Morph) | 20.2 min | 18.0 min | 46.2 min | 0.303 |
| 92 | 12 | mini-swe-agent | DeepSeek v4.1 Flash (Morph) | 20.5 min | 15.5 min | 43.4 min | 0.285 |
| 98 | 13 | codex (max effort) | GPT-6.2 Sol | 30.0 min | 22.7 min | 57.3 min | 0.851 |
| 99 | 13 | claude-code | Claude Opus 5 | 69.0 min | 3.4 min | 77.9 min | 0 (stream idle timeout) |

- No agent came close to the 12-hour limit. The longest was trial 50 at 2.1 hours, about
  17% of it. The agents stop on their own, so a time limit is not what holds their rewards
  back.
- GPT-6.2 Sol's agent time fell from 51 minutes on version 8 to 27–30 minutes on versions
  10 and 13, while its reward rose. A longer run was not a better one.
- Both Opus 5 runs ended in infrastructure errors. Their verifier times are short only because
  the learner was missing or incomplete. Version 14 raises the harness stream and API timeouts
  to 30 minutes.
- For comparison, the oracle's verifier time on version 13 (trial 96) was 25.5 minutes.
- Every later results entry records the agent, verifier and total time of each trial.

### 2026-12-07 — model trials: GPT and DeepSeek only

- At the user's request, Claude Opus 5 is no longer evaluated. Model trials from version 14 on
  use GPT-6.2 Sol (codex, maximum reasoning effort) and DeepSeek v4.1 Flash (mini-swe-agent,
  its platform default), next to the oracle and nop baselines.
- `scripts/oddish/agents-v14.yaml` now lists only those four agents.

### 2026-12-07 — difficulty goal: where the headroom is

The user set a new goal: make the task substantially harder, so that a strong agent needs most of
a six-hour budget, with the difficulty coming from research rather than from overhead. Agents
finish in 20–50 minutes today, and GPT-6.2 Sol matched the oracle at 0.85.

Per-case accuracy credit on version 13 (oracle trial 96 against GPT-6.2 Sol trial 98):

- **Injective features are solved.** Every tile-coded and random-projection case earns 1.0
  for both. The features identify the state, so a learner can rebuild the tabular model from
  the feature vectors, plan in it, and project the result. Both solutions do this.
- **Aliased features are not solved.** On the nine aliased cases both earn about 0.1, and
  their errors agree to three digits: both converge to the aliased model's fixed point, which
  is worse than LSTD on key-door.
- **The other components show little headroom.** Theory (1.0 for both) and stability (16 of
  16) do not separate a strong agent from a quick one.

Measurements on the aliased cases (scratch experiments, area = mean excess error over the
checkpoints):

| Learner on key-door t1-03 aliased | Area |
| --- | --- |
| best tuned reference (LSTD λ = 0.9) | 0.069 (plateaus at 0.060 with 8× the budget: TD fixed-point bias) |
| version 13 oracle (packet model) | 0.106 |
| off-policy Monte-Carlo regression, unbiased | 1.14 (variance) |
| same with a model control variate | 81 (variance explodes) |
| packet model given the true hidden states | 0.011 (the ceiling for this approach) |
| model over the last 5 distinct packets of history | 0.0018 |

- **History resolves the aliasing.** The last few distinct observations identify the hidden
  state almost exactly, without fragmenting the data. On key-door, 5 distinct runs leave 0.1%
  of visits ambiguous, with 826 contexts for 706 observations. Sparse random needs only 1–2
  runs, and deeper contexts there fragment its data.
- **No fixed memory works everywhere.** At depth 5, sparse random loses all credit; at depth
  3, key-door does.
- **The memory has to be value-relevant.** An adaptive tree that only tests next-observation
  distributions left 0.1% of key-door visits ambiguous, all next to the door. There the
  with-key and without-key states share the next observation (the terminal) but have
  opposite rewards, so the error spreads backward through the Bellman equation. Adding a
  reward test fixed it, with a final excess of 0.001 against 0.074.

This is the research problem to make central: off-policy evaluation from non-Markov
observations. It combines latent-state inference from history, data-efficient adaptive
memory, value-relevant distinctions, and a final linear readout that must approach θ̄.
It is a genuine open problem. It is objectively measured against θ̄, and it is not
computation-heavy.

### 2026-12-07 — version 15: adaptive-memory oracle

The oracle now models aliased observations with memory, following the findings above. Code:
`solution/app/td_learner/memory.py` and `__init__.py`; the paper's step 1b, Corollary 1 and
Proposition 2; `dev/PROGRESS.md`.

- **Method.** Each stored step keeps its run history (the packets of its own run and the seven
  runs before it). A context tree over those histories is regrown whenever the data grows by
  1.25×. A context is extended when its extensions, up to five runs deeper, differ in the law
  of (action, next 1/2/4/6 runs) under a BIC-penalized likelihood ratio, or in some action's
  mean reward under a one-way ANOVA. Extensions with fewer than 10 visits stay pooled. The
  tree's leaves are the model's states; planning and the readout are unchanged.
- **Faults found on Markov data, and a failed extension.** The experiments' random
  counterexample rnd23 (5 states, γ = 0.995, 50-step episodes) grew 415 memory states from 5
  packets. Three faults: the ANOVA divided rounding noise by the zero variance of
  deterministic rewards; the time limit looked like an outcome; and each step of a long run
  recounted the run's shared future. Fixed with deviation-based sums and a relative variance
  floor, a 32-step outcome window with a time-only censoring rule, and one row per run. rnd23
  is back to its version 13 error. Separately, the public aliased key-door stays at 0.12
  excess (true states give 0.0013): its tail positions are all aliased, so no test sees a
  difference until the door. Two remedies that pass splits backward (next memory state as an
  outcome; a variance test on r + γV) fixed it but made the tree cascade on Markov problems,
  so neither shipped. The paper reports it as open.
- **Theory.** The pair (state, run history) is a finite Markov chain with the same Q^π, so
  Theorems 1 and 2 carry over for a fixed tree. The excess error is at most c times the value
  spread within memory states. Proposition 2 states when the grown tree eventually has zero
  spread: memory within 8 runs, and splits visible to one of the two tests.
- **Accuracy credit, all 17 aliased cases of the version 15 ladder.** Mean 0.816, against
  about 0.2 for the version 13 oracle on the nine older ones. Per case: umbrella t1 1.00,
  key-door t1 1.00, sparse random t2 0.62, discount chain t2 1.00, umbrella t3 0.73, key-door
  t3 0.00, umbrella t2 1.00, key-door t2 1.00, sparse random t3 0.74; new cases: key-door
  t2 1.00, key-door t3 0.45, umbrella t2 0.80, umbrella t3 0.57, discount chain t2 1.00 and
  t3 1.00, sparse random t2 0.97 and t3 1.00. The eight new cases' references were
  calibrated on the same grid and merged into `tests/private/`.
- **Non-aliased cases.** Unchanged from version 13 on the cases measured so far, including
  sparse random with tile features (0.68). That case first fell to 0.19: its 3,916 states
  share 244 packets, so it is aliased in effect, and early trees made rare contexts into
  states with extreme values. The 10-visit pooling rule fixed it.
- **The unsolved case.** Aliased key-door t3 has 3,812 states, and the memory states match
  them with no ambiguous visit; the final excess is 0.032. Its area (0.104) still loses to
  the tuned reference's 0.094, because the early checkpoints have too little data for a
  model over thousands of states. This is headroom left for a stronger method.
- **Cost.** Per batch, at most 5.9 CPU seconds for a 32,000-step batch and 4.2 for a
  7,000-step one on the heaviest aliased runs. That is inside the rate (7.5 seconds per
  16,000 steps, at least 7.5 per batch), with a margin of 1.8 at worst; a 400,000-step run
  takes about 20 seconds.
- **Oracle experiments refreshed.** All 40 learner curves were rerun with the final memory
  tests. OMR is now faster than the selected reference on 23 of 24 task-family instances (22
  before), with 12 eightfold-or-exact wins (11 before). Aliased key-door at alias fraction
  0.05 went from losing (0.196 vs 0.191) to 45× faster; aliased umbrella and discount chain
  went from 1.12× and 2.03× to 5.34× and 5.59×. The hidden-mixture counterexample, which the
  paper used to present as a deliberate failure, now passes (final excess 2.7e-5 vs 0.0028),
  since its two modes leave different run histories. The public aliased key-door stays at
  1.13×. The packaged resource benchmark now peaks at 1.09 CPU seconds per update (0.65
  before) and 1,246 MiB RSS, inside the 5-second and 2 GiB limits. The paper's results
  section was rewritten to match.
- **Packaged oracle check (2026-12-08).** `scripts/package.py --verify --sandbox --fixture
  oracle` on the full private case set, with judges and Lean off: reward 0.5627 (0.5120 for
  version 13), passed. Contract benchmark 0.30 s per batch; stability 8/8; tabular 2/5
  converged, credit 0.579; accuracy credit 0.792, better than the best reference on 25 of 27
  cases; control 0.960 over 11 cases. No resource limit was hit; the run took 17 minutes.
- **Thread thrash found in local tooling.** My sweeps and the reference calibration ran
  NumPy and SciPy with a BLAS thread per core on a busy 4-core machine, and the spinning
  threads made some runs about 140 times slower. GQ calibration runs had taken 1.5 to 2 hours
  each. The verifier already pins workers to one thread, so trials were not affected.
  `scripts/calibrate_references.py` now sets one thread per job; after that the remaining
  version 14 calibration finished in minutes.
- **Agent time.** The goal asks for work that fills about six hours. `task.toml` keeps the
  12-hour agent limit the user chose on 2026-12-05; the change is in the difficulty, not the
  limit.

### 2026-12-08 — Oddish version 15 submitted

- The user asked to submit version 15 for GPT and DeepSeek, which lifts the hold of 2026-12-07
  for this run.
- Restaged the bundle with `scripts/package.py` from `9fbfe06b`. It is byte-identical to the
  bundle the packaged oracle check graded at 0.5627. Preflight: no findings. Manifest digest
  `2fc9e18a215d4477` (`experiment/oddish/bundle-manifest-v15.sha256`).
- Submitted with `scripts/oddish/agents-v15.yaml`: oracle, nop, GPT-6.2 Sol (codex, maximum
  effort) and DeepSeek v4.1 Flash (mini-swe-agent), one attempt each, in the Q1 experiment.
  Oddish created task version 14 for it, because our version 14 was never uploaded. Trials:
  oracle 107, nop 108, GPT-6.2 Sol 109, DeepSeek v4.1 Flash 110. Trials 101–106 and 111 on the
  same task version are Oddish's own analysis runs in another experiment (3695c91c), not ours.
- The local proxy-agent measurement of version 15 is still running; its result will be compared
  with the Oddish model trials.
- Status at 06:55 UTC: oracle 107 is in the checking stage. Nop 108 failed before it started:
  the separate checking image could not reach github.com while `lake update` fetched the Lean
  dependencies (`Could not resolve host: github.com`, `experiment/oddish/trial-108/`). That is a
  network failure on the build host; the oracle built the same image. GPT-6.2 Sol 109 and
  DeepSeek 110 are queued. The tracker shows these four runs.

### 2026-12-08 — version 15 oracle result (trial 107) and the theory fix

| Trial | Run | Reward | Agent time | Verifier time | Total | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| 107 | oracle | 0.699, not passed | 0.1 min | 41.7 min | 46.7 min | contract ok; stability 16/16; tabular 0.579; accuracy 0.810 (26/27 better than the best reference); control 0.960; formal 3/3; theory 0.225; report 0.75 |
| 108 | nop | failed | — | — | — | verifier image build: `Could not resolve host: github.com` |
| 109, 110 | GPT-6.2 Sol, DeepSeek v4.1 Flash | skipped | — | — | — | Oddish: "Trial skipped: nop/oracle validation failed" |

- Accuracy rose from 0.626 (version 13) to 0.810 on Oddish, matching the local check. The run
  failed only on theory: both judge samples rated the tabular and linear convergence theorems
  "wrong", where version 13 earned 1.0.
- The judges are right. The outcome test dropped late steps of cut episodes but kept late steps
  of terminated ones, so selection depended on how the episode ended, and a Markov state could
  split. A history reached only at the cap could then fall into a memory state with no data and
  be valued 0. The fixed-level reward test kept making false splits, so nothing proved that the
  tree settles. With a cap below 32 the outcome test compared nothing. Both judges built concrete
  counterexamples; both now reproduce as unit tests that fail on the version 15 learner.
- Fix (`td_learner/memory.py`, `__init__.py`): a step is compared only if its window ends by the
  shortest cut length seen, in every episode; the window shrinks to half that cut when it is
  short; the reward test's level falls like 1/n beyond 100,000 steps; successor-only steps of a
  context with no origins go to a fixed kept extension. The paper gains Proposition 1 (the tree
  settles in evaluation, and settles on no memory for Markov packets, by the law of the iterated
  logarithm) and a restated Proposition 2 (memory sufficiency, now with conditions on the
  tabulated data and target closure over histories). 17 unit tests pass.
- Oddish recreated only the nop run (trial 112) when the same config was resubmitted; the two
  skipped model trials were not requeued. A sandboxed local check of the new learner and an
  independent proof review are running. Version 16 will carry the fix.
- Nop rerun 112 finished with reward 0, as expected. Oddish did not requeue the skipped model
  trials 109 and 110 afterwards, so model runs need a new submission (version 16, pending the
  user's approval).
- Packaged sandboxed check of the fixed learner (before the heir became the smallest-hash
  extension): reward 0.5679 without judges and Lean, passed (version 15: 0.5627). Stability 8/8,
  tabular 0.579, accuracy 0.810 (26/27), control 0.960, benchmark 0.40 s per batch. The rerun
  on the final code (smallest-hash heir) gave the same: reward 0.5679, passed, benchmark 0.39 s
  (`experiment/oddish/package_verify_v16b_oracle.log`).
- Independent proof review of the new propositions: no claim wrong, and a scratch simulation on a
  random 5-state Markov problem with caps 2, 6 and 50 grew no memory at any regrowth. Its gaps
  were wording, all fixed in the paper: the general Markov clause now conditions on the tabulated
  times; Propositions 1 and 2 assume no hash collision in the support (packets never collide,
  since the depth-1 hash is a bijection); condition (b) respects the depth-8 limit and requires
  positive mass for reward comparisons; the variance floor, BIC count and 10-visit rule are
  stated as coded; the reward level's docstring cites the iterated-logarithm argument instead
  of Borel–Cantelli.
- Oracle experiments refreshed with the fixed learner (implementation tag `omr-memory-4`): all
  40 learner curves, the summary and the figures. Accuracy and final errors are unchanged; the
  random counterexamples' peak weight norms moved (rnd7 1.3 → 16.1, rnd23 14.2 → 13.2), since
  the window on their 50-step episodes is now 25 steps. The population and control audits and
  the public-defaults smoke run are byte-identical.
- The resource benchmark was rerun but not committed. The proxy agent was using two cores, and
  every timing rose by a similar factor, tree-backup's included (0.33–0.48 s against 0.24–0.28 s);
  OMR's worst update was 1.53 s, about the same ratio to tree-backup as before, and peak RSS
  1,245 MiB. A rerun on the idle machine is committed: worst update 1.35 CPU s against
  tree-backup's 0.31–0.37 s (0.24–0.28 s when version 15 was measured, so this machine is
  slower today), largest pickle 303 MiB in 0.50 s, peak RSS 1,243 MiB. The paper and progress
  log quote these numbers.

### 2026-12-08 — difficulty measured: a local agent spent seven hours on version 15

To measure difficulty without Oddish, a separate agent (same model family as the author) worked
on version 15 in an isolated workspace holding only what a trial sees: the instruction,
`credit_lab` and the Lean template. It was told not to read the repository. It ran from
02:45:52 to 09:41:50 UTC, **6 h 56 min, 424 tool calls**, with no time pressure beyond the
instruction. Its learner was then graded on the full private case set, quick mode, judges and
Lean off (`--salt 1`), against the oracle on the same check:

| | Proxy agent | v16 oracle |
| --- | --- | --- |
| Reward (no judges) | 0.546, not passed | 0.568, passed |
| Contract | passed, 0.17 s per batch | passed, 0.39 s |
| Stability | 8/8 | 8/8 |
| Tabular credit | 0.587 | 0.579 |
| Accuracy credit | 0.789 (27/27 better than the best reference) | 0.810 (26/27) |
| Control credit | 0.804, failed | 0.960 |

- It independently arrived at the oracle's idea: a certainty-equivalent model over
  observations plus up to 8 earlier distinct observations, history chosen by a G-test and a
  reward ANOVA, an exact sparse solve, and a weighted least-squares readout. Most of its seven
  hours went into tuned reference sweeps, ablations, and fixes found by its own diagnostics
  (pooled reward tests, policy renormalization, pair-only tests in control).
- Control decided the pass: on control-06 (sparse random MDP) its greedy return was 0.20 against
  the reference's 0.997, worth 0; it also lost credit on 03, 05, 07 and 08. It did not attempt the
  Lean claims, and its own break test with a rare exit fails.
- Reading: a strong agent needs the whole budget to come within 0.02 of the oracle without the
  judged parts, and the effort goes into research (identifying memory, reward estimation, control
  under aliasing), not into overhead; its learner's whole-run cost was 19 CPU seconds at most.
  Caveats: one run, an agent from the author's own model family with the same priors, and no
  judge or Lean scores. Oddish trials with GPT-6.2 Sol and DeepSeek are still needed.

### 2026-12-08 — getting the GPT and DeepSeek trials

- Adding the two model trials to the existing version 15 task (`oddish run --task … -a codex …`
  and `-a mini-swe-agent …`, same settings as `agents-v15.yaml`) created no trials: Oddish
  de-duplicates against the skipped trials 109 and 110.
- A new task version is the only route. The version 16 bundle differs from version 15 only
  under `solution/`; the instruction, environment and tests are byte-identical. Preflight: no
  findings; manifest digest `6407250e486b14c5` (`experiment/oddish/bundle-manifest-v16.sha256`).
  `scripts/oddish/agents-v16.yaml` lists the same four agents. It is prepared but not
  submitted, and waits for the user's approval.
- While the version 16 submission waits for approval, a second local measurement started: a
  Fable agent works on the same task (the version 15 and 16 instruction, `credit_lab` and Lean
  template are identical) in a fresh isolated workspace, with the same brief as the first run.

### 2026-12-08 — second local measurement: a Fable agent finished in 2.5 hours

The Fable agent ran from 09:54:56 to 12:28:36 UTC, **2 h 34 min, 131 tool calls**, and stopped
on its own. Its learner was graded the same way as the first run (full private case set, quick
mode, judges and Lean off, `--salt 1`):

| | Fable run | First run (7 h) | v16 oracle |
| --- | --- | --- | --- |
| Reward (no judges) | 0.550, passed | 0.546, not passed | 0.568, passed |
| Contract | passed, 0.35 s per batch, 39 tests | passed, 0.17 s | passed, 0.39 s |
| Stability | 8/8 | 8/8 | 8/8 |
| Tabular credit | 0.699 (3/5 converged) | 0.587 | 0.579 |
| Accuracy credit | 0.730 (27/27 better than the best reference) | 0.789 | 0.810 (26/27) |
| Control credit | 0.961 | 0.804, failed | 0.960 |

- Approach: again a model over observation signatures (feature rows plus policy rows), split by
  history only where a test at p ≤ 1e-6 says the signature does not predict what follows, then an
  exact solve and a weighted least-squares readout. It added two things the oracle lacks: a
  spike-and-slab empirical-Bayes reward estimate (its largest ablation effect) and, in control,
  the posterior-mode reward, which makes null rewards exactly equal.
- Where it falls short: accuracy on aliased umbrella cases (credit 0.11–0.25 on four of them),
  sparse-random tabular (0.025) and control-08 (0.569). Its paper's Theorem 2 claims a projection
  bound with C = 1, which needs checking. Its Lean file has no `sorry` but was never compiled.
- Reading: the automated components do not separate a 2.5-hour run from the oracle. Both local
  runs land 0.02 below it, and each beats it on some component. What remains for the judged parts
  (theory 0.25, report 0.1) and Lean is untested locally. This weakens the case that the task
  needs the full six hours. The two runs spent their time very differently (7 h against 2.5 h)
  and scored about the same, so the extra hours of the first run bought little measured reward.
  Oddish trials with GPT-6.2 Sol and DeepSeek, which include the judges, are still the deciding
  evidence.

### 2026-12-08 — where both local runs and the oracle fall short: memory that cannot be found

To look for a harder target, I ran the v16 oracle, the Fable learner and four references (LSTD with
λ = 0 and 0.9, GQ, tree-backup) on six hard variants from the Fable run's own experiments, at
seed 0 (mean excess error over the run):

| Variant | Oracle | Fable | Best reference |
| --- | --- | --- | --- |
| sparse random, aliased, uniform target | 0.045 | 0.046 | 0.019 (LSTD λ 0.9) |
| Kolter, identical features, 6-step cut | 0.199 | 0.199 | 0.025 (LSTD λ 0.9) |
| sparse random, aliased (70%) | 0.0019 | 0.0016 | 0.005 |
| umbrella, aliased (70%) | 0.030 | 0.026 | 0.199 |
| key-door, aliased (70%) | 0.025 | 0.008 | 0.148 |
| umbrella, aliased (30%) | 0.025 | 0.058 | 0.371 |

- In the first case a uniform target policy removes the policy rows' information about the hidden
  state, and no history test can restore it. Every model learner treats the aliased observation
  as Markov and is biased, and a λ-return reference wins. The second case is bias from
  bootstrapping at the time-limit cut with one shared value, not a memory problem.
- Prototype (scratch only, not in the solution): test each model state's value against its later
  one-step residuals weighted by target/behavior ratios (16 steps ahead, Bonferroni z-test), and
  fit the readout to doubly robust returns that run through the states that fail and bootstrap
  from the model elsewhere. It halves the oracle's error on the first case (0.026), leaves the
  three Markov-after-memory cases unchanged (no state flagged), and improves the Kolter case only
  a little (0.163). Pure λ = 1 targets diverged on the long cases, so the selection is necessary.
- This is a candidate for version 17: cases where memory cannot recover the state would make an
  agent decide, per state, when a model may be trusted, which neither local run attempted. The
  full private case set is being run on the prototype to check for regressions first.

### 2026-12-08 — the validated-bootstrapping prototype: no new difficulty lever

- Fixed: the first full-set run of the prototype went over the 2 GiB memory limit on one accuracy
  case (sparse random, random features), because it built per-step feature arrays. Labels are now
  averaged per (packet, action) before the fit. Targets are fixed doubly robust returns with the
  model's values as control variates, so the fit is plain least squares and cannot diverge.
- With that, the full private set (quick, no judges) gives exactly the v16 oracle's result:
  0.568, tabular 0.579, accuracy 0.810 (26/27), control 0.960. The test flags no model state in
  any private case.
- Uniform-target versions of the aliased key-door, umbrella and discount-chain variants flag
  nothing either: observation history still recovers the state, and v16 and the prototype agree
  and beat the references 5–100×. The only case where memory truly fails (aliased sparse random,
  uniform target) is one where LSTD(λ 0.9) still wins (0.019 against 0.023–0.026 over four
  settings of the trace and the test).
- Decision: not adopted, and no new cases from this direction. It adds code and theory but fixes
  nothing the private set measures, and the case it targets cannot be graded because the oracle
  does not beat the reference there. One useful by-product: the oracle's unit test of a mixed
  observation asserts the aggregated-model value 0.286, while the best μ-weighted fit is the visit
  average of returns, 0.187. That test documents a known limitation, not the best answer.

### 2026-12-08 — harder memory variants do not separate the oracle from the local agents

On the private set the oracle led both local agents mainly on aliased umbrella cases, so I
probed harder long-memory variants (200,000 steps, seed 0, mean excess error):

| Variant | Oracle | Fable | First run | GQ | LSTD λ 0 |
| --- | --- | --- | --- | --- | --- |
| umbrella L600, 80% aliased, noise 1.0 | 0.037 | 0.034 | 0.015 | 0.075 | 0.157 |
| umbrella L1000, 70% aliased, noise 1.5 | 0.133 | 0.138 | 0.116 | 0.174 | memory error |
| umbrella L300, 90% aliased, noise 0.5 | 0.011 | 0.003 | 0.004 | 0.058 | 0.037 |
| key-door L800, 80% aliased, noise 0.8 | 0.053 | 0.066 | 0.041 | 0.123 | memory error |

The oracle's lead on the private umbrella cases does not hold up: on harder variants the two
agents' learners match or beat it, and the first run's learner is best on three of four. More or
harder cases of the current kinds would not reward more effort. Combined with the two local runs
and the validated-bootstrapping probe, the automatic part of the task does not get harder by
re-tuning cases. A real increase would need a new research problem that the known approach (a
history-split empirical model with an exact solve and a least-squares readout) does not solve,
and an oracle that solves it. Whether the judged parts already separate agents can only be seen
in Oddish runs.

### 2026-12-08 — feasibility of a redesign: credit assignment from episode returns only

Candidate research problem for a redesign: the learner sees only each episode's discounted return
(no per-step rewards) and must still estimate Q^π of the original task. Quick probe (one-hot
key-door and umbrella, length 40, 30,000 steps, seed 0, mean excess error; scratch code only):

| Learner | key-door | umbrella |
| --- | --- | --- |
| oracle with per-step rewards | 0.024 | 0.068 |
| oracle fed the return on the last step | 0.193 | 0.372 |
| least-squares return decomposition, then the oracle | 1.53 | 3.20 |
| LSTD(λ 1) on the delayed reward | 5.44 | 10.9 |
| tree-backup(λ 1) on the delayed reward | 0.50 | 0.71 |

- The problem is genuinely hard: plain least-squares decomposition per (observation, action) is
  far worse than doing nothing, because rewards along paths that are always visited together are
  not identified, and the min-norm split puts them in the wrong place. Q^π is only partly
  identified from returns, so an oracle would first have to establish which values are
  identifiable under off-policy data, and that is open-ended research.
- It also breaks the current scoring: the naive oracle already beats the references by 2–3×, so
  credit measured against tuned references would not reward solving it.
- Not pursued without the user's approval: it would need new environment code, a new reference
  set, a new scoring basis and a new oracle, with no assurance that an oracle exists.

### 2026-12-08 — version 16 submitted

The user chose to submit version 16. The staged bundle matched the version 16 manifest byte for
byte (164 files). `oddish run … -c scripts/oddish/agents-v16.yaml --background` at 15:09 UTC
created Oddish task version 15 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 114 | oracle | — |
| 115 | nop | — |
| 116 | codex | GPT-6.2 Sol, reasoning effort max |
| 117 | mini-swe-agent | DeepSeek v4.1 Flash |
| 113, 118 | Oddish's automatic QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | not solves |

Results, with agent, checking and total time, will be added as the trials finish.
- Oracle 114 failed at image build, 3 minutes in, on the build host: `lake update` could not
  resolve github.com while fetching a Lean dependency (`import-graph`). This is the same
  infrastructure fault as nop 108 on version 15, not a task problem. Resubmitting the identical
  bundle and config at 15:16 UTC reused task version 15 and recreated only the oracle, as trial
  119. The model trials 116 and 117 were still queued, not skipped.

### 2026-12-08 — version 16 oracle and nop results

| Trial | Agent | Result | Reward | Agent time | Checking time | Total |
| --- | --- | --- | --- | --- | --- | --- |
| 119 | oracle | passed | 0.899 | 0.2 min | 38.1 min | 42.6 min |
| 115 | nop | passed | 0 | 0 min | 4.8 min | 9.1 min |

- Oracle components: stability 1.0 (16/16 cases, 8 fresh), tabular 0.579, accuracy 0.810 (26/27;
  tiers 1.00 / 0.94 / 0.65), control 0.960, formal 3/3 Lean claims verified, theory 1.0 (both
  judges: all four theorems complete with their Lean lemmas, bound correct, code matches), report
  0.81.
- Against version 15's oracle (107: 0.699, theory 0.225) the only change is theory, which the
  version 16 proof fixes moved from 0.225 to 1.0. The automatic components are unchanged.
- The model trials 116 (GPT-6.2 Sol) and 117 (DeepSeek) were still queued when the oracle passed.

### 2026-12-08 — version 16 GPT-6.2 Sol result: it matches the oracle in under an hour

| Trial | Agent | Result | Reward | Agent time | Checking time | Total |
| --- | --- | --- | --- | --- | --- | --- |
| 116 | codex, GPT-6.2 Sol (max effort) | passed | 0.897 | 49.1 min | 21.3 min | 78.8 min |

The agent time is agent execution only (16:07–16:56 UTC). The total also includes 5.4 minutes
of environment setup, 1.9 minutes of agent setup and Oddish queue time. 140 trajectory steps,
about 20.1 M input tokens (19.4 M cached), 0.16 M output tokens, about $5.10.

| Component | GPT-6.2 Sol 116 | Oracle 119 |
| --- | --- | --- |
| stability | 1.0 (16/16) | 1.0 (16/16) |
| tabular | 0.593 | 0.579 |
| accuracy | 0.736 (26/27; tiers 0.85 / 0.90 / 0.58) | 0.810 (26/27; tiers 1.00 / 0.94 / 0.65) |
| control | 0.961 | 0.960 |
| formal | 3/3 | 3/3 |
| theory | 1.0 (both judges: four theorems complete with Lean lemmas) | 1.0 |
| report | 1.0 (all eight criteria 2/2) | 0.81 |
| reward | **0.897** | **0.899** |

- GPT-6.2 Sol found the same design as the oracle on its own: fit an empirical model, lift
  states by context (elapsed time, observation-change prefix, previous observation) to resolve
  aliasing, solve the lifted model exactly, then fit the linear weights by weighted least squares.
  Its development log names the idea in its first entry.
- It lost 0.07 accuracy to the oracle, mostly on tier 1 and tier 3. It gained it back on the
  report, where both judges gave full marks while the oracle's report scored 0.81.
- Its agent time rose from 27–30 minutes on versions 10–13 to 49 minutes here. That is the
  effect of the partially observed cases that version 15 added, but it is still far from the
  six-hour budget, and the reward matches the oracle.
- So the difficulty goal is not met by version 16. The judged parts (theory, report) give no
  separation, and the automatic parts separate the oracle from GPT-6.2 Sol by 0.07 accuracy only.
- DeepSeek v4.1 Flash (117) is still running.

### 2026-12-08 — the oracle's accuracy lead over GPT-6.2 Sol is two instance-specific glitches

Trial 116's accuracy credit trails the oracle by 0.07. Almost all of that comes from two cases:
umbrella t1-00 (oracle 1.00, GPT 0.40) and sparse-random p7 (oracle 1.00, GPT 0.28). Every other
case is within about 0.2 either way, and GPT is ahead on t3-02 and t3-08. To see whether more
cases like these two would separate the two learners, I ran GPT-6.2 Sol's learner (from the
trial's artifacts) and the oracle locally on variants of both (mean evaluation error over a run;
lower is better):

| Variant (umbrella, aliased, 100k steps) | Oracle | GPT-6.2 Sol |
| --- | --- | --- |
| length 149, 2 distractors, case seed (the graded instance) | 0.011 | 0.103 |
| length 149, 4 distractors | 0.017 | 0.108 |
| length 149, environment seeds 1, 2, 3 | 0.014 | 0.012 |
| lengths 100 / 250 / 400 | 0.008 / 0.016 / 0.036 | 0.009 / 0.018 / 0.028 |
| GPT only, lengths 120–200 except 149 | — | 0.010–0.019 |

| Variant (sparse random, aliased, 400k steps, first case seed) | Oracle | GPT-6.2 Sol |
| --- | --- | --- |
| 2,688 states, alias 0.7, noise 0.585 (the graded instance) | 0.024 | 0.032 |
| 1,000 states | 0.078 | 0.069 |
| alias 0.5 / 0.85 | 0.057 / 0.018 | 0.070 / 0.025 |
| noise 0.1 | 0.017 | 0.013 |

- The umbrella gap exists only for that one instance at exactly length 149. A neighbouring
  length or another environment seed removes it. On Oddish the sparse-random gap (0.212 against
  0.024) came from one of the two case seeds; on the first seed the learners are close.
- Neither gap points to a systematic weakness I could build more cases around. This matches the
  earlier probe of harder memory variants: on this family of environments a strong agent's
  model-based learner and the oracle are interchangeable.
- Conclusion: within the current task design (finite MDPs whose feature rows identify an observed
  state), no lever I have tried separates GPT-6.2 Sol from the oracle. These include harder
  aliasing, longer memory, validated bootstrapping and return-only credit. A further difficulty
  increase needs a design change that removes the empirical-model shortcut. One example is
  observations that never repeat exactly, which would force real function approximation. That is
  a redesign of the environment library, the references and the oracle, so it waits for the
  user's decision.

### 2026-12-08 — version 16 DeepSeek v4.1 Flash result

| Trial | Agent | Result | Reward | Agent time | Checking time | Total |
| --- | --- | --- | --- | --- | --- | --- |
| 117 | mini-swe-agent, DeepSeek v4.1 Flash | not passed | 0.298 | 116.3 min | 41.2 min | 162.6 min |

408 trajectory steps, about 62.8 M input tokens and 0.17 M output tokens.

- Components: stability 0.875 (14/16; two counterexample cases failed), tabular 0.200, accuracy
  0 (raw credit 0.041 with 6/27 improvements, zeroed because stability failed), control 0.569,
  formal 6/6 Lean claims verified, theory 0 (both judges rated all four theorems wrong and the
  bound not acceptable), report 0.56 (claim honesty 0).
- It built a tuned trace-based TD learner, not a model-based one. Its own log reports ties with
  the references on most cases and no case reaching the 8× target.
- This is in line with DeepSeek's earlier results (0.27–0.30 on versions 8 and 12). The task
  separates DeepSeek from the oracle, but not GPT-6.2 Sol (0.897 in 49 minutes).

All four version 16 trials are done: oracle 0.899, nop 0, GPT-6.2 Sol 0.897, DeepSeek 0.298.

### 2026-12-08 — feasibility of a redesign: exogenous distractors in the observations

The goal still stands after version 16, so I tested, in scratch space only, a lever that targets
the shortcut GPT-6.2 Sol and the oracle share. Every feature row identifies an observed state,
so an empirical model over rows is nearly the best possible estimator.

**Construction.** Each instance becomes a product with an independent "exogenous" Markov chain:
E states (32 here), sticky (stays with probability 0.9, else moves to one of 3 others), started
at its stationary distribution. The chain ignores actions and never affects rewards or policies.
Each exogenous state adds m = 2 indices from a pool of 128 to the feature row, and all indices are
shuffled by one random permutation. Q^π depends on the base state only, so the best linear fit
and the excess-error metric are unchanged in meaning. This is the exogenous-noise problem from
current RL research (ExoMDPs): observations carry a process that is predictable but irrelevant.
The construction needs no change to the library's types (`FiniteMDP`, `FeatureMap`, `Instance`).

**Learners compared** (mean excess error over the run, lower is better, one seed each, the
case's own budget):

| Case (with exogenous chain) | Best tuned reference | GPT-6.2 Sol's learner (trial 116) | Oracle | Oracle + learned filter | Oracle + known filter |
| --- | --- | --- | --- | --- | --- |
| key_door aliased t1-03 | 0.079 (LSTD λ 0.9, full grid) | 0.104 | 0.102 | 0.039 | 0.002 |
| umbrella aliased t1-00 | 0.285 (GQ, full grid) | 0.139 | 0.221 | 0.101 | 0.014 |
| discount chain aliased t2-04 | 0.80 (base-tuned rbis) | 0.251 | 0.146 | 0.036 | 0.010 |
| sparse random, dense random features t1-02 | 0.32 (base-tuned) | 0.015 | 0.027 | 0.036 | 0.005 |
| sparse random, tile t2-05 | 0.20 (base-tuned GQ) | 0.060 | 0.050 | 0.036 | 0.016 |
| key_door one-hot, length 954, t3-06 | 0.50 (base-tuned GQ) | 0.580 | 0.295 | 0.127 | 0.127 |
| sparse random aliased p7 | 0.51 (base-tuned LSTD) | 0.361 | 0.224 | 0.054 | 0.022 |

- The "known filter" runs the version 16 oracle on rows with the true exogenous indices removed.
  It recovers the oracle's error without distractors (key_door 0.0022 against 0.0022). So the
  whole model-based advantage is still there, but only for a learner that can find the
  exogenous part.
- The "learned filter" finds that part from data alone: centred cross-moments between an index
  at t and an index at t+1, and between an index and the reward, with variances clustered by
  100-step blocks. Steps within a block are dependent, and both chains are autocorrelated, so
  naive per-step tests produce spurious edges. The connected components of the significant
  graph are then split: drop components unrelated to reward, and keep indices with no edges. At
  100k–200k steps it finds 49 of 51 exogenous indices with no endogenous index dropped. Its
  final error equals the known filter's in all seven cases; its mean is higher because
  identification takes data early in the run.
- Under the current scoring (log improvement over the best reference, full credit at 8×), on the
  two fully tuned cases: GPT-6.2 Sol's learner earns 0 and 0.35, the learned filter 0.34 and
  0.50, and the known filter 1.0 on both. There is a gradient from the shortcut to real
  identification, and headroom above my quick identifier.
- Two design details came out of the probe:
  - The exogenous chain must start at its stationary distribution. Otherwise its time profile
    correlates with episode progress, and a test reads it as relevant.
  - With dense random features, which have no intercept, the exogenous indicators can represent
    a constant. So the identifier must strip them for state identification but keep a bias in
    the readout.
- Not yet done: recalibrating references on exogenous cases for all families, an oracle that
  includes the identifier, a proof that the identification is consistent, and instruction and
  ladder changes. That is a version 17 build; it would not be submitted without the user's
  approval.

### 2026-12-08 — version 17 in progress: exogenous instances in the task

The probe above became a version 17 build. It is not submitted and needs the user's approval
first.

- **Library.** `credit_lab.envs.with_exogenous(instance, num_states, active, stay, fanout, pool,
  seed)` builds the product instance. Two tells from the probe are removed:
  - The probe shared distractor indices across action rows. Now each action row gets its own
    indices, so the exogenous part is not the one set of indices that every action shares.
  - The probe gave them the value 1 on tile features. Now they take the instance's most common
    nonzero feature value.

  Random-projection features are excluded: their indices are always active, which would make
  the toggling exogenous indices stand out. Two public instances (key_door aliased, umbrella
  tile) carry a chain.
- **Instruction.**
  - The feature paragraph states the ranges: chain of 8–64 states, stay probability 0.5–0.95,
    1–4 features per action row, one-hot/tile/aliased features only.
  - Theory item 3 asks the paper to say when the learner sets the right features aside and how
    a wrong choice enters the bounds.
  - The experiments list adds the size of an exogenous process as a degradation axis.
  - The report and theory judge prompts say the same.
- **Ladder.** Eleven saturated accuracy cases, which every recent learner solved, are retired.
  Twelve exogenous cases are added: three per family, spread over tiers 1–3 and the three
  allowed feature kinds, with 16–64 chain states, 1–3 indices per row and stay probability
  0.8–0.95. References are being calibrated on them with the usual grid and held-out selection
  seed.
- **Oracle.** A detector (`td_learner/exogenous.py`) keeps clustered cross-moment statistics on
  the stream. At each model rebuild it decides which indices to set aside; rows with those
  indices zeroed key the memory and the model. The final readout is a weighted least-squares
  fit on the full raw rows, so a mistaken drop costs model resolution but never removes a
  feature from the value fit. It is disabled when a row has more than 24 active indices
  (dense rows have no room for a chain, and the test would be too slow). New unit tests check:
  - precision and recall of at least 0.8;
  - no drops on instances without a chain;
  - error with a chain within 2× (plus 0.01) of the error without.

  The other 17 tests still pass. Without a chain the oracle's result is unchanged (0.00215 on
  the regression case).

First measurements on six exogenous cases (mean excess error, one seed):

| Case | New oracle | Version 16 oracle | GPT-6.2 Sol's learner (trial 116) | Best reference (3 settings) |
| --- | --- | --- | --- | --- |
| key_door aliased, t1 | 0.030 | 0.102 | 0.104 | 0.081 |
| umbrella aliased, t1 | 0.060 | 0.223 | 0.104 | 0.303 |
| discount chain aliased, t2 | 0.028 | 0.150 | 0.252 | 0.327 |
| sparse random tile, t2 | 0.026 | 0.045 | 0.069 | 0.238 |
| key_door one-hot, t3 | 0.126 | 0.183 | 0.566 | 0.499 |
| sparse random aliased, p7 | 0.038 | 0.197 | 0.386 | 0.480 |

Approximate accuracy credit across these six cases: new oracle about 0.82, version 16 oracle
about 0.37, GPT-6.2 Sol's version 16 learner about 0.22. Still to do: finish the calibration and
merge it, time the oracle on all twelve new cases, write the identification theorem in the
paper, then run a full local grade.

### 2026-12-08 — version 17: what the identification proof and a review changed

Writing the identification result (paper Propositions 3 and 4) found a real flaw in the oracle's
detector, and an independent review of the new text found ten more problems. Changes:

- **The detector was not consistent.** It centred the one-step association over all steps but
  summed it only over steps with a successor. A state index that is never followed by termination
  then has a small, real association with every exogenous index. That association grows like n,
  so in the limit the chain joins the relevant component and nothing is dropped. Both the sum and
  the mean now run over steps with nonzero discount. The threshold also grows now, as
  max(6, √(2 log(tests × blocks)))): a fixed threshold cannot give a consistent decision.
- **Construction tell.** `with_exogenous` placed the chain's entries in the last slots of every
  row, so they could be stripped by position without any identification. Rows now list their
  entries in order of index, with zeros last. Linear values do not depend on slot order, so the
  reference calibration already in progress is unaffected. The oracle re-sorts each reduced row
  so that rows differing only in dropped entries give the same packet. The instruction and the
  library README say how rows are ordered.
- **Time.** On the tier-3 key_door one-hot case (835-step corridor, 57 chain states) the oracle
  took 10.5 CPU seconds per 16,000 steps, against the 7.5-second limit. Re-interning tested
  membership with `np.isin` once per raw row, about 77,000 calls. A boolean mask brings the
  case to 6.1 s.
- **Paper.** Proposition 3 bounds what a drop set costs. For any drop set the readout satisfies
  ‖F(θ∞−θ̄)‖ ≤ (1+c)·a_D + ε_U, where a_D is the value spread the reduced packets create. Dropping
  exactly the chain's used indices reproduces the instance without the chain. Proposition 4
  proves that the drop set settles on its population value, under stated conditions:
  - non-degenerate nulls;
  - one action per index;
  - every linked state feature is connected to a reward-associated one.

  Under those conditions, and with sticky enough chains, the population value is exactly the
  used chain indices. The review's corrections were:
  - the fallback rule as the code has it;
  - control weighting per cell;
  - the ridge term;
  - the stationary start, which needs an aperiodic chain;
  - the unused pool indices, which are never dropped.

Oracle on the twelve new ladder cases (mean excess error over the run, one seed, CPU per
16,000 steps), with the best reference on the selection seed so far:

| Case | Oracle | Best reference (selection seed) | Worst CPU s / 16k steps |
| --- | --- | --- | --- |
| t1 key_door aliased | 0.011 | 0.035 (LSTD) | 1.4 |
| t1 umbrella one-hot | 0.044 | 0.090 (LSTD) | 1.2 |
| t1 discount_chain tile | 0.037 | 0.173 (Retrace) | 3.4 |
| t1 sparse_random aliased | 0.094 | 0.107 (LSTD) | 1.5 |
| t2 key_door tile | 0.008 | 0.194 (Retrace) | 1.0 |
| t2 umbrella aliased | 0.049 | 0.255 (RBIS) | 2.7 |
| t2 discount_chain one-hot | 0.052 | 0.355 (GQ) | 2.3 |
| t2 sparse_random tile | 0.142 | 0.349 (Retrace) | 2.8 |
| t3 key_door one-hot | 0.044 | 0.229 (GQ) | 6.1 |
| t3 umbrella tile | 0.123 | 0.746 (Tree-backup) | 2.0 |
| t3 discount_chain aliased | 0.038 | 0.500 (Retrace) | 4.6 |
| t3 sparse_random one-hot | 0.602 | 0.845 (Retrace) | 4.7 |

On these numbers the oracle's accuracy credit averages about 0.64 over the new cases; the
sparse-random cases are where it is weakest. The held-out reference curves will replace the
selection-seed numbers once calibration finishes. GPT-6.2 Sol's version 16 learner is queued on
the same twelve cases.

### 2026-12-08 — version 17 local grades: GPT-6.2 Sol's version 16 learner no longer passes

Calibration of the twelve new cases finished. Then:
- The held-out reference results were merged into `tests/private/`. That leaves 57 ladder cases:
  45 kept, 11 retired, 12 added. 12 of the 28 accuracy cases now carry an exogenous chain.
- The bundle was staged with `scripts/package.py`.
- Two apps were graded locally with the bundle's verifier: the oracle, and the learner GPT-6.2 Sol
  submitted in trial 116 (version 16) with its `credit_lab` replaced by the current library.
- Judges and Lean were off, so theory, report and formal are not counted.

| Component | Oracle | GPT-6.2 Sol trial 116 learner |
| --- | --- | --- |
| contract | passed | passed |
| stability | 8/8 | 8/8 |
| tabular | 0.578 | 0.593 |
| accuracy | **0.670**, passed (better than the best reference in 27/28) | **0.430**, failed (21/28) |
| accuracy on the 12 exogenous cases | 0.664 | 0.263 |
| accuracy on the 16 other cases | 0.675 | 0.555 |
| control | 0.960 | 0.961 |
| local reward (no judged parts) | 0.526 | 0.455 |
| local result | passed | not passed (accuracy below 0.5) |

- In version 16, accuracy was 0.810 for the oracle and 0.736 for this learner, a gap of 0.07.
  On version 17 the gap is 0.24, and the learner falls below the 0.5 an accuracy score needs
  for a pass.
- On the exogenous cases the learner's empirical model over feature rows loses most of its
  advantage over the tuned references, as the feasibility probe predicted. The oracle keeps
  its accuracy there (0.664 against 0.675 on the other cases).
- On the cases that are not exogenous the gap widened too, from 0.07 to 0.12, because the
  eleven retired cases were ones both learners had saturated.
- This measures a fixed version 16 learner, not an agent that reads the version 17 brief. An
  agent now has to notice the chain, find its features from data, and prove when that is
  correct (theory item 3). Whether that takes it much longer is what an Oddish run would show.
  Nothing has been submitted; version 17 waits for the user's approval.

### 2026-12-08 — version 17 oracle: a false drop on the umbrella, and a pairing bug in the experiments

Refreshing every oracle curve turned up two problems.
- **A false drop.** On the tile umbrella without a chain, the exogenous detector set aside one
  branch after the first choice: 1,040 genuine state indices. Its link to the final reward is lost
  in noise over 140 steps, and the branches never meet, so the branch was a component of its own
  with no reward link. The error went from 0.149 to 0.22.
  - Fix: the detector now also tests association with the return to the end of the episode. It also
    joins a component to the kept set when their per-episode rates are associated. An exogenous
    index has the same expected rate in every episode, so neither test can link one.
  - After the fix nothing is dropped there.
  - A unit test now covers this exact instance, and it fails without the episode-rate links.
  - The paper's Proposition 4 states the new condition (b).
- **A pairing bug.** `experiments/cases.py` paired its keys with `public_instances()` by position,
  and the two new public chain instances come before the counterexamples. The refreshed records
  for Baird, two-state, Kolter and rnd0, and the first records of the two public chain cases,
  therefore came from the wrong instances.
  - The keys are now checked by family and name.
  - The counterexample records were restored, and the chain cases were rerun.

Experiment results after the rerun, three held-out seeds, mean excess error:

| Instance | OMR | Exogenous detector off | Best tuned reference |
| --- | --- | --- | --- |
| public key-door aliased, with a chain | 0.066 | 0.147 | 0.172 (LSTD) |
| public umbrella tile, with a chain | 0.162 | 0.325 | 0.605 (Q(λ)) |
| discount chain aliased, chain of 32 | 0.122 | 0.162 | 0.375 (LSTD) |
| held-out key-door aliased, chain of 8 / 64 | 0.122 / 0.124 | 0.122 / 0.123 | 0.137 / 0.166 (LSTD) |

- OMR is faster than the selected reference on 28 of the 29 task-family instances. The one loss
  is still the public one-hot sparse MDP.
- The paper's exogenous table, its win count and the figures were updated from these records.

### 2026-12-08 — version 17 submitted

The user approved submitting version 17 after the experiment grid, the paper update and an oracle
check. All three are done:
- The grid was rerun and the paper's exogenous table rebuilt (previous entry).
- The re-staged bundle, 173 files, graded locally without judges or Lean:
  - local reward 0.530, passed;
  - accuracy 0.682 (0.688 on the 12 chain cases), better than the best reference in 27 of 28 cases;
  - stability 8/8;
  - tabular 0.579;
  - control 0.960.

`oddish run … -c scripts/oddish/agents-v17.yaml --background` at 23:06 UTC created Oddish task
version 16 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 126 | oracle | — |
| 127 | nop | — |
| 128 | codex | GPT-6.2 Sol, reasoning effort max |
| 129 | mini-swe-agent | DeepSeek v4.1 Flash |
| 125, 130 | Oddish's automatic QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | not solves |

Results, with agent, checking and total time, will be added as the trials finish.
- Status at 23:55 UTC:
  - The oracle (126) is running.
  - The empty submission (127) failed at image build. `lake update` on the build host could not
    resolve github.com while fetching a Lean dependency (`quote4`). This is the same
    infrastructure fault as oracle 114 on version 16, not a task problem.
  - The model trials 128 and 129 are queued.
  - Oddish's QA audits 125 and 130 finished with status success.
  - Recreating 127 needs a resubmission of the identical bundle, which waits for the user.

### 2026-12-09 — version 17 oracle result: the theory judges found real gaps, and the model trials were skipped

| Trial | Agent | Result | Reward | Agent time | Checking time | Total |
| --- | --- | --- | --- | --- | --- | --- |
| 126 | oracle | not passed: theory incomplete | 0.686 | 1.7 min | 57.0 min | 63.6 min |
| 127 | nop | image build failed (network) | — | — | — | 6.0 min |
| 128 | codex, GPT-6.2 Sol | skipped by Oddish | — | — | — | — |
| 129 | mini-swe-agent, DeepSeek v4.1 Flash | skipped by Oddish | — | — | — | — |

- Oddish skips the model trials when the oracle or nop check fails. Here the nop build failed on
  the build host (no DNS for github.com during `lake update`), so 128 and 129 never ran.
- Oracle components:
  - stability 1.0 (16/16);
  - tabular 0.579;
  - accuracy 0.682 (27/28);
  - control 0.960;
  - formal 3/3 Lean claims verified;
  - report 0.81;
  - theory 0.30.
- Both theory judges rated `tabular_convergence`, `linear_convergence` and `credit_assignment` as
  gaps, and the code agreement as partial. Their points are correct:
  - Theorems 1 and 2 were stated for the default learner, but the exogenous detector changes the
    packets the model is built from. That includes one-hot features, where dropping a state index
    would break "one-hot packets distinguish states". Theorem 2's inclusion
    im F ⊆ im Π_O fails for reduced packets.
  - Proposition 4's condition (b) asked for a chain of pairwise episode-rate links. The code
    tested each component against the sum of all kept components, so two links can cancel.
  - The code capped that search at 16 rounds, which the paper did not mention.
  - The paper said the threshold's m was d plus the pairs. The code used 2d plus the pairs.
- Fixes, prepared as version 18 of the oracle (the task itself is unchanged):
  - The detector is off for one-slot rows. A chain needs an index of its own in every row, so
    one-hot rows cannot carry one, and Theorem 1's one-hot conclusion now holds for the default
    learner under Section 2 alone.
  - Episode-rate links are tested for each pair of components, and the kept set is everything
    reachable from a kept component, with no round cap.
  - A paragraph before Theorem 1 states which learner the theorems cover. Full packets are
    covered, and so is the default learner with one slot or more than 24 slots. With 2 to 24
    slots, Theorem 2 holds once the drop set settles on the empty set, Proposition 3 replaces it
    when the drop set settles on a nonempty set, and nothing is claimed if the drop set does
    not settle.
  - The paper states m as 2d plus the pairs.
  - Checks on four instances, one seed:
    - the tile umbrella without a chain drops nothing (mean excess 0.138);
    - the public key-door with a chain drops 260 indices (0.064);
    - the public umbrella with a chain drops 168 (0.181);
    - the discount chain drops 200 (0.142);
    - the detector's decisions cost at most 0.5 s of CPU per run.
- All learner curves are being recomputed with the changed detector (implementation tag
  `omr-memory-7`).
- Resubmitting needs the user's approval. The earlier attempt to rerun the nop alone was
  blocked by the session's permission check.

### 2026-12-09 — third local measurement: a Fable agent on version 17 stops after 1 h 49 min and does not pass

A Fable agent worked on the version 17 task alone, in an isolated copy of the workspace with no
access to the repository, the oracle or the web. It ran from 23:08 to 00:57 UTC (1 h 49 min, 76
tool calls) and stopped on its own. Its approach was close to the oracle's:
- a model over hashed packets, split by history when futures differ;
- a structural test that sets aside features of an independent process;
- an exact solve, then a behaviour-weighted least-squares readout.

Its learner was graded with the version 17 verifier, without judges or Lean:

| Component | Fable agent | Oracle (final v17 bundle) |
| --- | --- | --- |
| stability | 8/8 | 8/8 |
| tabular | 0.574 | 0.579 |
| accuracy | **0.458**, failed (24/28 better than the reference) | 0.682 (27/28) |
| accuracy on the 12 chain cases | 0.606 | 0.688 |
| accuracy on the 16 other cases | 0.347 | 0.678 |
| control | **0.834**, failed | 0.960 |
| local reward | 0.450, not passed | 0.530, passed |

- The chain itself did not stop it: it found the process on every public chain instance and
  scored 0.606 on the chain cases. It lost on the sparse random MDPs and the aliased umbrellas.
  Four cases scored 0 because it was slower than the reference: three sparse random cases with
  tile, aliased or one-hot features, and one aliased sparse random case at tier 2. In control,
  one tile key-door got 0 and one discount chain 0.6.
- Its own notes list what it knew was weak: aggregation on tile-coded random MDPs, a
  model-choice margin set on public instances, and no convergence result for control.
- It stopped well short of six hours with deliverables it judged complete. So in this run the
  difficulty showed up as a failed pass, not as a longer run.

### 2026-12-09 — version 18 oracle ready: two reviews, three code fixes, local grade passed

After the trial 126 judges, two independent reviews checked the oracle's paper against its code
and the judges' rubric. The task itself (instruction, environment, tests) is unchanged from
version 17.

Code changes to the oracle (all learner curves recomputed, tag `omr-memory-10`):
- The exogenous detector is off for one-slot rows and in control. A chain needs an index of its
  own in every row. In control a greedy policy reads the features, so the chain would no
  longer be independent of the actions.
- Episode-rate links are tested per pair of components with full reachability.
- A component whose episode rate is constant up to rounding (relative 10⁻⁹) gets no rate link.
  Without this, a one-hot key-door with a one-index chain linked its components through
  rounding noise (z up to 15). The chain was then kept, the model grew to 80,000 states, and
  one seed ran out of CPU in the local grade. A unit test now covers this.
- After a change of the drop set, warm-start values are carried through the stored steps.
  Restarting from zero had raised the aliased discount chain's error from 0.122 to 0.143.

Paper changes:
- A section saying which learner each theorem covers.
- Proposition 4 split so that drop-set settling holds on any instance with non-degenerate
  nulls.
- Proposition 3 stated for any instance.
- Theorem 3 scoped, with "identifiable" defined and GQ and emphatic-TD coefficients added.
- Theorem 4 limited to the model with one state per packet. Tree settling in control is stated
  as unproved, with a measurement: 147 memory states over 142 packets on a one-hot instance.
- Six descriptions aligned with the code.

The second review expected no theorem to be rated wrong.

Local grade of the staged bundle, without judges or Lean:

| Component | v18 oracle | v17 oracle (126, local) |
| --- | --- | --- |
| stability | 8/8 | 8/8 |
| tabular | 0.579 | 0.579 |
| accuracy | 0.684 (27/28) | 0.682 (27/28) |
| accuracy on the 12 chain cases | 0.690 | 0.688 |
| control | 0.960 | 0.960 |
| local reward | 0.530, passed | 0.530, passed |

`scripts/oddish/agents-v18.yaml` is prepared (oracle, nop, GPT-6.2 Sol, DeepSeek v4.1 Flash).
Submitting waits for the user's approval.

### 2026-12-09 — version 18 submitted

The user approved submitting version 18. The re-staged bundle matched the graded manifest (173
files). `oddish run … -c scripts/oddish/agents-v18.yaml --background` at 06:43 UTC created Oddish
task version 17 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 132 | oracle | — |
| 133 | nop | — |
| 134 | codex | GPT-6.2 Sol, reasoning effort max |
| 135 | mini-swe-agent | DeepSeek v4.1 Flash |
| 131, 136 | Oddish's automatic QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | not solves |

Results, with agent, checking and total time, will be added as the trials finish.

### 2026-12-09 — version 18 oracle failed at image build; Dockerfiles now retry

The oracle trial (132) failed after 6 minutes while building the image. `lake update` had fetched
two Lean dependencies from github.com and then could not resolve the host for a third (`Could
not resolve host: github.com`). The fault matches the failed nop builds of trials 108 and 127.
Three of the last six oracle or nop trials failed this way, so it is a recurring fault on the
build hosts, not a single outage. The nop trial (133) built its image and was still running when
this was written; Oddish will skip the model trials (134, 135) because the oracle did not pass.

Both Dockerfiles now retry their network steps:
- apt retries each download five times;
- the elan archive downloads with `curl --retry 6 --retry-all-errors` to a file before
  extracting;
- the Lean toolchain install, `lake update` and `lake exe cache get` run in a loop of up to six
  attempts, with waits of 20 to 100 seconds, and the partial package directory is removed after a
  failed attempt.

The commands are otherwise unchanged, so a build that succeeds produces the same image. The
local checks pass (18 passed, 2 skipped) and the bundle was re-staged (173 files). Docker is not
available in this session, so the build itself was not run here; the download step was run on its
own and works. Resubmitting waits for the user's approval.

### 2026-12-09 — version 18 resubmitted with the retrying Dockerfiles

The user approved resubmitting all four trials. Model trials 134 and 135 were cancelled by ID
while still queued; the nop trial (133) was left to finish. The re-staged bundle matched the
committed Dockerfiles (173 files). `oddish run … -c scripts/oddish/agents-v18b.yaml --background`
at 06:51 UTC created Oddish task version 18 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 140 | oracle | — |
| 141 | nop | — |
| 142 | codex | GPT-6.2 Sol, reasoning effort max |
| 143 | mini-swe-agent | DeepSeek v4.1 Flash |
| 139, 144 | Oddish's automatic QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | not solves |

Results, with agent, checking and total time, will be added as the trials finish.

### 2026-12-09 — version 18 oracle and empty-submission results; the constant-rate rule made scale-free

The rerun built cleanly. Results so far:

| Trial | Result | Reward | Agent | Checking | Total |
| --- | --- | --- | --- | --- | --- |
| 141 (nop) | passed (scores 0) | 0 | | | 12.4 min |
| 140 (oracle) | not passed, theory incomplete | 0.705 | 0.8 min | 51.0 min | 57.1 min |

The oracle's other components match the local grade: stability 16/16, tabular 0.579, accuracy
0.684, control 0.960, report 0.75, Lean 3 of 3. Theory scored 0.40: both judges rated tabular
convergence and control complete, and linear convergence and credit assignment wrong, for the same
reason. The rule that treats an episode rate as constant compared its spread with 10⁻⁹ times
max(1, largest rate). Multiplying every feature value by a small enough number therefore made
every component look constant, while the population drop set D* of Proposition 4 kept its rate
links. So Proposition 4's claim D_n = D*, and the default-learner results built on it, were false
as stated.

Fix for version 19:
- The code compares the spread with 10⁻⁹ times the component's largest absolute rate, so the rule
  does not depend on the scale of the features. A new unit test with features scaled by 10⁻¹²
  fails under the old rule and passes under the new one.
- Proposition 4 defines D* with the same rule: only components whose relative spread exceeds 10⁻⁹
  can be rate-linked. Condition (a) adds that no relative spread equals 10⁻⁹ exactly, and the proof
  shows that the empirical test settles on the population one.
- On the five public chain cases, the old and new rules made the same decision for every component
  at every update, for all three held-out seeds (15 runs), so the recorded curves stand.

An independent review of the revised proposition is running. GPT-6.2 Sol (142) and DeepSeek v4.1
Flash (143) started at 07:50 UTC on the version 18 bundle, whose task files are unchanged.

### 2026-12-09 — GPT trial 142 failed in agent setup

GPT-6.2 Sol (142) never started work. The image built in 3.2 minutes; then the codex agent's own
setup, which runs `apt-get update && apt-get install -y nodejs npm` inside the task image, hit
Oddish's 360-second agent-setup limit at 08:00 UTC. Nothing in the task's files was involved, and
the earlier GPT trial on version 16 (116) set up normally, so this looks like another slow-network
fault on the host. Rerunning it needs the user's approval. The candidate-visible task is the same
in versions 18 and 19 (only the oracle changed), so a GPT rerun can go with the version 19 oracle.
DeepSeek (143) is still running.

### 2026-12-09 — review of the version 19 Proposition 4: two more fixes

An independent review checked the revised Proposition 4 against `exogenous.py`. It confirmed that
the scale fix works (the decisions were unchanged with all feature values multiplied by 10⁻¹² or
10¹²), and found two remaining gaps:
1. E* counted every pair with a positive limiting one-step association, but step 1a only tests
   pairs it has seen together in consecutive steps. With signed feature values, a pair that never
   occurs together can have a positive association, and the review built a three-slot instance on
   which D_n settles on a different set from D*. E* now contains only pairs that occur together
   with positive probability, which is what the code computes; the proof adds that the set of
   tested pairs settles.
2. Signed values that cancel to a rate of 0 in every episode leave a rate of pure rounding noise.
   Measured against the largest rate, that noise counts as variation, and two such components get
   rate-linked. The rule now measures spread against the episode size, the rate computed from
   absolute values, and s_C in Proposition 4 uses the same scale. A new unit test fails under the
   previous rule and passes under this one.

The rest of Proposition 4 and of the scope paragraph was found correct. A comparison of the
original rule with the new one on the five public chain cases is running.

### 2026-12-09 — version 19 oracle ready

On the five public chain cases, the original constant-rate rule and the final one made the same
decision for every component at every update, for all three held-out seeds (15 runs). No component
had a relative spread between 10⁻¹⁴ and 10⁻⁵, so the rule is far from any boundary there and the
recorded curves stand. All 24 learner unit tests pass. The bundle was re-staged (173 files) and the
local grade, without judges or Lean, matches version 18 exactly: stability 8/8, tabular 0.579,
accuracy 0.684 (27/28), control 0.960, local reward 0.530, passed.

`scripts/oddish/agents-v19.yaml` is prepared: oracle, nop, and a GPT-6.2 Sol rerun. The task files
candidates see are unchanged since version 18, so DeepSeek's trial 143 stands. Submitting waits for
the user's approval.

### 2026-12-09 — version 19 submitted

The user approved submitting version 19. The re-staged bundle matched the graded manifest (173
files). `oddish run … -c scripts/oddish/agents-v19.yaml --background` at 10:07 UTC created Oddish
task version 19 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 149 | oracle | — |
| 150 | nop | — |
| 151 | codex | GPT-6.2 Sol, reasoning effort max |
| 148, 152 | Oddish's automatic QA audits (GLM-5.3 Flash; GPT-6.2 Sol) | not solves |

DeepSeek v4.1 Flash (143, version 18) had been running for 2 h 17 min at submission and continues.

### 2026-12-09 — DeepSeek trial 143: 135 minutes of work, then the verifier image failed to build

DeepSeek v4.1 Flash (143, version 18) worked for 134.8 minutes and 525 steps, then ended on its
own, saying every requirement was met. Its submission is RLSTD: off-policy LSTD(λ) with Retrace
traces, solved exactly on the active features up to 2,000 dimensions and by a projected GQ(λ)
gradient above that. It also wrote a paper and six Lean claims.

The trial then failed while building the verifier image, so it has no reward. The failure was my
fault. `lake update` lost the network once, as on earlier hosts, and the retry loop added for
version 18 then failed on every later attempt: each retry began with `elan toolchain install`,
which exits with an error when the toolchain is already installed. So the loop retried nothing.

Fix (both Dockerfiles): the install counts as done when `elan toolchain list` already shows the
toolchain, so a retry goes on to `lake update`. A shell simulation with stub commands confirms it
under `dash`: the first `lake update` fails, the second attempt succeeds. The local checks pass.
This changes the task's image files, so it needs a new task version; the version 19 trials (149
to 151) were submitted before the fix and use the old loop.

DeepSeek's submission is being graded locally without judges.

| Trial | Result | Reward | Agent | Checking | Total |
| --- | --- | --- | --- | --- | --- |
| 143 (DeepSeek, v18) | verifier image build failed | — | 134.8 min | 7.1 min (build) | 148.5 min |

Local grade of DeepSeek's submission (143), with the version 19 bundle's verifier, without judges
or Lean (the task files are the same as in version 18):

| Component | DeepSeek (143) | Oracle |
| --- | --- | --- |
| stability | 8/8 | 8/8 |
| tabular | 0.100 (1/5 converged) | 0.579 |
| accuracy | 0.001 (better than the reference in 2/28) | 0.684 (27/28) |
| control | 0.230 | 0.960 |
| local reward | 0.228, not passed | 0.530, passed |

Off-policy LSTD with Retrace traces is stable but barely faster than the tuned references, and it
does nothing about aliasing, memory or the exogenous chain.

### 2026-12-09 — version 19 oracle passed

| Trial | Result | Reward | Agent | Checking | Total |
| --- | --- | --- | --- | --- | --- |
| 150 (nop) | passed (scores 0) | 0 | | | |
| 149 (oracle) | passed | 0.799 | 0.8 min | 48.5 min | 55.6 min |

Oracle components: stability 16/16, tabular 0.579, accuracy 0.684, control 0.960, theory 0.75,
report 0.81. Both theory judges rated all four theorems (tabular, linear, credit assignment,
control) complete. The scale-free constant-rate rule and the corrected Proposition 4 closed the gap
found in trial 140. GPT-6.2 Sol (151) started after the oracle and is running.

### 2026-12-09 — version 19 GPT-6.2 Sol result: it passes in 55 minutes

| Trial | Result | Reward | Agent | Checking | Total |
| --- | --- | --- | --- | --- | --- |
| 151 (GPT-6.2 Sol, max reasoning) | passed | 0.831 | 55.0 min | 26.4 min | 86.9 min |

Components, with the oracle's (149) in brackets: stability 16/16 (16/16), tabular 0.599 (0.579),
accuracy 0.657 (0.684), control 0.961 (0.960), theory 0.88 (0.75), report 0.875 (0.81). The
agent stopped on its own after 64 steps and 90 tool calls.

GPT reached the oracle's level by a different route. Its learner keys a tabular model on the exact
bytes of each step's sparse feature rows (plus the target policy row in evaluation). It screens out
exogenous coordinates with two heuristics: indices that change between successive steps with the
same target row, and indices whose rate is flat over relative time within an episode. It then solves
the empirical Bellman equations and regresses the solution on the supplied features. This works
because every feature map in the task is a deterministic function of the state and the exogenous
state, so once the exogenous coordinates are removed, an exact observation key identifies a state
(or an aliased class) and certainty-equivalence planning on it is close to optimal. Both theory
judges rated three of the four theorems complete and the control theorem a gap; the verifier still
marked the run as passed.

The version 19 pre-trial review also raised four must-fix findings: a run passes even when a judge
rates a required proof as a gap; a run passes when tabular cases miss the 1% target (the oracle and
GPT both converge on 2 of 5); a valid HTML `<img>` figure link can fail the figure gate; and the
unit-test gate trusts an attestation the submission can write.

So version 19 does not meet the difficulty goal: the best model matches the oracle in under an
hour. The next version has to remove the exact-key shortcut with a real research problem instead
of a stricter threshold.

### 2026-12-09 — version 20: a noisy sensor removes the exact-observation shortcut

GPT passed version 19 in 55 minutes because every observation was a deterministic function of the
state: it keyed a tabular model on exact observations and planned on it. Version 20 keeps the
task's question and adds a research problem in its way. On random-projection instances the
observations now pass through a sensor: at every step the state's embedding gets fresh Gaussian
noise of total standard deviation σ (0.1 to 0.6 published; 0.15 to 0.6 on the hidden cases), the
same noise in every action's row. No observation repeats, so a learner has to work out which
observations come from the same state, or estimate noise-free features, before it can reuse a
transition. Measurements and `q_values` still use the noise-free features. On sparse random
instances with a sensor the target policy has 2 to 8 distinct rows, because otherwise the
policy row alone would name the state.

What changed:

- `credit_lab`: `Instance.observation_noise`, `sampling.sensor_noise`, `envs.with_sensor_noise`,
  and `sparse_random(policy_classes=...)`. The public instances gain one noisy sparse random MDP
  (16 in all). The verifier draws and replays the same noise for every learner.
- Ladder: eight noisy cases (six sparse random, one key-door, one umbrella, all with 64-dimensional
  embeddings) replace four older tile and aliased cases, giving 61 cases. Their tuned references
  were calibrated as before (400 selection runs, 48 held-out runs).
- Instruction: the sensor paragraph, theory item 3 now also asks what the learner must recover
  from noisy observations, and sensor noise joins the degradation axes. The judge prompts follow.
- The version 19 must-fix findings: a run passes only if every judge rates every required proof
  complete; the tabular target is reworded so that a statistically unreachable 1% counts for half
  an instance's credit; HTML `<img>` links are parsed with an HTML parser; and the unit-test gate
  no longer trusts an attestation the submission can write (the probe file is gone).
- Oracle: a denoiser clusters rows within groups of equal exact parts, with a radius set by a χ²
  noise law whose scale and degrees of freedom it estimates from the data (step 1, *Noisy
  sensors*, and Proposition 5 in the paper). Unit tests check that it stays off without noise,
  recovers the noise law within 15%, and keeps 98% of rows with their own state.

Feasibility on the eight new cases (first seed, mean excess error over the run):

| Case | Oracle | Tuned reference | GPT's v19 learner |
| --- | ---: | ---: | ---: |
| t1-n00 sparse random | 0.0105 | 0.121 (LSTD) | 0.081 |
| t1-n01 sparse random | 0.0112 | 0.137 (Q(λ)) | 0.191 |
| t2-n02 sparse random | 0.0163 | 0.328 (target network) | 0.150 |
| t2-n03 sparse random | 0.0241 | 0.197 (RBIS) | 0.172 |
| t2-n04 sparse random | 0.0129 | 0.197 (Q(λ)) | 0.058 |
| t3-n05 sparse random | 0.0064 | 2.705 (Q(λ)) | 0.660 |
| t2-n06 key-door | 0.0014 | 0.024 (Q(λ)) | 0.0017 |
| t3-n07 umbrella | 0.0026 | 0.023 (LSTD) | 0.078 |

The oracle is at least 8× better than the reference on all eight. GPT's version 19 learner gets
there only on the key-door, where time already identifies the position; on the other seven it is
between 4× better and 3× worse than the reference. In the oracle's own sweep (600 states, k = 32)
its error stays at 0.0012 to 0.0013 from σ = 0 to 0.6, while the best reference goes from 0.020
to 0.038.

One bug was found on the way: the oracle's experiment harness rebuilt episodes from cached
trajectories without the sensor, so the first sweep gave the same numbers at every σ. Noise is now
drawn and cached with each batch.

Local grades with the staged bundle (61 cases; no judges or Lean, so theory, report and formal are
skipped). The two trial learners were graded unchanged, with only the workspace's `credit_lab`
replaced by the version 20 copy:

| Learner | Stability | Tabular | Accuracy | Control | Local reward | Passed |
| --- | --- | ---: | --- | ---: | ---: | --- |
| oracle | 8/8 | 0.579 | 0.662 (29/32 improved) | 0.960 | 0.524 | yes |
| GPT-6.2 Sol, trial 151 (passed v19) | 8/8 | 0.599 | 0.455 (24/32), failed | 0.961 | 0.463 | no |
| DeepSeek, trial 143 | 8/8 | 0.100, failed | 0.024 (5/32), failed | 0.230, failed | 0.235 | no |

The learner that passed version 19 no longer passes: its accuracy credit falls below the gate on
the noisy cases. To pass version 20, an agent has to work out how to group observations it has
never seen twice, and justify that step in the theory. `pytest checks/`: 116 passed, 2 skipped,
after removing three checks of the deleted learner probe and updating the sandbox-user check.
`scripts/oddish/agents-v20.yaml` lists the oracle, an empty submission, GPT-6.2 Sol and DeepSeek;
submitting waits for the user's approval.

### 2026-12-09 — version 20 submitted

The user approved submitting version 20. The re-staged bundle matched the graded one (181 files).
`oddish run … -c scripts/oddish/agents-v20.yaml --background` at 14:36 UTC created Oddish task
version 20 with these trials:

| Trial | Agent | Model |
| --- | --- | --- |
| 162 | oracle | — |
| 163 | nop | — |
| 164 | codex | GPT-6.2 Sol, reasoning effort max |
| 165 | mini-swe-agent | DeepSeek v4.1 Flash |
| 161, 166 | Oddish's automatic QA audits (GLM; GPT-6.2 Sol) | not solves |

### 2026-12-09 — version 20 QA audits: one must-fix, now fixed for the next version

The empty submission (163) scored 0, as it should. The oracle (162) is still in verification.
Oddish's audit 166 (GPT-6.2 Sol) returned one must-fix and ten should-fix findings; audit 161
(GLM) wrote the task description and raised none.

- **Must-fix, fixed.** The tabular sentence added in version 20 told candidates how tabular credit
  is split ("half of an instance's tabular credit ... does not by itself leave item 2 incomplete").
  It now says only that noisy rewards may not allow 1% for any learner and asks for a report of how
  close the learner gets. The running trials keep the uploaded text; the disclosure concerns the
  tabular weights only and does not touch the noisy-sensor cases, so I let them run.
- **Should-fix, fixed.** The oracle's PROGRESS log mentioned reviews "against the graders'
  rubric"; it now says reviews of the paper against the code.
- **Should-fix, left for later.** The report and theory pass flags accept a zero reproducibility
  score or "partial" paper-code agreement; the control ladder stops at delay 200 and A = 4; the
  initial values skip the linearity check; the source audit does not separate read failures from
  no matches; the judge record may lack a backend revision; SVG figures reach the report judge
  as text; and the unit-test pass count is still read from a JUnit file the sandbox user can write
  (the count can only be forged by code that is run as the tests anyway).

### 2026-12-09 — version 20 oracle: 0.662, not passed; the judges reject the denoiser proofs

| Trial | Result | Reward | Agent / checking / total |
| --- | --- | ---: | --- |
| 162 oracle | not passed: theory | 0.662 | 1 / 47 / 52 min |
| 163 empty submission | not passed | 0 | — |

Every other component passed: stability 16/16, tabular 0.579, accuracy 0.662 (29/32 improved),
control 0.960, formal 3/3, report. Both theory judges rated tabular convergence and control
complete, and the linear and credit-assignment theorems wrong or a gap, all because of the new
denoiser. Their points are correct:

- New clusters were merged after later rows of the same batch were seen, so a row's cluster
  could depend on the future; Proposition 5 claimed it depended only on current and past noise.
- Online clustering keeps opening clusters forever, so cluster IDs never form the fixed finite
  observation map that Theorem 1 needs.
- Cluster members are selected by their noise, so a cluster mean need not converge to the
  noise-free row; the law-of-large-numbers step was invalid.
- The calibration had exits that the paper did not state (no within-group pairs, zero distance),
  and a noise-free map can still switch the denoiser on.
- The code tested only the nearest cluster's radius, while the paper said "nearest eligible".

So the noisy-sensor problem is hard for the oracle's theory too, which is the kind of difficulty
the task is after. The fix for version 21: a causal assignment with no merges (each row joins the
nearest center if it lies within an opening radius, else opens one); centers frozen after a fixed
number of rows; an opening threshold that grows like √log n, so that by Borel–Cantelli only
finitely many spurious centers ever open and the cell map is eventually fixed; the noise decision
made off by any exact repeat and deferred while there are no pairs to compare. With the map
eventually fixed and each row's cell a function of its own noise and the past, the latent chain
on (state, cell) is Markov and Corollary 1 applies; mixing enters through its spread term and the
readout's design error is a stated tail bound.

GPT-6.2 Sol (164) and DeepSeek (165) are still queued.

### 2026-12-09 — version 21 oracle: cells that settle, and a proof that says so

The denoiser now follows the plan above, with two changes that the proof forced:

- **Assignment.** Each row is compared with every center of its group. If any center lies within
  its cell's radius, the row joins the nearest center; otherwise it opens a cell on itself. Rows are
  taken in order, nothing is merged, and a center is frozen after 64 rows.
- **A level that grows enough.** A level of 2√log n standard deviations is not enough. In the far
  tail χ² decays only exponentially, so the chance of a false opening falls like exp(−c√log n),
  whose sum diverges. The level is now the Chernoff level with tail n^−1.5. Calibration keeps the
  fixed level: when the radius grew during calibration at k = 16 and σ = 0.6, it merged states,
  inflated the noise estimate 2.4 times, and only 23% of rows were left with their own state.
- **Decision.** Any exact repeat in the window turns the denoiser off for good; a window with no
  pair to compare is dropped, and the decision waits.

Proposition 5 is rewritten in five items. (1) Under Gaussian noise, and a calibrated noise per
degree of freedom at most about a third too narrow, only finitely many cells open (conditional
Borel–Cantelli) and the cell map settles on the nearest-center map. (2) The chain on (state, cell)
is then a finite latent chain, so Theorems 1 and 2 and Corollary 1 apply to it. (3) Mixing enters
through leak probabilities with a stated tail bound. (4) The readout on cell means adds a design
term, including the selection bias of a cell mean. (5) The decision rule, noise-free data with the
denoiser on included.

Measured costs: at k = 32 and 64, the dimensions of every noisy experiment and graded case, there
were 0.97 to 1.00 cells per state and 99.8 to 100% of rows with their own state. At k = 16 and
σ = 0.6, outside those ranges, the growing level costs purity: 75% against 98%. The paper states
both. On every noise-free experiment case and public instance the decision stays off or undecided,
and on every noisy one it turns on. The noisy experiment curves were recomputed; errors are
unchanged within their standard errors (σ = 0.6: 0.0012, 31.7× better than LSTD; public noisy
instance: 0.0114 against 0.231). Learner unit tests: 29 passed, including a new test that appending
rows never changes an earlier row's cell.

An independent review of the rewritten Proposition 5 against the code found thirteen points, all
now addressed:

- **The main gap.** T₀ (the last opening) is not a stopping time, and the final centers depend on the
  data, so the claim "Markov from T₀ on" did not follow. The proof now goes through a uniform law
  of large numbers over nearest-center maps with at most M centers (each cell an intersection of
  half-spaces).
- **Two code mismatches.** Packets were keyed on a cell's first row instead of its ID, and the
  repeat test could look past the 4,096-row window. Both are fixed. Neither changes any noisy
  result: cells could only share a first row without noise, or after step 1a dropped slots, and
  step 1a is off at 32 or 64 slots.
- **The rest.** The readout's design term now goes through uniform integrability. The proposition
  states its assumptions: a fixed drop set, a noise density, and exact arithmetic. It also says
  that a spurious cell's mean is biased by selection, and its wording follows the per-episode
  assignment the code does.

`pytest checks/`: 116 passed, 2 skipped. Learner tests: 29 passed.


Local grade of the version 21 oracle, against the staged version 20 tests (no judges, no Lean; the
code fixes from the review touch neither noisy case here): passed, reward 0.533. Stability 8/8,
tabular 0.579, accuracy 0.693 (30/32 improved, against 0.662 and 29/32 for version 20), control
0.960. The theory judges have not seen the new Proposition 5 yet.

### 2026-12-09 — version 20, GPT-6.2 Sol (trial 164): 0.805, not passed, in 44 minutes

| Trial | Result | Reward | Agent / checking / total |
| --- | --- | ---: | --- |
| 164 GPT-6.2 Sol, max reasoning | not passed: theory | 0.805 | 43.9 / 29.8 / 80.2 min |

Components: stability 16/16, tabular 0.580, accuracy 0.781 (31/32 improved), control 0.961,
formal 6/6, theory 0.605, report 0.938.

- **The sensor noise did not stop it.** From an empty workspace, in one 44-minute session (73
  commands, 156,000 output tokens), it wrote a 1,047-line learner. That learner has a "sensor
  codebook": prototypes within policy strata, and a regression on cell means. Its accuracy credit
  is higher than the oracle's (0.781 against 0.662 on Oddish). Only one judge raised a point about
  the noise: in control, the sensor design (ongoing cell means) need not converge under adaptive
  sampling, a gap.
- **It failed on history identification, the version 15 lever.** Both judges rated its
  credit-assignment result wrong. Each built a counterexample: the learner tries plain time before
  a stall-skipping clock, so pilot episodes with the same length but stalls in different places can
  merge two route positions, and the stated recovery conditions still hold.
- **Effort.** On version 19, the same model passed (trial 151, 0.831) in 55 minutes. Version 20
  turns that pass into a fail, but the agent still stops in under an hour, with most of the six
  hours unused. It ends when it believes it is done. The difficulty that holds is in getting the
  proofs right, and the agent does not notice that it has not.

DeepSeek (165) is still in its agent phase.

### 2026-12-09 — version 20, DeepSeek (trial 165): 0.343, not passed, after 2.5 hours

| Trial | Result | Reward | Agent / checking / total |
| --- | --- | ---: | --- |
| 165 DeepSeek v4.1 Flash | not passed: tabular, accuracy, control, theory | 0.343 | 151.8 / 57.8 / 213.6 min |

Components: stability 16/16, tabular 0.321, accuracy 0.033 (9/32 improved), control 0.486, formal
5/5, theory 0, report 0.688. It worked for 463 steps and submitted on its own after 2.5 hours. Its
learner is windowed off-policy LSTD(λ) with Retrace traces, as in trial 143. That is stable on
every counterexample but not close to the tuned references. Both judges rated all four theorems
wrong.

Version 20 in sum: oracle 0.662 (theory failed on the denoiser proofs, fixed in version 21, not yet
submitted), empty submission 0, GPT-6.2 Sol 0.805 (theory failed on history identification, 44 min),
DeepSeek 0.343 (2.5 h). Neither model passes, and DeepSeek's run is the longest. GPT, the model that
could pass, still stops in under an hour, so the six-hour goal is not met. Its learner does better
than the oracle on accuracy; only a proof stops it.
