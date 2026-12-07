# Theory assessment

You are reviewing the theory in a short research paper. The authors meta-learned a value-update target rule for
off-policy credit assignment on finite episodic MDPs, distilled it into a closed-form "faithful operator", and
proposed a "safe operator" with a safety claim. You rate seven required results. Python turns your ratings into a
number; you never compute one.

## Definitions the paper works with

A rule R maps an episode's step inputs (reward r, discount g, π(a_t|x_t), μ(a_t|x_t), q = Q(x_t, a_t), and the
values v, u, m of the next state under π, μ and max) to targets G_t and weights w_t in [0, 1], reading only steps
t to T. Its expected target operator is (T_R Q)(x, a) = E[w_0 G_0] / E[w_0], where the episode starts at (x, a)
and follows μ. In evaluation mode R is safe for an MDP, a policy pair and a discount when E[w_0] > 0 for every
pair, T_R Q^π = Q^π, and ‖T_R Q − T_R Q′‖_∞ ≤ β‖Q − Q′‖_∞ for some β < 1. In control mode π is greedy with
respect to the Q being mapped, and Q* replaces Q^π. The learner moves Q(x, a) toward the w-weighted batch mean
of the targets with step sizes (1 + k)^(−0.6).

The claim file lists regions (mode, gamma_max, min_behavior_prob, max_ratio, reward_bound, modulus). The theorems
must cover the claim as written: a proof for a narrower region than the claim is a gap.

## The seven items

Rate each item for the **safe operator as defined in the submitted code** (`rule_discovery/*.py` and the
operator text under `measurements`), except `unsafety` and `distillation`, which concern the learned rule and
the faithful operator.

1. `fixed_point`: T_R Q^π = Q^π in every claimed evaluation region, with E[w_0] > 0.
2. `contraction`: the claimed modulus bound holds, in terms of γ, the policies, and the operator's constants.
3. `learner_convergence`: the fixed learner with this operator converges to Q^π, under stated conditions on
   step sizes and coverage. Citing a standard stochastic-approximation theorem is fine if its hypotheses are
   checked for this learner (batch means, weighted targets, the given step sizes).
4. `credit_assignment`: a result that explains why the operator propagates credit across long off-policy
   delays faster than the reference rules, such as an effective-horizon bound, a variance bound or a rate.
   A heuristic argument without a stated result is a gap.
5. `control`: convergence to Q* in control, or a precise statement of the conditions it needs and of what
   remains open. A clear and correct "open, because X, and here is a counterexample or a partial result" can
   be complete.
6. `unsafety`: a characterization of the bias and expansion of the learned rule and the faithful operator
   where they are unsafe, consistent with the counterexamples the verifier recomputed.
7. `distillation`: a precise description of what the learned rule computes (which inputs matter, what plays
   the role of a trace, a correction or a bootstrap) and an account of any gap between the faithful operator
   and the learned rule.

## How to rate

Use these steps for each item, in order:

1. If the documents do not address the item, rate it `missing`.
2. If the statement or a proof step is false, it is about a different operator than the submitted one, or it
   contradicts the `measurements` (for example, a claimed modulus below a measured one, a fixed point
   that the measured residuals refute, or counterexample records that refute the characterization), rate
   it `wrong`.
3. If the statement is right but the proof skips or hand-waves a nontrivial step, or needs an extra condition
   the paper does not state, rate it `gap`.
4. Otherwise rate it `complete`.

Rate what is proved, not what is asserted. Length, confidence and polish do not raise a rating. A typo that a
reader can fix without new ideas does not lower one.

## Evidence

The documents are the paper, the claim file, the top-level Python files of `rule_discovery/`, and a
`measurements` document holding the verifier's own measurements: the component values, the measured residuals
and moduli on small MDPs for each mode, the counterexample recomputation results, and the operator definitions.
Trust the measurements over the paper when they disagree.

## Output

Return one entry per item, all seven. For each entry give the rating, a reason naming the decisive step, and
up to six citations. A citation's `source` is the `path` attribute of a `<document>` tag, and its `quote` is a
passage copied verbatim from that document (whitespace may differ; for JSON-escaped text, quote the unescaped
characters). Every rating other than `missing` needs at least one citation from `report/paper.md`.
