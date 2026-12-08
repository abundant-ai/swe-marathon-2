# Progress log

All runs below used one CPU core (no GPU) with single-threaded NumPy.

## Step 1: pipeline

- Hypothesis: the useful freedom in an off-policy return is the per-step trace coefficient. I parametrized only
  that: G_t = r_t + g_t (v_{t+1} + c_{t+1} (G_{t+1} − q_{t+1})) with c = 1.5 σ(MLP), unit weights. Retrace, Q(λ)
  and Tree-backup are special cases, which `test_unit_traces_give_the_symbolic_retrace_return` checks.
- Meta-training: antithetic ES (8 pairs, σ = 0.05, Adam step 0.02, centered ranks) on a pool of 40 instances from
  the small end of the five training families, 40,000 steps per lifetime. Fitness: mean log ratio of the error
  area to Retrace(0.9) on the same instance and seed. One generation takes 16–23 s on one core, depending on machine load.
- Decision: NumPy learner instead of `rulelab.jax`, because this machine had no GPU. The pool is small enough
  that a generation is fast on the CPU.

## Step 2: first meta-run (discarded)

- Features were (π, μ, log ρ, log(1 − g)). After 40 generations the network was close to a constant trace of
  about 0.93, slightly better than Q(0.9) on a 16-instance validation pool (mean log area ratio to Retrace(0.9):
  −0.264 against −0.213 for Q(0.9)).
- While writing the fixed-point proof I found a flaw: g_t is 0 exactly when transition t terminates, so a trace
  that reads g_t is correlated with the step's TD error whenever termination is random. The fixed point then
  moves away from Q^π. The distilled operator had a −0.005 log(1 − g) term, small but enough to bias it.
- Decision: drop the discount from the features. The trace now depends only on (π, μ) of the taken action. I
  added a unit test with stochastic termination.

## Step 3: second meta-run (submitted)

- Same ES settings, features (π, μ, log ρ), 1,217 parameters, 40 generations, 776 s. Validation
  (`experiments/meta_compute.py`: 16 instances, 60,000 steps, seed 7), mean log area ratio to Retrace(0.9),
  lower is better: −0.254 ± 0.114 for the learned rule, −0.200 for the initial network, −0.213 for Q(0.9),
  −0.050 for Retrace(1). Paired over instances, the learned rule beats its own initialization by 0.05 ± 0.05
  and Q(0.9) by 0.04 ± 0.05, which is noise, and Retrace(1) by 0.20 ± 0.10.
- The ES meta-loss is noisy: some perturbations diverge (infinite area), which shows up as large or infinite
  generation means. Rank-based updates kept the center stable.
- What the network computes: a trace near 1 almost everywhere, including c ≈ 1 when π(a|x) = 0. It never cuts the
  trace for off-policy actions. That is why it learns fast and why it is unsafe.

## Step 4: distillation

- Fitted closed forms to c(π, μ) on 20,000 sampled (π, μ) pairs. Ratio-based forms (Retrace-like truncations,
  power laws) fail (R² ≤ 0.01). A quadratic in (π, μ) reaches R² 0.68. Adding the clipped log ratio reaches
  R² 0.992: c_F = clip(0.871 + 0.155 π + 0.086 μ − 0.020 clip(log(π/μ), −6, 6) − 0.069 π μ, 0, 1.5).
- The log-ratio term is what raises the trace when π(a|x) = 0: log ratio is clipped at −6, adding 0.12.

## Step 5: safety

- Safe operator: c_S = max(0, min(c_F, π/μ)). Claim: evaluation, γ ≤ 0.999, any behavior, modulus γ.
- Exact checks (`rule_discovery.search`, `experiments/safety_table.py`): the learned rule and the faithful
  operator expand distances by up to about 2× on 2–3 layer MDPs with deterministic targets and ε ≥ 0.3. The safe
  operator kept residuals at the 1e-14 level and moduli below γ on every instance I tried.
- Control: the safe operator is not a contraction in the brief's sense. The greedy policy jumps at ties, so
  two tables that differ by 0.01 can map 25–50× further apart. I made no control claim and wrote 5 control
  counterexamples. What I can prove is a one-sided bound, T Q − Q* ≤ γ ‖Q − Q*‖ (paper, Theorem 5).

## Step 6: checks and a corrected theorem

- Reran the submitted meta-training command with snapshots. The parameters are bit-identical to the first run
  (906 s this time, on a loaded machine).
- My draft of Theorem 5(b) claimed the two-sided bound ‖T Q − Q*‖ ≤ γ ‖Q − Q*‖ in control as a sketch. The
  safety table measured max(Q* − T Q) above γ ‖Q − Q*‖ for the safe operator (by up to 0.13), and a larger probe
  found the same for Retrace(1) (up to 0.49). The upper side held everywhere with a margin of at least 0.55.
  I rewrote (b) as the one-sided statement with a full proof and said why the lower side fails.
- The quick meta-training command (15 generations, pool 16) gave validation losses −0.23, −0.43, −0.38, −0.25.
  It checks that the pipeline runs; it is too short and noisy to show learning.

## Open

- The learned rule's gain over a tuned Q(λ) is small. A larger meta-run (more generations, larger pool, the GPU
  learner) is the obvious next step and was not attempted here.
- Every-visit bias: the learner averages all visits of a pair in a batch. In MDPs with revisits this is a biased
  estimate of the expected operator, so the convergence theorem is stated for MDPs without revisits.
