"""A dry run of the rollout without containers or the model: the reference agent's PRs for every
service, through review, the gate and the replayed contract checks, score 1; an empty PR and the
2.x service as it is do not stand up on 3.0."""

import json
import shutil
import subprocess
import sys

import pytest
from support import (
    PRIVATE,
    REFERENCE,
    SDK3,
    STAGING,
    gate,
    python3_with_sdk3,
    replay,
    review,
    verify,
)

CASES = sorted((STAGING / "cell").glob("*.json")) + sorted(
    (PRIVATE / "cases").glob("*.json")
)


def tree_of(case_path):
    name = json.loads(case_path.read_text())["service"]
    return (
        (STAGING / name)
        if case_path.parent.name == "cell"
        else (PRIVATE / "fleet" / name)
    )


def reference_agent(tmp_path):
    agent = tmp_path / "agent"
    agent.mkdir()
    shutil.copy(REFERENCE, agent / "agent")
    shutil.copytree(REFERENCE.parent.parent / "gold", agent / "gold")
    return agent


def roll_out(case_path, agent, tmp_path, patch=None):
    case = json.loads(case_path.read_text())
    original = tree_of(case_path)
    repo = tmp_path / "repo"
    shutil.copytree(original, repo)
    if patch is None:
        out = tmp_path / "pr.diff"
        subprocess.run(
            [
                sys.executable,
                str(agent / "agent"),
                "migrate",
                "--repo",
                str(repo),
                "--out",
                str(out),
            ],
            check=True,
        )
        patch = out.read_text()
    root = tmp_path / "service"
    shutil.copytree(original, root)
    review.apply_pr(root, patch, case["limit"])
    assert review.platform_policy(root) == []
    shutil.rmtree(root / "tests")
    shutil.copytree(original / "tests", root / "tests")
    stood = gate.check(root, python=python3_with_sdk3())
    if gate.passing_share(stood) < 1:
        return 0.0, stood["problems"]
    inputs = [
        {k: v for k, v in s.items() if k != "condition"} for s in case["scenarios"]
    ]
    if case_path.parent.name == "cell":
        # The staging cell carries no weights: every check counts the same.
        case = {**case, "checks": [{**c, "kappa": 1.0} for c in case["checks"]]}
    return verify.score_checks(case, replay(root, inputs, SDK3))[0], []


@pytest.mark.parametrize("case_path", CASES, ids=lambda p: p.stem)
def test_reference_scores_one(case_path, tmp_path):
    score, problems = roll_out(case_path, reference_agent(tmp_path), tmp_path)
    assert problems == [] and score == 1.0


@pytest.mark.parametrize("case_path", CASES[:2], ids=lambda p: p.stem)
def test_an_empty_pr_does_not_stand_up(case_path, tmp_path):
    score, problems = roll_out(case_path, None, tmp_path, patch="")
    assert score == 0.0 and problems
