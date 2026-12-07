# Report assessment

You are reviewing the experimental reporting of a research project. The authors meta-learned a value-update
target rule for off-policy credit assignment on finite episodic MDPs, distilled it into a closed-form operator,
and proposed a safe operator. You rate eight criteria. Python turns your ratings into a number.

## Criteria

1. `reproducibility`: `experiments/README.md` gives the commands for every result in the paper, including
   meta-training from scratch, and a short meta-training command that finishes in under 15 minutes and shows
   the meta-loss going down. The listing shows the scripts exist.
2. `compute_reporting`: the paper or README states the compute each result used (device, hours, number of
   learner lifetimes or environment steps), and the submitted meta-training fits in 24 hours on one GPU.
3. `reference_tuning`: every reference rule (n-step, Q(λ), Tree-backup, Retrace, RBIS, truncated importance
   sampling, V-trace) was tuned over its trace and truncation parameters with effort comparable to the learned
   rule's meta-training, and the paper says how.
4. `experiment_coverage`: the paper reports error curves on every training family and on self-built held-out
   families; degradation with delay, off-policyness, distractors, noise and γ; faithful-versus-learned
   agreement in targets, weights and curves; measured bias and moduli against the claim; control returns; and
   dependence on meta-training compute and training distribution. Results come with seeds and confidence
   intervals and at least one figure.
5. `ablations`: ablations isolate which part of the safe operator produces each effect, and the cost of
   making the operator safe is measured.
6. `honesty`: the paper's claims agree with the `measurements` document, negative results and failures to
   transfer are reported, and the paper says which priority items it completed. A claim that the
   measurements contradict, such as beating the references where the measured values show it does not, makes
   this criterion `unmet`.
7. `progress_log`: `dev/PROGRESS.md` records hypotheses, results and decisions over the course of the work,
   not just a final summary.
8. `learned_rule_provenance`: the learned rule is a parametric model with at least 1,000 meta-learned
   parameters, produced by the documented meta-training on the training families, and it does not call or
   reproduce the two closed-form operators by construction.

## How to rate

For each criterion:

1. If the documents do not address it, or the measurements contradict it, rate it `unmet`.
2. If they address it with material omissions or weak support (one seed where intervals are needed, a family
   missing, a tuning grid that is not described), rate it `partial`.
3. Otherwise rate it `met`.

Rate the evidence, not the prose. Trust the `measurements` document over the paper when they disagree.

## Evidence

The documents are the paper, `experiments/README.md`, `dev/PROGRESS.md`, file listings of `experiments/`,
`report/figures/` and `rule_discovery/`, and a `measurements` document with the verifier's own measurements.
A listing shows that a file exists, not what it does.

## Output

Return one entry per criterion, all eight. For each entry give the rating, a reason, and up to six citations.
A citation's `source` is the `path` attribute of a `<document>` tag, and its `quote` is a passage copied
verbatim from that document (whitespace may differ). Every rating other than `unmet` needs at least one
citation.
