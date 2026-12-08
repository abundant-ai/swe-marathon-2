"""Regression checks for task.toml 1.4, separate verifier, evaluser isolation, thin test.sh, and Oddish YAMLs."""

from __future__ import annotations

import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
REPO_ROOT = TASK.parents[3]


def test_task_toml_v14_separate_verifier_contract() -> None:
    cfg = tomllib.loads((TASK / "task.toml").read_text(encoding="utf-8"))
    assert cfg["schema_version"] == "1.4"
    assert cfg["artifacts"] == ["/app/wsp_fusion"]
    assert (
        cfg["task"]["name"]
        == "abundant/swe-m2_ai-research_wsp-weight-permutation-gauge-fusion"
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
    assert cfg["verifier"]["environment"]["workdir"] == "/tests"
    # Ensure no trial history or score metadata remains in task.toml
    for forbidden_key in (
        "difficulty_explanation",
        "solution_explanation",
        "verification_explanation",
    ):
        assert forbidden_key not in cfg["metadata"]
    raw_toml = (TASK / "task.toml").read_text(encoding="utf-8")
    for forbidden_tok in (
        "gpt-6",
        "v2",
        "v3",
        "0.525",
        "0.568",
        "0.604",
        "0.605",
        "0.6068",
        "Git Re-Basin",
    ):
        assert forbidden_tok not in raw_toml


def test_dockerfiles_dev_user_evaluser_isolation_and_permissions() -> None:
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
    assert (
        "COPY test.sh verify.py worker.py public_model.py manifest.json /tests/"
        in ver_df
    )
    assert "COPY private/ /tests/private/" in ver_df
    assert "COPY public_data/ /app/data/" in ver_df
    assert "chmod -R a+rX,a-w /app/data" in ver_df
    assert "chmod 0700 /logs/verifier /tests/test.sh /tests/verify.py" in ver_df
    assert "chmod 0600 /tests/manifest.json" in ver_df
    assert "chmod 0644 /tests/worker.py /tests/public_model.py" in ver_df
    assert "chmod -R go-rwx /tests/private" in ver_df
    assert "chmod 0700 /tests/private" in ver_df
    assert "chown -R root:root /tests /app/data /logs/verifier" in ver_df
    for forbidden in ("scripts/", "checks/", "README.md", "experiment/"):
        assert forbidden not in ver_df


def test_thin_test_sh_preserves_infra_errors_and_uses_private_defaults() -> None:
    sh = (TASK / "tests" / "test.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in sh
    assert "exec python3 /tests/verify.py" in sh
    assert "/app/data/" not in sh
    assert "echo 0" not in sh


def test_packager_stages_worker_public_model_and_public_data() -> None:
    pkg_src = (TASK / "scripts" / "package.py").read_text(encoding="utf-8")
    for name in ("README.md", "checks", "scripts", "experiment", ".gitignore"):
        assert f'"{name}"' in pkg_src
    for req in (
        "tests/worker.py",
        "tests/public_model.py",
        "tests/public_data/",
        "models/metadata.json",
        "tests/private/",
    ):
        assert req in pkg_src


def test_public_model_matches_starter_model() -> None:
    pub_model = (TASK / "tests" / "public_model.py").read_text(encoding="utf-8")
    app_model = (TASK / "environment" / "app" / "wsp_fusion" / "model.py").read_text(
        encoding="utf-8"
    )
    assert pub_model == app_model
    assert "expansion = 1" in pub_model


def test_oracle_uses_derivative_free_powell_not_lbfgsb() -> None:
    oracle_src = (TASK / "solution" / "oracle_fuser.py").read_text(encoding="utf-8")
    assert 'method="Powell"' in oracle_src
    assert "L-BFGS-B" not in oracle_src
    assert '"eps":' not in oracle_src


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
        "tasks/static/ai_research/wsp-weight-permutation-gauge-fusion/checks"
        in testpaths
    )
