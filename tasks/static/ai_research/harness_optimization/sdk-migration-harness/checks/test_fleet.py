"""The generated fleet hangs together: every case file, service tree and gold migration agree, the
gold migration passes review, decisions carry most of the weight, and the private services share
no phrasing with the staging ones."""

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
from support import GOLD, PRIVATE, STAGING, review

CASES = sorted((STAGING / "cell").glob("*.json")) + sorted(
    (PRIVATE / "cases").glob("*.json")
)


def tree_of(case_path: Path) -> Path:
    name = json.loads(case_path.read_text())["service"]
    return (
        (STAGING / name)
        if case_path.parent.name == "cell"
        else (PRIVATE / "fleet" / name)
    )


def fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(
        (p for p in root.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(root).as_posix(),
    ):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def test_there_are_eight_staging_and_twelve_other_services():
    assert len(list((STAGING / "cell").glob("*.json"))) == 8
    if PRIVATE.joinpath("cases").exists():
        assert len(list((PRIVATE / "cases").glob("*.json"))) == 12


@pytest.mark.parametrize("case_path", CASES, ids=lambda p: p.stem)
def test_case_tree_and_gold_agree(case_path, tmp_path):
    case = json.loads(case_path.read_text())
    root = tree_of(case_path)
    assert fingerprint(root) == case["fingerprint"]
    gold = GOLD / f"{case['fingerprint']}.patch"
    work = tmp_path / "svc"
    shutil.copytree(root, work)
    changed = review.apply_pr(work, gold.read_text(), case["limit"])
    assert 0 < changed <= case["limit"]
    assert review.platform_policy(work) == []
    ids = [s["id"] for s in case["scenarios"]]
    assert len(ids) == len(set(ids))
    for check in case["checks"]:
        assert check["observe"] in case["expect"][check["scenario"]]
        assert check["kills"], check
    total = sum(c["kappa"] for c in case["checks"])
    decision = sum(c["kappa"] for c in case["checks"] if c["decision"])
    assert decision / total >= 0.5


@pytest.mark.parametrize("case_path", CASES, ids=lambda p: p.stem)
def test_every_decision_kind_in_a_service_has_a_twin(case_path):
    case = json.loads(case_path.read_text())
    sites: dict[str, set] = {}
    for check in case["checks"]:
        if check["kind"] in ("I1", "I3"):
            sites.setdefault(check["kind"], set()).add(check["site"])
    for kind, names in sites.items():
        assert len(names) >= 2, (kind, names)


def phrases_of(tree: Path) -> str:
    return "\n".join(
        p.read_text() for p in tree.rglob("*") if p.suffix in (".py", ".md")
    )


def test_the_other_services_share_no_phrase_with_staging():
    import sys

    sys.path.insert(
        0, str(Path(__file__).resolve().parent.parent / "scripts" / "fleetgen")
    )
    import bank1

    bank = []
    for name, value in vars(bank1).items():
        if not name.isupper():
            continue
        if isinstance(value, list):
            bank += value
        elif isinstance(value, dict):
            for group in value.values():
                bank += group
    stems = {re.sub(r"\{\w+\}", "", phrase).strip()[:40] for phrase in bank}
    text = "\n".join(
        phrases_of(PRIVATE / "fleet" / c.stem)
        for c in sorted((PRIVATE / "cases").glob("*.json"))
    )
    if not text:
        pytest.skip("no private fleet in this checkout")
    hits = [stem for stem in stems if len(stem) > 25 and stem in text]
    assert hits == []
