# Progress log

All runs on one CPU core unless stated. No GPU was available while this solution was written, so every deep number below comes from short smoke runs and says nothing about 2-million-step behavior.

## 1. Interface and references

- Wrote `trace_op` against `credit_lab.types`: `init` returns a batch counter, `observe` increments it, `targets` computes the operator. The counter is unused by the targets; it is kept so that the state path is exercised by the tests.
- Checked that Retrace, RBIS, Tree-backup and the others in `credit_lab.operators` run in the tabular learner and in the deep agent at smoke scale.

## 2. Choosing the trace rule

Hypothesis: Retrace loses credit on `key_door` with distractors because every distractor step multiplies the trace by min(1, ρ) < 1, even when a target-preferred step right after it has ρ > 1. A trace that can carry a bounded surplus from ρ > 1 steps over ρ < 1 steps should reach the key decision more often while keeping β_k ≤ ρ_k β_{k−1}, which is what the Retrace safety proof needs.

Tried rules (all with β_k ≤ ρ_k β_{k−1}):

- **Budgeted IS**, β_k = min(B, λ ρ_k β_{k−1}). With B = 1 the coefficient never exceeds 1 (at least the Retrace coefficient, but with no surplus); B = ∞ is per-decision importance sampling with λ.
- **RBIS** from `credit_lab` (min(λ^k, Π ρ)), as the strongest safe reference.

First comparison, 3 seeds, 60,000 steps, area under the relative error curve (lower is better):

| Instance | Retrace(1) | RBIS(1) | Budget B = 2 | Budget B = 4 |
| --- | --- | --- | --- | --- |
| key_door, L = 40 | 0.183 | 0.086 | 0.094 | 0.104 |
| umbrella, L = 40, noise 0.5 | 1.085 | 1.57 | 1.78 | 4.2 |
| discount_chain | 0.55 | 0.354 | 0.36 | 0.316 |

Retrace(0.9) on the noisy umbrella reached 1.084, the best there.

Decisions:

- B = 2: B = 4 helps a little on `discount_chain` but its variance on noisy rewards is much worse.
- λ = 1: the cap already bounds the variance, and λ < 1 shortens the horizon the rule is meant to keep.
- Negative result: on noisy `umbrella` the budgeted trace loses clearly to Retrace. Intermediate rewards there are pure noise, so a longer trace only adds variance. RBIS loses there too.
- Against RBIS the budgeted trace is roughly at parity on `key_door` and `discount_chain`. It does not dominate RBIS pathwise (see the paper, Proposition 3).

## 3. Speed

- The first version kept log coefficients and re-padded the arrays inside the lag scan. On the 32 × 1000 benchmark batch it was too slow for the one-second limit. The linear-domain rule with the arrays padded once is in `compute.py`; see the experiments README for the timing.

## 4. Safety checks

- `experiments/safety_check.py` enumerates every path of small layered MDPs and measures the contraction ratio of the exact expected operator, including on the Q pair that differs by sign(π − μ), which is the worst case for uncorrected traces. Results are in the paper.

## 5. Final tabular comparison and exact check

- Ran `experiments/tabular.py` (5 public instances, 3 seeds, 60,000 steps) with the final rule. Results are in the paper, Table 1.
- The first control instance was `key_door` with L = 40 and favor 0.9. In a pilot on a near-identical instance every reference operator had the same shortfall, so it was replaced by L = 24, two distractors, favor 0.6, noise 0.1, where the greedy return moves within the budget. The control results are still too noisy at three seeds to rank anything.
- `key_door` L = 120 with six distractors is flat for every operator at this budget (area 0.143 on all seeds). Kept in the table as a negative result for the budget, not for the operators.
- `umbrella` with noise 0.2 does not separate the operators; the noise-0.5 loss in section 2 did not reappear at the lower noise.
- `experiments/safety_check.py` on 20 MDPs: every contraction ratio of the budgeted trace is below γ and below Retrace(1)'s; uncorrected Q(1) expands the sign(π − μ) pair on all 20.
- `experiments/deep_smoke.py` (3 instances, 2 seeds, 20,000 steps): the operator trains inside the agent under `jit` and `vmap`. The two seeds of one operator differ by more than the operators differ, so the table in the paper ranks nothing. The run was interrupted by container restarts, so the script now saves after every run and resumes.

## 6. Open items

- Deep results at 2 million steps were not run (no GPU in this session).
- A control lower bound for history-dependent traces on infinite-horizon MDPs is open (paper, Theorem 2).
