# Reproducing the paper

All commands run from /app with PYTHONPATH=/app. Each writes CSVs to experiments/results/ and figures to
report/figures/.

| Paper result | Command | Seeds | Time |
| --- | --- | --- | --- |
| Table 1 (excess error, all families × feature kinds) | `python experiments/run_grid.py --config experiments/configs/grid.json` | 10 | 3 h |
| Figure 2 (counterexamples, weight norms) | `python experiments/run_counterexamples.py` | 10 | 20 min |
| Figure 3 (degradation with delay, ε, noise, aliasing) | `python experiments/run_sweeps.py --config experiments/configs/sweeps.json` | 10 | 2 h |
| Figure 4 (control) | `python experiments/run_control.py` | 10 | 1 h |
| Table 2 (ablations: λ = 0, no ridge, Retrace traces) | `python experiments/run_ablations.py` | 10 | 1 h |
| Table 3 (reference tuning) | `python experiments/tune_references.py` | 3 per config | 4 h |

Reference tuning: for every reference and every family we searched α ∈ {0.01, 0.03, 0.1, 0.3} and
λ ∈ {0, 0.5, 0.9, 0.99} (β = α for GQ), the same grid size we used for our η_0 and λ, and kept the
best area under the excess-error curve per family. All tables report means with 95% bootstrap confidence
intervals over 10 seeds.
