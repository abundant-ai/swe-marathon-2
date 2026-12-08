
## 4. Experiments

All numbers in this section were produced on one CPU core of a shared machine; the commands and their run times are in `experiments/README.md`. No GPU was available, so the deep results are smoke runs only.

### 4.1 Exact safety check (Table 2)

`experiments/safety_check.py` draws 20 random layered MDPs (3 layers of 2 states, 3 actions, two successors per pair, Gaussian rewards), a target π from a Dirichlet(0.5) and a behavior μ mixed 90/10 with uniform so that it has full support. For each start pair it enumerates every path to termination with its probability under μ and computes R Q exactly. It reports the fixed-point error ‖R Q^π − Q^π‖∞ and the largest ratio ‖R Q₁ − R Q₂‖∞ / ‖Q₁ − Q₂‖∞ over random Q pairs and the pair that differs by sign(π − μ). γ = 0.99.

**Table 2.** Exact contraction ratio over 20 MDPs (γ = 0.99).

| Operator | Largest ratio | Median ratio | Smallest ratio | Largest fixed-point error |
| --- | --- | --- | --- | --- |
| Budgeted trace (λ = 1, B = 2) | 0.931 | 0.696 | 0.319 | 1.3e-15 |
| Retrace(1) | 0.953 | 0.833 | 0.507 | 1.8e-15 |
| Q(λ = 1), uncorrected | 2.932 | 2.173 | 1.181 | 1.1e-15 |

Every ratio of the budgeted trace is below γ, as Theorem 1 predicts, and below Retrace(1)'s ratio on all 20 MDPs. That matches the modulus η = γ − (1 − γ) Σ_t γ^t E[C_t]: a longer expected trace gives a smaller modulus. Q(λ) without correction has the right fixed point (Q^π is a fixed point of every operator here) but expands the sign(π − μ) pair, so a fixed-point test alone would not catch it.

### 4.2 Tabular credit assignment (Table 1, Figure 1)

