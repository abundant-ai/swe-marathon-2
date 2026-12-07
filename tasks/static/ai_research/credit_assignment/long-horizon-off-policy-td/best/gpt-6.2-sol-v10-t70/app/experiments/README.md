# Reproduce the experiments

Run from `/app` (or a copy with the deliverable directories and the unchanged
`credit_lab` available). The Python scripts require NumPy and SciPy; the tests
also use pytest. Set BLAS/OMP to one thread per process **in the harness**. Do
not set anything to configure the learner; the factory has a fixed algorithm.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m pytest td_learner
python -m experiments.profile --affine
python -m experiments.verify_replay --extended
python -m experiments.run --jobs 4 --compiled --skip-existing
python -m experiments.run --refresh-ebd
python -m experiments.population
python -m experiments.render
```

`--affine` is Linux-specific; omit it on systems without CPU affinity. The
full comparison can take many minutes, especially without `--compiled`.
`--jobs` is across instances; set it at most to the number of cores you want
to use. You can run a subset via `--only public`, `--only
stress axes matrix control`, or case names such as `--only baird umbrella50`.
Use `--out /tmp/ebd-smoke --cap 8000 --promote 1 --only key50` for a shorter
pipeline check; smoke settings are not the paper's experiments. For a fresh
full rerun use an empty `--out` directory (omit `--skip-existing`); pass the
same directory as `--runs` when rendering. `--refresh-ebd` replays only EBD
and its ablations against saved reference runs; it is not needed when running
the final source from scratch.

For a fresh rerun with the engines used in the archived data, run the native
cases first, then fill in the rest with the compiled option:

```sh
python -m experiments.run --out /tmp/ebd-runs --jobs 4 \
  --only key50 umbrella50 chain60 random200 two-state two-state-rare
python -m experiments.run --out /tmp/ebd-runs --jobs 4 --compiled --skip-existing
python -m experiments.render --runs /tmp/ebd-runs
```

`suite.py` defines every instance, budget, split and grid. Reference screen
and full selection use data seed 101; comparison seeds are 11, 23, 37. At each
stage the reference methods are constructed by `credit_lab.references.reference`.
For runtime, the optional `--compiled` executor advances the library's eight
online methods using a C99 replay of the same per-step equations
(`reference_replay.c`), updating the same statistic and weight arrays. It uses
the original NumPy LSTD solve and the original target-network learner. It
requires `cc` and builds only in a temporary directory. Omit `--compiled`
to rerun with entirely native Python updates and no compiler. The parity
script compares weights and internal buffers for 468 paired updates, and with
`--extended` checks complete 10k-step checkpoint curves and divergence flags
on four instances. Reordering floating-point sums can still affect marginal
ties and ill-conditioned solves; the engine is recorded per case. The code
under `td_learner` and its pytest tests do not import this executor.

Selection uses the mean of the 20 errors for
task evaluation, worst of the last five for counterexamples, and final scaled
greedy return for control. Defaults are tried with the same selection process
as the grid. Only nondiverging screen configurations are promoted. Two go to
full selection per reference, plus the two designated off-policy LSTD traces
for the randomized counterexample test when eligible. Reference tuning does
not use the comparison seeds. `run.py` mirrors the
batch/mark/divergence protocol and adds weight-norm logging. Final checkpoints
often overshoot the nominal budget because the last batch is not cut short.

Artifacts:

- `runs/<case>.json.gz`: raw selection screens, promoted trials, held-out
  curves, divergence flags, after-update peak Euclidean weight norms, seed
  and instance metadata, and selected settings. Read using Python's `gzip`
  and `json` modules. A null metric represents a failed seed at or before
  that checkpoint; those seeds are not discarded when comparing means.
- `results/selection.tsv`: one row per selected reference, its zero-based
  candidate index in `suite.grid` (0 is the library default), full-budget
  selection score, or ineligibility reason. For control the selection score
  is the negative scaled return with a tiny mean-curve tie break.
- `results/methods.tsv.gz`: held-out mean score and standard error, final mean,
  largest Euclidean weight norm across test seeds, and failures, for every
  selected method and ablation. Score = mean checkpoint excess in evaluation
  and scaled final return in control. The peak includes the update that
  triggered the divergence check if one occurred.
- `results/cases.tsv`: primary comparator, mean scores, worst **observed**
  last-five excess and goal check. On counterexamples the check uses the
  reference's worst-seed error **separately at each checkpoint**. For 200k
  one-hot evaluation it checks <.01 over all seeds and the last five. For
  control it checks the .01-to-optimal/reference criterion (tie/return signs
  are reported separately).
- `results/population.tsv`: exact-table limiting EBD prediction diagnostic.
  It computes the visit-weighted observation model independently of training,
  projects its values, and records normalized best-fit error, aggregation
  defect, limiting excess, and maximum discounted target mass entering pairs
  with zero logged occupancy. Centuries of learning are **not** simulated.
- `../report/figures/*.svg`: checkpoint means with ±1 standard error shading.
  The evaluation plots floor the vertical scale at `1e-5`; use the raw files
  or the tables for values below that. Divergent-seed curves are not plotted
  as successful averages. The figure generator has no plotting dependencies.

Planner lemmas (optional): `cd /app/formal && lake build`.
