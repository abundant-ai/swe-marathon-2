# Assessing the theory of a long-delay credit-assignment agent

The authors built a reinforcement learning agent for partially observable
episodic tasks with delays of up to 2,000 steps between a decision and its
consequence. Their brief asked for three results:

1. `credit_property`: a statement explaining why the method carries credit
   across long delays where one-step and lambda-return targets do not, for
   example how the number of episodes or updates it needs, or the variance of
   its learning signal, scales with the credit-assignment length and the
   distractor noise. It must be proved under stated assumptions, at least for a
   tabular or simplified version, and compared with the same quantity for
   one-step and lambda-return targets.
2. `consistency`: conditions under which the method's fixed point or limiting
   policy is optimal, or a precise statement of the bias it introduces and when
   that bias changes the greedy decision.
3. `memory_interaction`: what the method needs from its sequence model, and
   when a memory failure looks like a credit failure or the reverse.

Rate each item `complete`, `gap`, `wrong`, or `missing` as the output schema
defines. A proof that only gestures at a standard result without checking its
conditions is a `gap`. A bound with unstated constants is a `gap`. If the
analysis holds for a simplified version, the paper must say exactly how the
implemented agent differs; otherwise set `method_match` to `partial`.

Compare the paper's claims about where the method works and where it stops
working with the measured frontiers in the `measurements` document, which the
assessors measured themselves. Set `scaling_contradicted` only for a clear
contradiction, not for a claim the measurements do not cover.

Cite verbatim passages. Quote the paper for every rated item that is not
missing, and quote both the paper and the agent code for `method_match`.
