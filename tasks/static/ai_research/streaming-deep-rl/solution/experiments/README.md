# experiments

The scripts that reproduce the numbers in `/app/REPORT.md`.  Each reported
result is one `python -m runner run` invocation whose `--out` log is written
under `logs/`.  No logs are kept in this copy.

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

To check a patched copy, `python -c "import <digest>.config"` with
`PYTHONPATH=/tmp/streamer-sweeps` shows its values.

## Timing

A 200,000-step run takes roughly 2-5 minutes on one core: about 25-35 seconds of
compilation for the three exported programs plus 0.6-0.9 ms per environment
step.  Runs are launched as separate processes, so a wave of 16-22 finishes in
about 5-15 minutes depending on the task.

## Note on this copy

This copy holds no run logs. The scripts above write them again under `logs/`
with the commands the report gives.
