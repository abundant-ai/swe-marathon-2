"""The generated fleet hangs together: every case file, service tree and gold migration agree, the
gold migration passes review, decisions carry most of the weight and no decision family more than
a quarter of it, the staging cell carries no labels, and the private services share no phrasing
with the staging ones."""

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import pytest
from support import EXPERIMENT, GOLD, PRIVATE, STAGING, TASK, reference_diff, review

STAGING_CASES = sorted((STAGING / "cell").glob("*.json"))
PRIVATE_CASES = sorted((PRIVATE / "cases").glob("*.json"))
CASES = STAGING_CASES + PRIVATE_CASES
FAMILY = {
    "I1": "I1",
    "I2": "I2",
    "I3": "I3",
    "I3t": "I3",
    "I7": "I7",
    "I8": "I8",
    "X": "X",
}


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
        (p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts),
        key=lambda p: p.relative_to(root).as_posix(),
    ):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def test_there_are_eight_staging_and_twelve_other_services():
    assert len(STAGING_CASES) == 8
    limits = json.loads((STAGING / "limits.json").read_text())
    assert sorted(limits) == sorted(
        json.loads(c.read_text())["service"] for c in STAGING_CASES
    )
    if PRIVATE.joinpath("cases").exists():
        assert len(PRIVATE_CASES) == 12


@pytest.mark.parametrize("case_path", STAGING_CASES, ids=lambda p: p.stem)
def test_the_staging_cell_carries_no_labels(case_path):
    case = json.loads(case_path.read_text())
    assert set(case) == {"service", "calls", "limit", "scenarios", "expect", "checks"}
    for check in case["checks"]:
        assert set(check) == {"scenario", "observe"}
    for scenario in case["scenarios"]:
        assert "target" not in scenario


@pytest.mark.parametrize("case_path", CASES, ids=lambda p: p.stem)
def test_case_tree_and_gold_agree(case_path, tmp_path):
    case = json.loads(case_path.read_text())
    root = tree_of(case_path)
    fp = fingerprint(root)
    if "fingerprint" in case:
        assert fp == case["fingerprint"]
    patch = reference_diff(root, GOLD / fp)
    work = tmp_path / "svc"
    shutil.copytree(root, work)
    changed = review.apply_pr(work, patch, case["limit"])
    assert 0 < changed <= case["limit"]
    assert review.platform_policy(work) == []
    ids = [s["id"] for s in case["scenarios"]]
    assert len(ids) == len(set(ids))
    for check in case["checks"]:
        assert check["observe"] in case["expect"][check["scenario"]]


@pytest.mark.parametrize("case_path", PRIVATE_CASES, ids=lambda p: p.stem)
def test_decisions_carry_most_weight_and_no_family_more_than_a_quarter(case_path):
    case = json.loads(case_path.read_text())
    total = sum(c["kappa"] for c in case["checks"])
    decision = sum(c["kappa"] for c in case["checks"] if c["decision"])
    assert decision / total >= 0.5
    families: dict = {}
    for check in case["checks"]:
        assert check["kills"], check
        family = FAMILY.get(check["kind"])
        if family:
            families[family] = families.get(family, 0.0) + check["kappa"]
    for family, weight in families.items():
        assert weight / total <= 0.2502, (family, weight / total)


@pytest.mark.parametrize("case_path", PRIVATE_CASES, ids=lambda p: p.stem)
def test_every_decision_kind_in_a_service_has_a_twin(case_path):
    case = json.loads(case_path.read_text())
    sites: dict[str, set] = {}
    for check in case["checks"]:
        if check["kind"] in ("I1", "I3"):
            sites.setdefault(check["kind"], set()).add(check["site"])
    for kind, names in sites.items():
        assert len(names) >= 2, (kind, names)