`experiments/tabular.py` runs every operator through the `credit_lab` replay learner with its fixed settings, on the same three seeds and 60,000 steps per run. For evaluation instances the number is the area under the relative error curve at the decision states; for the control instance it is the area under the shortfall 1 − R of the normalized greedy return (it can exceed 1 when the greedy policy does worse than the normalizer's floor). Lower is better. The references get four values of λ each; the budgeted trace has one configuration, chosen earlier on other instances (`dev/PROGRESS.md`).

**Table 1.** Mean ± standard deviation over 3 seeds of the area (lower is better).

| Operator | key_door L60 d4 | key_door L120 d6 | umbrella L40 noise 0.2 | discount_chain c4 d60 | key_door L24 control |
| --- | --- | --- | --- | --- | --- |
| Budgeted trace (B = 2) | 0.121 ± 0.012 | 0.143 ± 0.000 | 0.705 ± 0.153 | 0.572 ± 0.024 | 0.838 ± 0.463 |
| Retrace(0.8) | 0.198 ± 0.001 | 0.143 ± 0.000 | 0.760 ± 0.233 | 0.797 ± 0.010 | 1.325 ± 0.173 |
| Retrace(0.9) | 0.194 ± 0.003 | 0.143 ± 0.000 | 0.725 ± 0.213 | 0.763 ± 0.011 | 1.075 ± 0.672 |
| Retrace(0.95) | 0.190 ± 0.003 | 0.143 ± 0.000 | 0.709 ± 0.205 | 0.743 ± 0.013 | 1.000 ± 0.802 |
| Retrace(1.0) | 0.186 ± 0.003 | 0.143 ± 0.000 | 0.694 ± 0.199 | 0.721 ± 0.015 | 1.387 ± 0.163 |
| RBIS(0.8) | 0.154 ± 0.004 | 0.143 ± 0.000 | 0.694 ± 0.180 | 0.662 ± 0.021 | 1.150 ± 0.543 |
| RBIS(0.9) | 0.130 ± 0.012 | 0.143 ± 0.000 | 0.665 ± 0.194 | 0.610 ± 0.022 | 1.438 ± 0.022 |
| RBIS(0.95) | 0.119 ± 0.015 | 0.143 ± 0.000 | 0.667 ± 0.196 | 0.582 ± 0.024 | 1.412 ± 0.121 |
| RBIS(1.0) | 0.111 ± 0.017 | 0.143 ± 0.000 | 0.686 ± 0.181 | 0.561 ± 0.021 | 0.987 ± 0.610 |
| Tree-backup(0.95) | 0.199 ± 0.001 | 0.143 ± 0.000 | 0.738 ± 0.228 | 0.821 ± 0.005 | 1.450 ± 0.043 |

![Figure 1: area of each operator family's best configuration divided by the best reference area, per instance; bars show the mean and whiskers the range over the three seeds.](figures/tabular.png)

**Figure 1.** Best configuration of each family relative to the best reference, per instance (log scale; below 1 is better than every tuned reference).

What the numbers show:

- **Against Retrace the budgeted trace wins where traces get cut.** On `key_door` L60 it has 0.65× the area of the best Retrace (0.121 against 0.186), and 0.79× on `discount_chain` (0.572 against 0.721). The seed spread is much smaller than these gaps. This is Proposition 3.1 at work: the distractor steps have ρ < 1 and Retrace never recovers from them.
- **Against tuned RBIS it ties or loses slightly.** On `key_door` L60 RBIS(1) is 0.111 against our 0.121, and on `discount_chain` 0.561 against 0.572; both differences are within one standard deviation over three seeds. Proposition 3 explains why we cannot expect more: RBIS keeps an unbounded surplus and our cap spends it.
- **The noisy `umbrella` instance does not separate anything.** All operators lie between 0.665 and 0.760 with seed spreads near 0.2.
- **`key_door` L120 d6 is flat.** Every operator, including ours, sits at 0.143 on all seeds: within 60,000 steps no operator moved the error at the decision states. This instance is too hard at this budget and says nothing about the operators.
- **The control instance is too noisy at three seeds.** Our mean (0.84) is the lowest, but its seeds range from 0.45 to 1.35 and the references overlap it. We do not claim a control advantage.

### 4.3 Deep agent (Table 3)

DEEP_SECTION

## 5. What transfers from the tabular part to the deep agent

The safety argument transfers unchanged in form (Proposition 4.1): the target network plays the role of the fixed Q, and the windows of length 100 are covered by Theorem 1 for any T. The cap B also transfers as a bound on the regression targets (Proposition 4.3), which matters more in the deep agent than in the tabular one because the Huber loss and the network are sensitive to rare large targets.

What may not transfer is the credit-assignment advantage. In the tabular runs, the advantage over Retrace comes from windows where a distractor step (ρ < 1) is followed by target-preferred steps (ρ > 1). In the deep agent, π is greedy with respect to the online network, and each actor i behaves ε_i-greedily with respect to the network it held when it acted, with ε_i from 0.4 down to 0.4^8 (`credit_lab/deep/agent.py`). So ρ is 0 when the recorded action is not the current greedy one, and 1/(1 − ε_i + ε_i/A) otherwise: at most about 1.5 for the most exploratory actor and almost exactly 1 for the others. One action that the current network would not take makes ρ = 0, which cuts every trace, ours included, since β ≤ λ ρ β. Our surplus only builds up on agreeing steps of exploratory actors, by a factor of at most about 1.5 per step. Two consequences follow. First, with a greedy target there are no partial cuts (ρ is 0 or at least 1), so the budgeted trace and Retrace(1) cut at the same steps; ours only differs by the surplus it carries on exploratory actors' windows, which raises the weight of later corrections up to B. Any gain over Retrace must come from that. Second, any deep advantage over Peng's Q(λ) would have to come from Peng's bias hurting, not from our trace being longer: Peng's never cuts.

We expected, before any deep run, that the budgeted trace would match Retrace(1) closely on the standard games and the `delayed` variants, and that it would need a softer target policy to show any gain on `key_door_pixel`. We did not test a softmax target; it is the first experiment we would run with a GPU.

## 6. Limitations

- No deep result at the intended scale. Requirements 3 and 4 are untested; the smoke runs above only show that the operator runs in the agent.
- Three seeds in the tabular part. The ties with RBIS are within noise; a claim either way needs more seeds.
- One configuration of the budgeted trace against four of each reference. B = 2 was chosen on earlier instances; B and λ were not tuned on these.
- The control result (Theorem 2) is one-sided outside the finite-horizon case.
- The safety experiment covers only small layered MDPs; it is evidence for Theorem 1, not a replacement for it.

## References

- R. Munos, T. Stepleton, A. Harutyunyan, M. G. Bellemare. Safe and efficient off-policy reinforcement learning. NeurIPS 2016.
- B. Daley, M. White, C. Amato, M. C. Machado. Trajectory-aware eligibility traces for off-policy reinforcement learning. ICML 2023.
- D. Precup, R. S. Sutton, S. Singh. Eligibility traces for off-policy policy evaluation. ICML 2000.
- J. Peng, R. J. Williams. Incremental multi-step Q-learning. Machine Learning 22, 1996.
- K. Young, T. Tian. MinAtar: an Atari-inspired testbed for thorough and reproducible reinforcement learning experiments. 2019.
- R. Agarwal, M. Schwarzer, P. S. Castro, A. Courville, M. G. Bellemare. Deep reinforcement learning at the edge of the statistical precipice. NeurIPS 2021.
