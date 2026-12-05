"""Development checks for the Lean claim check.

The pure parts (source collection, scanning, staging, parsing, and
classification) run everywhere. The end-to-end build needs ``lake`` and a
prepared template with prebuilt Mathlib; set ``FORMAL_TEMPLATE`` and
``ELAN_HOME`` to run it, otherwise it is skipped.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.formal import (
    TEMPLATE_FILES,
    check_formal,
    claim_sources,
    classify,
    parse_claims,
    scan,
    stage,
)

FIXTURES = ROOT / "checks" / "fixtures" / "formal"


def app_with(tmp_path: Path, fixture: str) -> Path:
    app = tmp_path / "app"
    (app / "formal").mkdir(parents=True)
    shutil.copy(FIXTURES / fixture / "Claims.lean", app / "formal" / "Claims.lean")
    return app


def test_claim_sources_skip_symlinks(tmp_path: Path) -> None:
    app = app_with(tmp_path, "valid")
    secret = tmp_path / "secret.lean"
    secret.write_text("theorem tabular_secret : True := trivial\n")
    (app / "formal" / "Claims").mkdir()
    (app / "formal" / "Claims" / "Real.lean").write_text("theorem linear_x : True := trivial\n")
    (app / "formal" / "Claims" / "Link.lean").symlink_to(secret)
    linked = tmp_path / "elsewhere"
    linked.mkdir()
    (linked / "Deep.lean").write_text("x")
    (app / "formal" / "Claims" / "linkdir").symlink_to(linked)
    paths = [p for p, _ in claim_sources(app)]
    assert paths == ["Claims.lean", "Claims/Real.lean"]
    assert claim_sources(tmp_path / "missing") == []


def test_scan_rejects_forbidden_constructs_but_not_comments(tmp_path: Path) -> None:
    assert scan(claim_sources(app_with(tmp_path / "a", "valid"))) == []
    assert scan(claim_sources(app_with(tmp_path / "b", "sorry"))) == []
    axiom = scan(claim_sources(app_with(tmp_path / "c", "axiom")))
    assert any("axiom" in p for p in axiom)
    forbidden = scan(claim_sources(app_with(tmp_path / "d", "forbidden")))
    assert any("Lean.Elab.Command" in p for p in forbidden)
    assert any("notation" in p for p in forbidden)
    for line in ["#eval 1", "unsafe def f := 1", "@[implemented_by g] def f := 1", "run_cmd pure ()",
                 "macro \"x\" : term => `(1)", "initialize r : IO.Ref Nat ← IO.mkRef 0",
                 "@[app_unexpander CreditLab.bellman] def u : Lean.PrettyPrinter.Unexpander := fun _ => throw ()",
                 "infixl:65 \" +++ \" => HAdd.hAdd", "local notation \"Q\" => True"]:
        assert scan([("Claims.lean", line + "\n")]), line
    assert scan([("Claims.lean", "x" * 400_001)])


def test_stage_uses_trusted_template_files(tmp_path: Path) -> None:
    template = tmp_path / "template"
    (template / ".lake" / "packages").mkdir(parents=True)
    for name in TEMPLATE_FILES:
        (template / name).write_text(f"trusted {name}")
    dest = tmp_path / "build"
    stage(template, [("Claims.lean", "c"), ("Claims/Sub.lean", "s")], dest)
    assert (dest / "Spec.lean").read_text() == "trusted Spec.lean"
    assert (dest / "Claims" / "Sub.lean").read_text() == "s"
    assert (dest / ".lake" / "packages").resolve() == (template / ".lake" / "packages").resolve()
    only_root = tmp_path / "build-root"
    stage(template, [("Claims.lean", "c")], only_root)
    assert (only_root / "Claims").is_dir()


def test_parse_and_classify() -> None:
    nonce = "CLAIMS_abc"
    raw = [{"name": "Claims.tabular_ok", "module": "Claims", "axioms": ["propext", "Quot.sound"], "statement": "s"},
           {"name": "Claims.linear_sorry", "module": "Claims", "axioms": ["sorryAx"], "statement": "s"},
           {"name": "Claims.helper", "module": "Claims", "axioms": [], "statement": "s"},
           {"name": "Claims.Sub.control_native", "module": "Claims.Sub",
            "axioms": ["Lean.ofReduceBool"], "statement": "s"}]
    output = f"CLAIMS_fake []\nwarning: declaration uses 'sorry'\n{nonce} {json.dumps(raw)}\n"
    parsed = parse_claims(output, nonce)
    assert parsed == raw
    assert parse_claims("CLAIMS_other []\n", nonce) is None
    assert parse_claims(f"{nonce} not json\n", nonce) is None
    claims = classify(raw)
    assert [c.name for c in claims] == ["Claims.Sub.control_native", "Claims.linear_sorry", "Claims.tabular_ok"]
    assert [c.verified for c in claims] == [False, False, True]
    assert "sorryAx" in claims[1].reason


def test_rejected_sources_never_build(tmp_path: Path) -> None:
    result = check_formal(app_with(tmp_path, "axiom"), tmp_path / "no-template", tmp_path / "no-elan",
                          tmp_path, None, 10, 2**30)
    assert result.status == "rejected" and not result.claims
    assert check_formal(tmp_path / "empty", tmp_path, tmp_path, tmp_path, None, 10, 2**30).status == "absent"


LEAN = os.environ.get("FORMAL_TEMPLATE"), os.environ.get("ELAN_HOME")


@pytest.mark.skipif(not all(LEAN), reason="needs FORMAL_TEMPLATE and ELAN_HOME with prebuilt Mathlib")
@pytest.mark.parametrize(("fixture", "status", "verified"), [("valid", "checked", ["Claims.tabular_discount_lt_one"]),
                                                             ("sorry", "checked", [])])
def test_lean_build(tmp_path: Path, fixture: str, status: str, verified: list[str]) -> None:
    template, elan = (Path(p) for p in LEAN)  # type: ignore[arg-type]
    result = check_formal(app_with(tmp_path, fixture), template, elan, tmp_path, None, 1800, 12 * 2**30)
    assert result.status == status, result.log_tail
    assert [c.name for c in result.verified] == verified
