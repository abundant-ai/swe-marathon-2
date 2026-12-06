# Experiments behind REPORT.md

One command reproduces every number in the report (33 full-length runs):

```
bash experiments/run_all.sh
```

- `variants/baseline/`: the simplest learner, built first.
- `variants/no_traces/`, `no_bounded_step/`, `no_observation_norm/`,
  `no_reward_scale/`: the ablations, each the delivered learner with one
  mechanism switched off.
- `variants/long_traces/`: the delivered learner with λ = 0.95.
- `logs/<learner>.json.gz`: the runner's output for each learner, with every
  episode's end step and return.
- `summarise.py`: builds `results.json` and the report's tables from the logs.
- `results.json`: one entry per run.

All runs use seeds 0, 1 and 2 and 200,000 steps.