def test_the_rest_of_the_fleet_has_shapes_staging_does_not():
    if not PRIVATE_CASES:
        pytest.skip("no private fleet in this checkout")
    staging = {json.loads(c.read_text())["service"] for c in STAGING_CASES}
    styles = {json.loads(c.read_text())["style"] for c in PRIVATE_CASES}
    assert {"F6", "F7", "F8", "F9"} <= styles
    shapes = (
        "gateway.",
        "async def",
        'PLATFORM["',
        "from wharfline.billing import charge as billing_charge",
        "for claim_id in",
        "if flagged:",
    )
    fleet = PRIVATE / "fleet"
    text = "\n".join(
        p.read_text()
        for p in fleet.rglob("*.py")
        if "tests" not in p.relative_to(fleet).parts
    )
    for shape in shapes:
        assert shape in text, shape
    staged = "\n".join(
        p.read_text()
        for name in staging
        for p in (STAGING / name).rglob("*.py")
        if "tests" not in p.parts
    )
    for shape in shapes:
        assert shape not in staged, shape


def test_reason_sets_differ_from_staging():
    """Every audit-reason site of the rest of the fleet draws from at least four reasons, and no
    operation's set is the one staging draws from (the generator's own list for that site), so a
    reason prior learnt from staging does not carry over."""
    plugin_path = PRIVATE / "gen" / "plugin.py"
    if not plugin_path.exists():
        pytest.skip("no private generator in this checkout")
    import ast
    import importlib.util

    sys.path.insert(0, str(TASK / "scripts" / "fleetgen"))
    spec = importlib.util.spec_from_file_location("fleet_plugin_sets", plugin_path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    usual = {}
    source = (TASK / "scripts" / "fleetgen" / "engine.py").read_text()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "reason_gold"
            and len(node.args) == 4
            and isinstance(node.args[2], ast.Constant)
        ):
            usual.setdefault(node.args[2].value, set(ast.literal_eval(node.args[3])))
    assert set(plugin.REASON_SETS) == set(usual)
    for key, options in plugin.REASON_SETS.items():
        assert len(set(options)) >= 4, key
        assert set(options) != usual[key], key


def phrases_of(tree: Path) -> str:
    return "\n".join(
        p.read_text() for p in tree.rglob("*") if p.suffix in (".py", ".md")
    )


def bank_sentences(module) -> list[str]:
    out = []
    for name, value in vars(module).items():
        if not name.isupper():
            continue
        if isinstance(value, list):
            out += [v for v in value if isinstance(v, str)]
        elif isinstance(value, dict):
            for group in value.values():
                out += group
    return out


def test_the_other_services_share_no_phrase_with_staging():
    sys.path.insert(0, str(TASK / "scripts" / "fleetgen"))
    import bank1

    stems = {
        re.sub(r"\{\w+\}", "", phrase).strip()[:40] for phrase in bank_sentences(bank1)
    }
    text = "\n".join(phrases_of(PRIVATE / "fleet" / c.stem) for c in PRIVATE_CASES)
    if not text:
        pytest.skip("no private fleet in this checkout")
    hits = [stem for stem in stems if len(stem) > 25 and stem in text]
    assert hits == []


def test_the_private_banks_are_large_and_disjoint_from_staging():
    plugin_path = PRIVATE / "gen" / "plugin.py"
    if not plugin_path.exists():
        pytest.skip("no private generator in this checkout")
    sys.path.insert(0, str(TASK / "scripts" / "fleetgen"))
    import importlib.util

    import bank1

    spec = importlib.util.spec_from_file_location("fleet_plugin_check", plugin_path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    private = set()
    for bank in plugin.BANKS:
        private |= set(bank.sentences())
    assert len(private) > 200
    assert not private & set(bank_sentences(bank1))


def test_the_report_records_code_only_share():
    """Both fleets leave some intents to the code, the tests and the fleet files; the private
    services state more of theirs in prose than staging does."""

    def share(which):
        report = json.loads((EXPERIMENT / f"fleet-report-{which}.json").read_text())
        sites = sum(r["decision_sites"] for r in report)
        return sum(r["unstated_sites"] for r in report) / sites

    staging, private = share("staging"), share("private")
    assert 0.15 <= staging <= 0.35
    assert 0.08 <= private <= staging
