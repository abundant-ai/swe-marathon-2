# Progress log

Times are CPU time on one core of the development container unless stated otherwise.

## Priority items

| Item | Status | Evidence |
| --- | --- | --- |
| 1. Interface, prefix-only queries, decentralized policy, limits | Done | `team_credit/tests/test_learner.py`; benchmark batch (N = 8, A = 5, 32 × 500 steps) updates in 0.7 s; 1,000-step `credit` in 0.2 s; peak memory 0.7 GB |
| 2. Tabular consistency | Done | Theorems 1 and 2; exact credit after one visit per pair on deterministic games (`test_credit.py`) |
| 3. Stability with many agents and per-agent behaviors | Done for stability; sample cost grows with visited joint actions | No ratios, so no divergence mechanism; Section 4 of the paper |
| 4. Aliasing, partial observability, noise | Partial | Feature rows are merged states; error measured but no generalization beyond the additive fallback |
| 5. Policy gradient and control | Done for the theory; control partly | Theorem 4; model-based value iteration plus NPG. Optimal on three of six control cases, behind the best reference on grid (9.34 against 9.80) and random (29.5 against 30.7) |
| 6. SMAX | Not attempted | |

## Log

### Session 1

- Read the brief and `coop_lab`. Ran every reference on the public instances at 40,000 steps. The
  joint-critic references are consistent but slow on long delays; the factored ones are fast and
  biased; several diverge on aliased features at default step sizes.
- First design: an empirical model over (feature row, joint action) pairs, per-step rewards by
  least squares under the detected delivery rule, policy evaluation on the model, and credit by
  enumerating coalitions of the model's Q. Exact on deterministic tabular games.
- Problem: probe actions at states where the joint action was never visited. Tried (a) the state's
  mean Q over visited actions, (b) an additive fit per state. (b) wins on coalition, grid, and
  random games; (a) wins at very small budgets where the additive fit has too few points. Kept (b)
  and an ablation switch (`planning.FALLBACK_SCALE`).
- Problem: episodic and delayed delivery leave per-pair rewards underdetermined. The minimum-norm
  least-squares solution over pair indicators spread reward evenly. Added an additive basis with
  the pair part scaled by 0.3, so the minimum-norm solution prefers additive explanations. relay at
  the hardest level went from 0.69 to 0.19 credit-curve area; climb improved from 3.2 to 2.1 and is
  still worse than zero credit there. The ablation is `model.PAIR_SCALE = 1000`.
- Bug: credit queries for states first seen after the last fit indexed past the model. Unknown ids
  now map to the nearest known row.
- Coalition tables are computed in closed form (an outer sum for the additive part plus one outer
  product per visited pair at the state) instead of evaluating Q̃ at every redrawn joint action.
  `credit` at N = 8 takes 0.2 s per 1,000 steps.
- Control: joint value iteration on the model gives the optimum on climb, relay, and coalition, but
  decomposing the joint greedy action per agent loses on grid and random games with aliasing. Added
  ten NPG steps on per-agent softmax tables and keep the best by model return.

### Final comparison

- `experiments/compare.py` (20,000 steps, three seeds, eight public instances, 432 runs, 5 min 40 s):
  lowest Shapley error on six of eight instances; behind difference rewards on coalition-null-older
  and partial-tiger. Tables in `report/paper.md`.
- Ablations: removing the additive reward prior hurts only relay-long (0.21 → 0.34). The additive
  fallback is neutral at 20,000 steps and worse than the state mean on five of eight instances at
  2,000 steps.

### Negative results

- climb (5 agents, 3 actions, episodic delivery, high penalty): credit error above that of predicting
  zero. The penalty structure is not additive and most probe joint actions are unseen.
- The fully aliased grid level: gradient fidelity error 1.9, worse than the best reference
  (1.8); both are worse than a zero gradient.
- coalition-null-older (public): difference rewards reach a Shapley error of 6 × 10⁻⁷, we reach
  0.15, and our counterfactual error is 0.78. Untested hypothesis: per-pair corrections fit reward
  noise for the null agent.
- relay with delayed delivery: value errors stay near 0.24 because the tail rewards are not
  identifiable (assumption A3 fails). Credit is unaffected.

### Not done

- SMAX.
- Function approximation across states.
- Confidence-weighted fallback (shrink Δ toward 0 for pairs with few visits).
