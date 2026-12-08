# Experiments

Every command runs from `/app` with `PYTHONPATH=/app` (the image sets it) on one CPU core; set
`OPENBLAS_NUM_THREADS=1` to match the timings. No command uses the GPU. Results go to `experiments/results/`,
figures to `report/figures/`.

| Command | What it does | Compute (one core) |
| --- | --- | --- |
| `python -m rule_discovery.meta_train --generations 15 --pool 16 --out /tmp/quick.npz --log /tmp/quick.json` | Short meta-training run that exercises the whole pipeline. The log has `validation_meta_loss` every 5 generations and at the end. They are noisy: my run gave −0.23, −0.43, −0.38, −0.25 (lower is better), so this run checks the pipeline, not the learning. | 4 minutes |
| `python -m rule_discovery.meta_train --log experiments/results/meta_train_log.json --snapshots 0,5,15 --snapshot-dir experiments/results/snapshots` | The meta-training run that produced `rule_discovery/params.npz` (seed 0, 40 generations). Deterministic: I reran it and got bit-identical parameters. Validation loss went from −0.28 after generation 0 to −0.45 at the end, not monotonically. | 13–15 minutes |
| `python -m rule_discovery.distill` | Fits the closed forms to the learned trace and writes `rule_discovery/distilled.json`. | 30 seconds |
| `python -m rule_discovery.search` | Searches small acyclic MDPs for expansion cases and writes `rule_discovery/safety/counterexamples.json`. | 2 minutes |
| `python experiments/safety_table.py` | Exact fixed-point residuals, sup-norm moduli, and control ratios of the three rules and two references. Writes `results/safety.json`. | 5 seconds |
| `python experiments/compare.py` | Error areas of the three rules and seven tuned references on five training-family instances and two self-built families (`experiments/heldout.py`), 3 seeds. Writes `results/compare.json` and `report/figures/areas.svg`. | see `results/compare.log` |
| `python experiments/meta_compute.py` | Validation score of the initial network and of the parameters after 5, 15 and 40 generations (needs the snapshots of the run above). Writes `results/meta_compute.json`. | 40 seconds |
| `python -m pytest -q rule_discovery/tests` | Unit tests of the three rules and the safety files. | 1 second |

The training pool, the validation pool, the instance parameters and all seeds are fixed in the scripts.
