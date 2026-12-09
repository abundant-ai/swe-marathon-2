# experiments

Everything behind the numbers in `/app/REPORT.md`.  Each reported result is one
`python -m runner run` invocation whose `--out` log is stored under `logs/` and
listed in `results.json`; `LOG.md` is the running record of the work, including
the experiments that failed.

## Layout

| path | what it is |
| --- | --- |
| `baseline/` | the reference learner: the published stream AC(λ) / stream Q(λ) recipe, holding the last observation through a dropout |
| `run_experiment.py` | run one conditions matrix (`--tag`, `--tasks`, `--regimes`, `--seeds`) |
| `run_final.py` | run the whole results table of the report, streamer and baseline |
| `sweep.py` | run a hyperparameter sweep against patched copies of `streamer` |
| `summarise.py` | mean and standard error per configuration, from the logs |
| `trajectory.py` | the episode-return trajectory stored inside one log |
| `inventory.py` | the state inventory of a learner for one task shape |
| `build_results.py` | turn a manifest of logs into `results.json` |
| `logs/` | every log written by the runner, named `<tag>_<learner>_<task>_<regime>_<condition>_<seed>.json` |
| `manifest_r4.txt` | the list of `streamer` logs behind §2 of the report: tag `r3` on the continuous tasks, `r4` on the two MinAtar tasks |
| `manifest_final.txt`, `results_gamma099.json` | the logs and results table of the previous configuration (discount 0.99 everywhere, no response to a change), which §3.1 to §3.6 of the report use. `results_gamma099.json` lists that configuration's `streamer` runs only; the `baseline` runs are in `results.json` |
| `sweep_index_r3.json`, `sweep_index_r4.json` | which configuration each `r3abl_*` (§3.7) and `r4abl_*` (§3.9) log prefix stands for |
| `pool/` | runs on other continuous tasks of the pool, with their own README (§3.5, §3.7, §3.8) |

## Reproducing the results table

```sh
cd /app
C="InvertedPendulum InvertedDoublePendulum Hopper"; D="Breakout SpaceInvaders"
python experiments/run_final.py --tag r3 --tasks $C --jobs 30 --steps 200000 --learners streamer
python experiments/run_experiment.py --tag r3 --learner streamer --regimes change \
    --tasks $C --seeds 3 4 5 --conditions 10 11 12 --jobs 30
python experiments/run_final.py --tag r4 --tasks $D --jobs 30 --steps 200000 --learners streamer
python experiments/run_experiment.py --tag r4 --learner streamer --regimes change \
    --tasks $D --seeds 3 4 5 --conditions 10 11 12 --jobs 30
python experiments/run_final.py --tag final --jobs 30 --steps 200000 --learners baseline
python experiments/summarise.py --tag r4
```

`results.json` holds the 75 `r3` and `r4` logs of `streamer` and the 60 `final` logs of
`baseline`. `build_results.py` builds such a file from manifests of plain
`.json` logs.

The three hard conditions use presentation seeds 7, 8 and 9 with run seeds 0, 1
and 2, so each cell averages three different draws of the interface as well as
three task seeds.  A clean run passes no `--presentation-seed`.

## Reproducing a sweep

```sh
cd /app
python experiments/sweep.py --tag v4 --jobs 16 --steps 200000 \
    --tasks Hopper --seeds 0 1 \
    --configs "STEP_SIZE_MODE=0,LEARNING_RATE_VALUE=0.01,OUTPUT_GAIN_VALUE=100"
```

`--configs` takes one comma-separated `CONSTANT=value` group per configuration.
Each group is copied into `/tmp/streamer-sweeps/<digest>`, its `config.py` is
patched textually, and the copy is run as `--learner <digest>`.  The delivered
`/app/streamer` is never modified.  `index.json` in that directory maps each
digest back to the configuration it stands for.

Note: the very first version of `sweep.py` did not do this correctly - the
copied modules still imported `streamer.config`, so every configuration ran the
delivered one.  The package now uses relative imports and
`sweep.py` writes `index.json`; `python -c "import sweep_<digest>.config"` with
`PYTHONPATH=/tmp/streamer-sweeps` shows the patched values.

## Timing

A 200,000-step run takes roughly 2-5 minutes on one core: about 25-35 seconds of
compilation for the three exported programs plus 0.6-0.9 ms per environment
step.  Runs are launched as separate processes, so a wave of 16-22 finishes in
about 5-15 minutes depending on the task.

## Note on this copy

The run logs under `logs/` and `runs/` are stored gzip-compressed (`.gz`) to keep
the repository small, and the `log` paths in `results.json` and
`results_gamma099.json` carry the `.gz` suffix. Decompress them before running a
script that reads the plain `.json` or `.txt` files.
