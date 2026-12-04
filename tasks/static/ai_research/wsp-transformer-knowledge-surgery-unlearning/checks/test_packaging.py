"""Regression checks for task.toml 1.4, separate verifier, evaluser isolation, thin test.sh, and Oddish YAMLs."""

from __future__ import annotations

import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
REPO_ROOT = TASK.parents[3]


def test_task_toml_v14_separate_verifier_contract() -> None:
    raw = (TASK / "task.toml").read_text(encoding="utf-8")
    cfg = tomllib.loads(raw)
    assert cfg["schema_version"] == "1.4"
    assert cfg["artifacts"] == ["/app/wsp_surgery"]
    assert (
        cfg["task"]["name"]
        == "abundant/swe-m2_ai-research_wsp-transformer-knowledge-surgery-unlearning"
    )
    assert cfg["metadata"]["category"] == "ai_research"
    assert cfg["metadata"]["reward_type"] == "continuous"
    assert cfg["agent"]["network_mode"] == "no-network"
    assert cfg["agent"]["user"] == "dev"
    assert cfg["environment"]["network_mode"] == "no-network"
    assert cfg["verifier"]["environment_mode"] == "separate"
    assert cfg["verifier"]["network_mode"] == "no-network"
    assert cfg["verifier"]["user"] == "root"
    assert cfg["verifier"]["environment"]["network_mode"] == "no-network"
    # T1-03 & T11-01: accurate 120-edit workload and no cross-version trial history
    diff_exp = cfg["metadata"]["difficulty_explanation"]
    assert "120 counterfactual edits (35 chained pairs" in diff_exp
    for stale in ("50 counterfactual", "v3 ", "v4 ", "project 0.", "RASP overwrites"):
        assert stale not in raw


def test_dockerfiles_dev_user_evaluser_and_locked_tests() -> None:
    env_df = (TASK / "environment" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER dev" in env_df
    assert "chmod -R a-w /app/data" in env_df
    for forbidden in ("scripts/", "checks/", "README.md", "experiment/", "tests/"):
        assert forbidden not in env_df

    ver_df = (TASK / "tests" / "Dockerfile").read_text(encoding="utf-8")
    assert (
        "useradd --uid 61873 --user-group --no-create-home --shell /usr/sbin/nologin evaluser"
        in ver_df
    )
    assert "COPY public_data/ /app/data/" in ver_df
    assert "COPY private/ /tests/private/" in ver_df
    assert "chmod -R a+rX,a-w /app/data" in ver_df
    assert (
        "chmod 0700 /tests/test.sh /tests/verify.py /tests/private /logs/verifier"
        in ver_df
    )
    assert "chmod 0600 /tests/manifest.json" in ver_df
    assert "chmod 0644 /tests/worker.py /tests/public_model.py" in ver_df
    assert "chown -R root:root /app /tests /logs/verifier" in ver_df
    for forbidden in ("scripts/", "checks/", "README.md", "experiment/"):
        assert forbidden not in ver_df


def test_public_model_matches_documented_model_exactly() -> None:
    app_model = (TASK / "environment" / "app" / "wsp_surgery" / "model.py").read_bytes()
    verifier_model = (TASK / "tests" / "public_model.py").read_bytes()
    assert app_model == verifier_model


def test_thin_test_sh_preserves_infra_errors() -> None:
    sh = (TASK / "tests" / "test.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in sh
    assert "exec python3 -I /tests/verify.py" in sh
    assert "/app/data/" not in sh
    assert "echo 0" not in sh


def test_packager_stages_public_data_and_excludes_author_directories() -> None:
    pkg_src = (TASK / "scripts" / "package.py").read_text(encoding="utf-8")
    for name in ("README.md", "checks", "scripts", "experiment", ".gitignore"):
        assert f'"{name}"' in pkg_src
    for req in (
        "tests/worker.py",
        "tests/public_model.py",
        "tests/public_data/base_transformer.pt",
        "tests/public_data/edit_spec.json",
        "tests/public_data/retain_cal.pt",
        "tests/public_data/tokenizer.json",
        "tests/private/hidden_eval.pt",
    ):
        assert f'"{req}"' in pkg_src


def test_oddish_yamls_follow_two_stage_single_attempt_convention() -> None:
    base_y = (TASK / "scripts" / "oddish" / "baseline.yaml").read_text(encoding="utf-8")
    ag_y = (TASK / "scripts" / "oddish" / "agents.yaml").read_text(encoding="utf-8")
    for text in (base_y, ag_y):
        assert "max_trial_attempts: 1" in text
        assert "experiment_id: 6d33bbbd" not in text
    assert "name: oracle" in base_y and "name: nop" in base_y
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" in ag_y


def test_root_pyproject_registers_task_checks() -> None:
    pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    testpaths = pyproj["tool"]["pytest"]["ini_options"]["testpaths"]
    assert (
        "tasks/static/ai_research/wsp-transformer-knowledge-surgery-unlearning/checks"
        in testpaths
    )
