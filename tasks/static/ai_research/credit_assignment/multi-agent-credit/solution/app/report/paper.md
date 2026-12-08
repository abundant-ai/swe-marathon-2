# Model-based interventional credit for cooperative teams

## Summary

We estimate each agent's Shapley credit φ_i and counterfactual credit κ_i at every step from
off-policy, decentralized episodes with delayed team rewards. The learner fits an empirical model
of the game over visited (state, joint action) pairs, recovers per-step rewards from delivered
rewards by least squares, evaluates the target policy on the model, and reads both credits off the
model's action values in closed form. It uses no importance ratios, so its error does not grow with
products of ratios across agents or steps. It is exact on deterministic tabular games after one
visit per relevant pair, and consistent on stochastic ones (Theorems 1 and 2). In control it runs
joint value iteration and a natural policy gradient on the model (Theorem 4).

Priority items: 1 and 2 are complete. Item 5 is complete for the theory (Theorem 4) and
implemented; on the evaluation's six control cases it matches the optimum on three and trails the
best reference on two (grid and random games). Item 3 is complete for the guarantee and stability; its
sample cost grows with the number of joint actions visited, which we measure and state. Item 4 is
partial: we state what the guarantee becomes under aliasing and partial observability and measure
the error, but the method has no generalization across states beyond an additive fallback. Item 6
(SMAX) was not attempted.

## 1. Setting and notation

