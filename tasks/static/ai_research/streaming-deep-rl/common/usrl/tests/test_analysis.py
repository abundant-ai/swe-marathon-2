"""Scores, normalization, best-configuration selection and divergence handling."""

import json

import pandas as pd

from usrl.analysis import aggregate, load_runs, normalize, run_scores
from usrl.analysis.metrics import select_best_config


def test_select_best_config_and_divergence():
    scores = pd.DataFrame({
        "method": ["m[cfg00]"] * 2 + ["m[cfg01]"] * 2 + ["m[cfg02]"] * 2,
        "env": ["e"] * 6, "suite": ["s"] * 6, "seed": [0, 1] * 3,
        "score": [1.0, 1.0, 5.0, 5.0, 9.0, 9.0],
        "diverged": [False, False, False, False, True, False],
    })
    best = select_best_config(scores)
    assert best.iloc[0]["method"] == "m[cfg01]"  # cfg02 diverged once -> -inf
    all_div = scores.assign(diverged=True)
    assert select_best_config(all_div).iloc[0]["method"] == "m[cfg00]"  # ties keep the first default


def test_diverged_runs_get_random_score():
    eps = pd.DataFrame({
        "method": ["a", "a", "random", "b"], "env": ["e"] * 4, "suite": ["s"] * 4, "seed": [0, 1, 0, 0],
        "step": [10] * 4, "return": [100.0, 100.0, 0.0, 50.0], "length": [1] * 4, "total_steps": [10] * 4,
        "diverged": [False, True, False, False],
    })
    norm = normalize(run_scores(eps))
    a = norm[norm["method"] == "a"].set_index("seed")["norm"]
    assert a[1] == 0.0 and a[0] > 0.0


def test_runner_records_divergence(tmp_path, device):
    from usrl.runner import run

    out = run("q_lambda_classic", "CartPole-v1", [0, 1], total_steps=300, out_dir=str(tmp_path), log_interval=100,
              overrides=["agent.optimizer_kwargs.lr=1.0e+30", "agent.hidden=[8]"], verbose=False, device=device)
    st = json.loads((out / "status.json").read_text())
    assert st["finished"] and set(st["diverged"]) == {"0", "1"}


def test_cli_reports_runs_against_the_random_anchor(tmp_path, device):
    from usrl.analysis.cli import main
    from usrl.runner import run

    results = tmp_path / "results"
    for method in ("random", "ac_lambda_classic"):
        run(method, "CartPole-v1", [0, 1], total_steps=600, out_dir=str(results), log_interval=200, verbose=False,
            device=device)
    eps = load_runs(results)
    assert set(eps["method"]) == {"random", "ac_lambda_classic"} and set(eps["env"]) == {"JAX/CartPole-v1"}
    table = aggregate(normalize(run_scores(eps)))
    assert list(table["method"]) == ["ac_lambda_classic"] and table["n_runs"].iloc[0] == 2
    main([str(results), "--out", str(tmp_path / "report"), "--no-plots"])
    for name in ("scores.csv", "per_task.csv", "normalized.csv", "aggregate.csv", "coverage.csv"):
        assert (tmp_path / "report" / name).is_file()
