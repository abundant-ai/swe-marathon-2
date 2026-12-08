# Experiments

Every command runs from `/app` with `PYTHONPATH=/app` (set in the image). Results are written as JSON under `experiments/results/`; `figures.py` turns them into the figures under `report/figures/`.

| Result in the paper | Command | Time measured here |
| --- | --- | --- |
| Table 1, Figure 1: tabular comparison | `python experiments/tabular.py --steps 60000 --seeds 0 1 2` | 13.6 min wall clock, 6.8 min of CPU time, on one CPU core shared with another job |
| Table 2: exact contraction ratios | `python experiments/safety_check.py --mdps 20` | 2.5 min wall clock, 1.2 min of CPU time, on the same shared core |
| Table 3: deep smoke runs | `python experiments/deep_smoke.py --steps 20000 --seeds 0 1` | 3 to 9.5 min per operator run, compilation included, on one shared CPU core (465–561 s for the last four runs). The script was interrupted twice by container restarts; it keeps finished runs and resumes, so there is no single wall time |
| Figures | `python experiments/figures.py` | seconds |
| Not run: full deep comparison | `python experiments/deep_smoke.py --steps 2000000 --seeds 0 1 2 3 4 5 6 7` | estimated 0.5 GPU-minutes per seed per million steps on the A100, from a FLOP count; about 2.5 GPU-hours for 3 instances × 4 operators × 8 seeds. Not measured |

The tabular grid covers Retrace(λ) and RBIS(λ) for λ ∈ {0.8, 0.9, 0.95, 1.0}, Tree-backup(0.95), and the budgeted trace with its one configuration (λ = 1, B = 2). All operators share seeds 0–2 and the learner's fixed settings. The references get four λ values each and the budgeted trace one; the choice of B = 2 came from the earlier comparison in `dev/PROGRESS.md`, on different instances.