A game has joint states s, joint actions a = (a_1, …, a_N) with A actions per agent, reward r(s, a),
transition P(s' | s, a), per-state termination, and discount γ ∈ (0.95, 1]. A decentralized target
policy is π(a | s) = Π_i π_i(a_i | o_i(s)). For a coalition C of agents,

v(C) = E_{b ~ π}[Q^π(s, (a_C, b_{−C}))] − V^π(s),

φ_i = Σ_{C ⊆ N∖{i}} |C|! (N − |C| − 1)! / N! · [v(C ∪ {i}) − v(C)], and κ_i = v(N) − v(N∖{i}).

Episodes show state features, observation features, actions, the behavior and target
distributions at every step, discounts γ_t (0 on termination), and rewards as delivered. Delivery
moves the reward earned at step t to a step f(t) ≥ t and multiplies it by γ^{t − f(t)}.

## 2. Method

**Indexing (`indexing.py`, `buffers.py`).** Every distinct state feature row gets a model state id x,
and every distinct observation row of agent i an observation id. With one-hot or factored features,
x is the joint state. With aliased features, states with the same row share an id.

**Delivery rule and rewards (`delivery.py`, `model.py`).** Non-zero delivered rewards before an
episode's last step reveal the rule: none means episodic delivery; steps t' whose t' + 1 share a
divisor K ≥ 2 mean windows of K; otherwise the first such step D is a delay (D = 0: immediate).
Given the rule, the delivered rewards are a known linear map G of the per-step rewards:
d = G r, with G[k, t] = γ^{t − f(t)} when step t is delivered in equation k. We write per-step
rewards as

r_t = c(x_t) + Σ_i g_i(x_t, a_{t,i}) + s · z_{p_t},

where p_t is the visited pair (x_t, a_t) and s = 0.3, and solve min ‖G B w − d‖² by LSQR from zero,
which returns the minimum-norm solution. When the rule leaves rewards undetermined (episodic
delivery, short budgets), the solution explains as much as it can with the additive part, because
the pair part costs 1/s² ≈ 11 times more norm. When the data determine every pair's reward, the
basis does not matter: every least-squares solution gives the same r̂_p. Under immediate delivery we
use each pair's mean reward directly. When two rules fit, the one with the smaller residual wins.

**Empirical model.** For each visited pair p with n_p visits, r̂_p is the recovered reward and Ĝ_p
is the row Σ_{t∈p} γ_t e_{x_{t+1}} / n_p, so r̂_p + Ĝ_p V estimates r(x, b) + E[γ_t V(x')], with
termination folded into γ_t.

**Completed action values (`planning.py`).** At state x, the model only knows Q at visited joint
actions. We complete it with an additive fallback:

Q̃(x, b) = f(x, b) + Σ_{p at x} Δ_p 1[b = b_p],   f(x, b) = c(x) + Σ_i g_i(x, b_i),

with Δ_p = Q_p − f(x, b_p) and Q_p = r̂_p + Ĝ_p V. The fallback is a count-weighted ridge fit of Q
at the visited pairs of each state, centered on their mean. The value is the expectation of Q̃
under the full product policy:

V(x) = F(x) + Σ_{p at x} π_p (Q_p − f_p),   F(x) = c(x) + Σ_i ⟨g_i(x, ·), π_i(· | x)⟩,

where π_p = Π_i π_i(b_{p,i} | x). For fixed f this is the linear system
(I − W Ĝ) V = F − W f + W r̂ with W[x, p] = π_p. We solve it with a sparse LU factorization,
refit f, and repeat three times. The first solve renormalizes π over visited joint actions. When
every joint action of x has been visited, Σ_p π_p = 1, f cancels, and V(x) = Σ_b π(b | x) Q(x, b)
exactly.

**Credit (`credit.py`).** For a step with model state x, joint action a, and target distributions
π_i(· | o_{t,i}) from the episode, all 2^N coalition values of Q̃(x, ·) are computed in closed form.
The additive part factorizes over agents. Agent i contributes g_i(x, a_i) if it keeps its action
and ⟨g_i, π_i⟩ if it redraws, so the 2^N table is an outer sum. Each correction Δ_p contributes
Δ_p Π_{i keeps} 1[b_{p,i} = a_i] Π_{i redraws} π_i(b_{p,i}), an outer product of per-agent pairs.
The cost is O(2^N (N + m_x N)) for m_x visited pairs at x. The Shapley and counterfactual credits
then follow exactly from the table with the Shapley weights. No coalition sampling is used.

**Queries.** `values` and `credit` read only the step's own row (state, action, target
distribution), so row t depends only on the prefix up to t. Unknown feature rows map to the
nearest known row. Queries never change the learner. The model is refitted when the data have grown
by 20% since the last fit, which keeps total fitting cost within a constant factor of one fit.

**Control (`control.py`).** On the model we run joint value iteration over visited pairs and give
each agent its component of the best joint action at the states behind each of its observations,
as softmax logits of height 8. We then take ten natural-gradient steps on the per-agent softmax
tables θ_i[o, a]. Agent i's step at observation o is the d^π-weighted mean of its marginal
advantage Ā_i(x, a) = E_{b_{−i} ~ π_{−i}}[Q(x, (a, b_{−i}))] − V(x) over the states behind o, scaled so
the largest step is 2. Here d^π solves (I − (WĜ)^T) d = ρ for the empirical start distribution ρ.
The policy with the best model return among the candidates is kept.

**Configuration.** One configuration for every instance: s = 0.3, ridge 10⁻³ for the fallback,
LSQR at most 400 iterations with damping 10⁻⁶, refit growth 1.2, three completion rounds, greedy
logit 8, ten NPG steps of size 2.

## 3. Theory

Assumptions. (A1) Tabular: features identify the joint state (one-hot or factored), and the game
is fully observed. (A2) Coverage: every pair (s, b) with d_π(s) π(b | s) > 0 has positive behavior
probability. Under ε-soft behaviors with per-agent ε_i, μ(b | s) ≥ Π_i ε_i / A for every b. (A3)
Identifiability: the delivery rule is detected, and G B has the same null space on per-pair rewards
as G restricted to pair indicators. This holds for immediate delivery, and for delayed or windowed
delivery whenever each pair also appears outside the merged tail of an episode or in windows with
different neighbors. (A4) Termination: every policy reaches termination with probability one.

The references need (A2) for their importance ratios as well. (A3) is specific to our reward
recovery. It fails, for example, in fixed-length games where a pair only ever occurs in the last D
steps of every episode. There, only the sum of the tail rewards is identified, and V at the tail
states is not identified by any method from those data. Section 4 shows this on a relay instance.

### Theorem 1 (value consistency)

Let T̂V = F − W f + W(r̂ + Ĝ V) be the planning operator on the completed model. (a) T̂ is a
contraction in a weighted sup norm with modulus ρ̂ = max_x Σ_p W[x, p] Σ_{x'} Ĝ_p[x'] ≤ γ (1 − ê_min)
for γ < 1. Under (A4) with γ = 1, some power of T̂ contracts. Its unique fixed point is the solution
of the linear system above. (b) Under (A1)–(A4), as the number of episodes n → ∞, V̂ → V^π and
Q_p → Q^π(s, b_p) almost surely, at rate

‖V̂ − V^π‖_∞ ≤ (ε_r + ‖V^π‖_∞ ε_P) / (1 − ρ),   with ε_r, ε_P = O(√(log(S A^N / δ) / n_min)),

with probability 1 − δ, where n_min is the smallest visit count of a pair in the support of π. Its
expectation is at least n_steps · min_s d_μ(s) · Π_i ε_i / A.

Proof. (a) T̂ is affine with linear part WĜ. Its rows have nonnegative entries summing to
Σ_p π_p Σ_{x'} Ĝ_p[x'] = Σ_p π_p (1 − ê_p) γ ≤ γ (1 − ê_min), since Σ_p π_p ≤ 1. The bound is the
modulus. With γ = 1, (A4) makes the substochastic matrix WĜ transient on the visited states, so
(WĜ)^H has row sums below one for some H, and T̂^H contracts. Banach's theorem gives the unique
fixed point. (b) Under (A1), x is the joint state. Under (A2), every pair in π's support is visited
infinitely often, and once all are visited, Σ_p π_p = 1 at every state in the support, so f
cancels and T̂ is the Bellman operator of the empirical MDP. Under immediate delivery, r̂_p is a
sample mean. Under (A3), it is the least-squares solution of a fixed full-rank system with
i.i.d. per-step noise, and hence consistent at the same rate up to the conditioning of GB. Ĝ_p is
an empirical distribution scaled by γ. Hoeffding's inequality with a union bound over pairs gives
ε_r and ε_P. Subtracting the two Bellman equations,

V̂ − V^π = W(r̂ − r) + W(Ĝ − G)V^π + WĜ(V̂ − V^π),

and taking norms gives the bound. ∎

Dependence on N, ε, and delay. ρ does not depend on N, ε, or the delay. The sample term depends
on them only through n_min. It is at worst exponential in N through A^N joint actions and Π_i ε_i,
and it does not depend on the delay D except through (A3) and the conditioning of GB. A delay
merges at most D + 1 rewards per equation, and windows merge K. The noise variance per equation
grows at most linearly in D or K.

### Theorem 2 (credit consistency)

For any completion Q̃ and any step (s, a),

|φ̂_i − φ_i| ≤ 2 max_b |Q̃(s, b) − Q^π(s, b)|,   |κ̂_i − κ_i| ≤ 2 max_b |Q̃(s, b) − Q^π(s, b)|.

Hence under the conditions of Theorem 1, φ̂ → φ and κ̂ → κ at the rate of ‖Q_p − Q^π‖_∞. Once
every joint action at s is visited, the fallback has no effect. With deterministic dynamics and
rewards, the credits are exact after one visit per pair in the support.

Proof. v(C) − v̂(C) = E_b[(Q^π − Q̃)(s, (a_C, b_{−C}))] − (V^π − V̂)(s). The V terms cancel in each
marginal contribution v(C ∪ {i}) − v(C), and each expectation is bounded by the sup norm, so each
marginal contribution has error at most 2 max_b |Q̃ − Q^π|. The Shapley weights over C ⊆ N∖{i} sum
to one, which gives the φ bound. κ_i is a single marginal contribution. The closed form in Section 2
is exact: it is the enumeration of all 2^N coalitions of Q̃(s, ·), and the test suite checks it
against brute force. So there is no approximation error. With deterministic games, r̂_p and Ĝ_p
are exact after one visit, so Q_p = Q^π. ∎

### Theorem 3 (no ratio products)

Let ψ be any estimator of Q^π(s, a) that corrects a D-step return with the product of per-agent
importance ratios Π_{k<D} Π_i π_i / μ_i (per-decision importance sampling over agents and steps).
Then Var ψ ≥ c (Π_i (1 + χ²(π_i ‖ μ_i)))^D − c', which grows exponentially in N·D. The model-based
estimator uses no ratios. Its error is bounded by Theorem 1, which depends on D only through the
conditioning of the delivery map and not through any product. The effective horizon of reward
propagation is that of the linear solve, exact for any D.

Proof sketch. The second moment of a product of independent ratios is the product of their second
moments, E_μ[(π/μ)²] = 1 + χ²(π ‖ μ). Lower-bounding Var ψ by the variance of the correction term
times a nonzero return gives the first claim. For a greedy π_i and an ε-soft μ_i with A actions,
χ²(π_i ‖ μ_i) = 1/μ_i(a*) − 1 = ε(1 − 1/A) / (1 − ε(1 − 1/A)), so with N = 4, ε = 0.3, A = 5, and
D = 20 the factor is (1.316)^80 ≈ 3.5 × 10⁹. The second claim is Theorem 1. ∎

This is the property that explains the measured advantage at long delays. The cost is moved from
ratio variance to coverage: we need visits to joint actions, A^N per state. Section 4 reports where
that dominates (climb with 5 agents and 3 actions under episodic delivery).

### Theorem 4 (policy gradient)

Let π be decentralized and let c_i(s, a) be any of φ_i, κ_i, or v(C ∪ {i}) − v(C) for a fixed
C ⊆ N∖{i}. Then

E_{s~d^π, a~π}[∇_{θ_i} log π_i(a_i | o_i) c_i(s, a)] = E_{s~d^π, a~π}[∇_{θ_i} log π_i(a_i | o_i) A^π(s, a)] = ∇_{θ_i} J / (1 − γ)

(for γ < 1, with the usual unnormalized form for γ = 1 and proper policies).

Proof. Fix s and C ⊆ N∖{i}. v(C) does not depend on a_i, and E_{a_i}[∇ log π_i(a_i)] = 0, so
E[∇ log π_i(a_i) v(C)] = 0. For v(C ∪ {i}), write
E_a[∇ log π_i(a_i) E_{b}[Q(s, (a_{C∪i}, b_{−C−i}))]]. Since π is a product, a_{−i} and b_{−i} have
the same distribution and are independent of a_i. Replacing a_{C} by an independent draw changes
nothing, so this equals E_a[∇ log π_i(a_i) Q(s, a)] = E_a[∇ log π_i(a_i) A^π(s, a)], because the
baseline V^π(s) has zero mean against the score. Each marginal contribution has the same
expectation, and the Shapley weights sum to one. The last equality is the policy gradient theorem
for the stationary policy π on the joint state, which holds for reactive decentralized policies
because π(· | s) is a function of s. ∎

Bias of the learned estimator. With ĉ_i in place of c_i, the bias is E[∇ log π_i (ĉ_i − c_i)], bounded
by 2 ‖Q̃ − Q^π‖_∞ E‖∇ log π_i‖ (Theorem 2). Our control step uses the marginal advantage
Ā_i(x, a) = E_{b_{−i}} Q̃(x, (a, b_{−i})) − V(x), which is v({i}) on the model, the member of the
family above with C = ∅. So it is an unbiased gradient direction for the model's return, and its
bias for the true return is bounded by the model error.

## 4. Experiments

All numbers come from `experiments/compare.py`: eight public instances of `coop_lab`, 20,000
environment steps, three seeds of behavior data, and 256 probe windows of 8 steps per instance
(seed 0), measured at the final checkpoint, all on one core. References run at their default step
sizes, untuned (see `experiments/README.md`), which favors us wherever a default is badly matched.

**Final Shapley error** (relative, at 20,000 steps; geometric mean over three seeds; full tables
with intervals in `experiments/results/summary.md`). "Best reference" is the best of the 15
references on that instance, chosen after the fact.

| Instance | Model-based | No prior | Mean fallback | Best reference |
| --- | --- | --- | --- | --- |
| climb-penalty-delayed | 0.00035 | 0.00033 | 0.00087 | 0.82 (tar2) |
| coalition-complements | 0.00028 | 0.00028 | 0.00028 | 0.004 (tree_backup) |
| coalition-null-older | 0.15 | 0.15 | 0.15 | 6.4e-07 (difference_rewards) |
| grid-pairs | 0.0054 | 0.0054 | 0.0054 | 0.036 (tar2) |
| partial-tiger | 0.015 | 0.015 | 0.014 | 0.011 (difference_rewards) |
| random-small | 0.041 | 0.041 | 0.039 | 0.073 (shapley_critic) |
| relay-long | 0.21 | 0.34 | 0.23 | 0.92 (iac) |
| relay-short | 2.5e-29 | 2.5e-29 | 2.3e-29 | 1e-05 (vdn) |

**Counterfactual credit and values** at the same checkpoint:

| Instance | Model-based κ | Best reference κ | Model-based value | Best reference value |
| --- | --- | --- | --- | --- |
| climb-penalty-delayed | 0.00077 | 0.89 (tar2) | 0.0074 | 0.074 (tar2) |
| coalition-complements | 0.00033 | 0.0032 (tree_backup) | 0.017 | 0.075 (tree_backup) |
| coalition-null-older | 0.78 | 1.9e-06 (difference_rewards) | 0.047 | 0.1 (qmix) |
| grid-pairs | 0.0083 | 0.05 (tar2) | 0.045 | 0.12 (retrace) |
| partial-tiger | 0.022 | 0.013 (difference_rewards) | 0.024 | 0.029 (coma) |
| random-small | 0.049 | 0.082 (shapley_critic) | 0.13 | 0.26 (retrace_agent) |
| relay-long | 0.21 | 0.92 (iac) | 0.21 | 0.57 (tar2) |
| relay-short | 3.6e-29 | 1e-05 (vdn) | 1.5e-14 | 0.0011 (vdn) |

![Final Shapley error per instance](figures/shapley_final.svg)

What the numbers show:

- On the deterministic relay instance, credit is exact to round-off, as Theorem 2 predicts. On
  relay-long (long delay), every reference stays near the error of predicting zero, and the
  model-based learner reaches 0.21. That is the no-ratio property of Theorem 3, but it is far from
  exact. The tail rewards of fixed-length episodes are not identifiable (A3 fails), and the value
  error is 0.21 too.
- The additive reward prior matters only under delayed delivery: removing it raises the relay-long
  error from 0.21 to 0.34 and changes nothing elsewhere.
- The additive fallback for unvisited joint actions matters little at 20,000 steps on these
  instances, where most probe joint actions have been visited. In a 2,000-step run (one seed,
  `experiments/results/small.json`) it was worse than the plain state mean on five of eight
  instances (climb-penalty-delayed, both coalition instances, random-small, partial-tiger), better
  on two (relay-short: 7 × 10⁻⁷ against 0.072; relay-long: 0.26 against 0.39), and equal on
  grid-pairs. With few visits per state, the additive fit has too few points; we kept it because
  it wins at the budgets the task cares about, but it is a trade-off, not a free gain.
- Negative result: on coalition-null-older, difference rewards are essentially exact and our
  counterfactual error is 0.78. Our hypothesis, not yet tested: the instance has a null agent,
  and the per-pair corrections Δ fit reward noise that the fallback would have averaged away, so
  κ_i of the null agent picks up noise. A shrinkage of Δ toward 0 for rarely visited pairs is the
  obvious next experiment.
- On partial-tiger the model-based learner is within the seed interval of the best reference but
  not better. Merged observation rows make the model's "state" a mixture, which Theorem 1 does not
  cover.

Cost: one 20,000-step run takes 1.1 CPU seconds for the model-based learner (training plus four
checkpoints of queries), against 0.4 to 1.4 seconds for the references. The whole comparison
(432 runs) took 5 minutes 39 seconds on one core.

On the verifier's private cases (one core, no judges), the learner passes all 12 consistency and
stability cases and every contract check. It is weakest at the hardest climb level (episodic
delivery, high penalty), where its credit error exceeds that of predicting zero.

## 5. Limitations

- Coverage, not variance, is the bottleneck. With many agents and actions, most probe joint
  actions were never visited at their state, and credit relies on the additive fallback. On
  strongly non-additive games such as climb, this can be worse than predicting zero credit.
- No generalization across states. Aliased features merge states; the learner then estimates the
  credit of the merged state, which is biased by the mixture.
- Reward identifiability. Delayed delivery in fixed-length games leaves the split of tail rewards
  unidentified (assumption A3). Credit is still identified there in our tests, but values are not.
- Memory grows with the number of distinct (state, joint action) pairs seen.

## Reproduction

See `experiments/README.md`.
