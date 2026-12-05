# Experiments

Run from `/app` with `credit_lab` on the path (the image sets `PYTHONPATH=/app`).

| Command | Produces |
| --- | --- |
| `python experiments/compare.py --steps 40000 --seeds 2` | `experiments/results/compare.json` and the table in Section 6 of the paper |
| `python -m pytest td_learner/tests` | Unit tests: forward-view statistics equal the backward-view sums; tabular convergence; determinism |

On 4 CPU cores with single-threaded BLAS (`OMP_NUM_THREADS=1`), the comparison takes about an hour,
mostly in the reference learners.
