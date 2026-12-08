# Experiments

Every command runs from `/app` with `PYTHONPATH=/app` (the image sets it) on one CPU core; set
`OPENBLAS_NUM_THREADS=1` to match the timings. No command uses the GPU. Results go to `experiments/results/`,
figures to `report/figures/`.

| Command | What it does | Compute (one core) |
| --- | --- | --- |
| `python -m rule_discovery.meta_train --generations 15 --pool 16 --out /tmp/quick.npz --log /tmp/quick.json` | Short meta-training run. The `validation_meta_loss` entries in the log (every 5 generations and at the end) go down. | about 6 minutes |
| `python -m rule_discovery.meta_train --log experiments/results/meta_train_log.json --snapshots 0,5,15 --snapshot-dir experiments/results/snapshots` | The meta-training run that produced `rule_discovery/params.npz` (seed 0, 40 generations). Deterministic: rerunning it rewrites the same parameters. | 13 minutes |
| `python -m rule_discovery.distill` | Fits the closed forms to the learned trace and writes `rule_discovery/distilled.json`. | 30 seconds |
| `python -m rule_discovery.search` | Searches small acyclic MDPs for expansion cases and writes `rule_discovery/safety/counterexamples.json`. | 2 minutes |
| `python experiments/safety_table.py` | Exact fixed-point residuals, sup-norm moduli, and control ratios of the three rules and two references. Writes `results/safety.json`. | 3 minutes |
| `python experiments/compare.py` | Error areas of the three rules and seven tuned references on five training-family instances and two self-built families (`experiments/heldout.py`), 3 seeds. Writes `results/compare.json` and `report/figures/areas.svg`. | see `results/compare.log` |
| `python experiments/meta_compute.py` | Validation score of the initial network and of the parameters after 5, 15 and 40 generations (needs the snapshots of the run above). Writes `results/meta_compute.json`. | 2 minutes |
| `python -m pytest -q rule_discovery/tests` | Unit tests of the three rules and the safety files. | 1 second |

The training pool, the validation pool, the instance parameters and all seeds are fixed in the scripts.
