# Reproducing observable-model resolvent experiments

From `/app`, with the project's NumPy, SciPy and pytest installed:

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m pytest td_learner --junitxml=/tmp/td-learner.xml
python -m experiments.check > experiments/results/benchmark.json
python -m experiments.population > experiments/results/population.json
python -m experiments.control_audit > experiments/results/control_audit.json
python -m experiments.reproduce_defaults > experiments/results/public_defaults.csv
python -m experiments.run --jobs 4 --skip-existing
python -m experiments.summarize
```

Use `taskset -c <one allowed CPU>` before `python -m experiments.check` to pin the benchmark; the published run used CPU 0. BLAS is single threaded; `--jobs` controls independent experiment processes, not threads inside a learner. The full grid is substantially slower than a learner update or the unit tests. Use `--match baird,rnd7,key_tile` and optionally `--mode evaluation` for a subset, and `--out /tmp/omr-rerun` to keep the supplied records intact. Run without `--skip-existing` to recompute a case. Scripts require no optional plotting libraries, and no experiment code runs in `td_learner`.

## Protocol and tuning

`cases.py` defines the complete predeclared instance matrix, including every `public_instances()` case, four feature types across the four task families, a roughly 30,000-pair tabular case, one-factor sweeps around `key_rand` and `key_alias`, extra randomized divergence cases, a censored task, a hidden-mixture task that a memoryless model cannot separate, and instances whose observations carry an exogenous chain (`*_exo*`), including a sweep of its size around the public aliased key-door (8, 32 and 64 chain states). Seeds in that file are instance construction seeds, not rollout seeds.

`run.py:candidates` is the full search space. Each reference gets its library default and 2–5 additional combinations of step sizes/λ (relationship to feature norms is explicit), or the prescribed 0.5 vs 0.9 LSTD comparison on fresh random counterexamples. TDC is GQ at λ=0 and is included in that method's search. LSTD is not run when its library constructor does not support the dimension (>4096). Target-network settings also vary freeze interval, regression steps and ridge; GQ varies both step sizes; LSTD varies λ, clipping and ridge. Emphatic's unbounded `max_followon` is preserved as the string `"inf"` in strict JSON; pass `float("inf")` to the reference to reconstruct it.

1. Short screen: seed 101, `min(20000, max(8000, budget // 5))` environment steps, 20 checkpoints. Default columns reproduce the public references at this budget independently of which configuration wins.
2. Full-budget selection: seed 313, top two screen candidates per method, ties in grid order; compare both specified LSTD settings on random counterexamples regardless of screen rank. Objective is mean checkpoint excess error (ordinary evaluation), maximum of last five (counterexamples), or negative scaled final return (control). A divergent run never wins against a nondivergent candidate. Pick the setting per method and a single overall reference via the same objective; for randomized counterexamples only LSTD is eligible as that overall reference.
3. Full-budget test: seeds 11, 29, and 71, separately restarted, with the selected fixed configuration of each reference and the single frozen OMR configuration. A failed seed disqualifies a claimed speed gain. On stability cases compare all 15 of our seed/checkpoint pairs to twice the reference's per-checkpoint worst over held-out seeds plus 0.001. `--seeds` and `--finalists` are available for exploratory reruns, not used to adjust held-out comparisons. Standard errors are sample SD / √3 for three seed-level observations. There is no inference treating 20 checkpoints as independent.

`Protocol` uses the sample generator, exact truth, checkpoint schedule and divergence check of `credit_lab.runner.run`. It caches compact fixed-policy trajectories for evaluation, with the same randomness and no data caching in the learner; it generates new batches under each candidate's evolving greedy policy for control. It records peak Euclidean norm of `theta` in addition to the runner's metrics. `experiments.check` checks exact equality of checkpoint step indices and metrics against `runner.run` on evaluation and control cases with each of a reference and OMR.

## Records and figures

- `results/{evaluation,control}-CASE.json.gz`: strict JSON with all screen scores (including the default), finalist selection scores, chosen setting, selected overall reference, and all the individual held-out learning curves including actual step counts, failure reasons and peak norms. To examine a record, e.g. `python -m gzip -d -c experiments/results/evaluation-baird.json.gz`. A null selection score denotes failure; a failed run records only completed checkpoints. `benchmark.json` has raw CPU timings and resource measurements.
- `results/selection.csv` selects the zero-based index into `run.py:candidates(case, reference)` (same order as `screen` in the archive); `e:` and `c:` denote evaluation and control. It gives the default screen and selected full-budget objective scores; exact kwargs also appear in `settings` in each archive. `results/summary.md` has headline tables used in the paper. The SVGs in `../report/figures` include all successful held-out curves; a failure is preserved in the data and not imputed as a finite plotted value.
- `results/population.json` uses the exact tables only as an independent audit: it computes the weighted projection of the limiting aggregate teacher, the spectral-norm alias constant and the additive terms on informative small cases. These values are not used for training or selection.
- `results/control_audit.json` counts wait-only greedy decisions on the public tile key-door, comparing the learned model teacher to the externally used linear predictor on the identical held-out data.
- `results/public_defaults.csv` independently reproduces the nine default references and OMR on all 15 public instances via direct `runner.run` at 8,000 steps and seed 101. This is a smoke comparison, independent of the tuned held-out results.
- `raw_rewards` removes reward stratification, pooling and shrinkage while retaining the same edges, donors, planner and fit. `one_backup` replaces the resolvent with one warm sweep per batch (plus the same final action-label backup). `projected_feedback` instead bootstraps directly from the linear predictor and fits after each single action backup; its model estimates and fit are unchanged. `no_set_aside` turns off step 1a on the exogenous instances, so the model is built over full packets; the readout is unchanged. Ablations use the same evaluation data and budgets as OMR.
