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
    SOURCE_CHARS,
    TEMPLATE_FILES,
    check_formal,
    claim_sources,
    classify,
    code_only,
    parse_claims,
    prepare_build_user,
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
    # Keywords inside longer identifiers are ordinary names.
    for line in ["theorem tabular_implemented_by_free : True := trivial", "theorem axiom_free : True := trivial",
                 "lemma Foo.unsafe_bound : True := trivial", "def initialize' := 1", "theorem delab_ok : True := trivial"]:
        assert not scan([("Claims.lean", line + "\n")]), line
    assert scan([("Claims.lean", "x" * (SOURCE_CHARS + 1))])
    assert not scan([("Claims.lean", "-- " + "x" * (SOURCE_CHARS - 10))])


def test_scan_ignores_strings_but_not_code_around_them() -> None:
    ok = ['def diagnostic : String := "unsafe"\n', 'def c : Char := \'"\'\ntheorem tabular_x : True := trivial\n',
          'def r : String := r#"#eval "notation" "#\n', "def x' : Nat := 1\ndef y := x'\n",
          "/- outer /- nested -/ still comment unsafe -/\ndef z := 1\n", 'def e := "a\\"#eval"\n']
    for text in ok:
        assert scan([("Claims.lean", text)]) == [], text
    bad = ['def c : Char := \'"\'\nunsafe def f : Nat := 1\n', 'def s := "x"\n#eval 1\n',
           's!"{(unsafeBaseIO (pure 1))} unsafe"\nunsafe def g := 1\n',
           "/- a /- b -/ -/ unsafe def h := 1\n", 'def q := "open"\nlocal notation "Q" => True\n',
           "def x'' := 1\nunsafe def k := 1\n"]
    for text in bad:
        assert scan([("Claims.lean", text)]), text
    assert code_only('a "b\nc" d').count("\n") == 1


def test_claim_records_are_parsed_before_any_cut() -> None:
    nonce = "CLAIMS_long"
    raw = [{"name": f"Claims.helper_{i}", "module": "Claims", "axioms": [], "statement": "s" * 500}
           for i in range(60)]
    line = f"{nonce} {json.dumps(raw)}"
    assert len(line) > 20_000
    assert parse_claims("warning: x\n" * 5000 + line + "\n", nonce) == raw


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
    if os.geteuid() == 0:
        prepare_build_user(dest, "nobody")
        assert (dest / ".lake").owner() == "nobody" and (dest / "Spec.lean").owner() == "root"
        assert (dest / "Spec.lean").stat().st_mode & 0o022 == 0 and (dest / "Claims").owner() == "root"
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


def test_claims_library_builds_the_root_module() -> None:
    # Lake's ``Claims.+`` selects only submodules, so ``Claims.lean`` would never be compiled
    # and the check could not import it. ``Claims.*`` selects Claims and its submodules.
    import tomllib
    config = tomllib.loads((ROOT / "common" / "formal" / "lakefile.toml").read_text())
    claims = next(lib for lib in config["lean_lib"] if lib["name"] == "Claims")
    assert claims["globs"] == ["Claims.*"]


def test_scan_accepts_escaped_identifiers() -> None:
    # «unsafe» is a name, not the unsafe modifier; the bare keyword is still rejected.
    assert scan([("Claims.lean", "import Spec\ndef «unsafe» : Nat := 0\n")]) == []
    assert scan([("Claims.lean", "import Spec\nunsafe def f : Nat := 0\n")])


def test_scan_accepts_escaped_import_names() -> None:
    assert scan([("Claims.lean", "import \u00abSpec\u00bb\nimport Mathlib.\u00abData\u00bb\n")]) == []
    assert scan([("Claims.lean", "import \u00abLean\u00bb\n")])


def test_scan_blanks_strings_nested_in_interpolation() -> None:
    harmless = 'def note : String := s!"{("unsafe" : String)} and {1 + 1}"\n'
    assert len(code_only(harmless)) == len(harmless)
    assert scan([("Claims.lean", "import Spec\n" + harmless)]) == []
    assert scan([("Claims.lean", 'import Spec\ndef n : String := s!"x {unsafe} y"\n')])


def test_scan_finds_commands_behind_a_same_line_prefix() -> None:
    from verifier.formal import scan
    for line in ('open Lean Elab Command in elab "mk" : command => do pure ()',
                 'open Lean in syntax "foo" : term',
                 'set_option autoImplicit false in elab_rules : term | `(x) => pure x',
                 '@[simp] macro "a" : term => `(1)',
                 'open Nat in notation "BIG" => junk',
                 'open Nat in axiom foo : False'):
        assert scan([("Claims.lean", line)]), line
    for line in ("theorem my_axiom_free : True := trivial", "theorem List.prefix_ok : True := trivial",
                 "#print axioms Claims.t"):
        assert not scan([("Claims.lean", line)]), line


def test_scan_finds_elaboration_time_code() -> None:
    from verifier.formal import scan
    for line in ("#eval! IO.println 1", "theorem t : True := by run_tac pure ()", "def x := by_elab pure (mkNatLit 1)",
                 "def y : Nat := eval% 1 + 1", "#exit", "declare_syntax_cat foo",
                 "def z := Lean.addDecl d", "def w := unsafe evalConst Nat `n"):
        assert scan([("Claims.lean", line)]), line
