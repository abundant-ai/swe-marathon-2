"""Boundary cases from the Oddish v13 source audit."""

import struct
from pathlib import Path

import pytest
from openfoam_verifier import compare, source
from openfoam_verifier.checks.test_build import _inside


@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        ("0.123456", "0.123456400000", True),
        ("0.123456", "0.123460", False),
        ("42", "43.", False),
        ("42", "42.00", True),
        ("42", "0e+300", False),
        ("0", "1e-16", False),
        ("0.0", "1e-16", True),
        ("0.0", "0.1", True),
        ("0.0", "0.2", False),
        ("0.000000", "1e-6", True),
        ("0.000000", "2e-6", False),
        ("0.00000e+00", "1e-5", True),
        ("0.00000e+00", "2e-5", False),
        ("1.00000", "1e999", False),
        ("9007199254740993", "9007199254740992.0", False),
    ],
)
def test_reference_precision(expected: str, actual: str, ok: bool) -> None:
    """Check a reference token and candidate spelling against their expected acceptance."""
    assert compare.compare_lines([expected], [actual]).ok is ok


@pytest.mark.parametrize(
    ("original", "revised", "ok"),
    [
        (
            "nonuniform List<scalar> 2(0 1.25)",
            "nonuniform List<scalar> 2(1e-16 1.2500)",
            True,
        ),
        ("uniform 0", "uniform 1e-14", False),
        ("uniform 0", "uniform 1e-16", True),
        ("uniform (0 0 0)", "uniform (1e-16 0 0)", True),
        ("nonuniform List<label> 2(0 4)", "nonuniform List<label> 2(1e-16 4)", False),
    ],
)
def test_declared_field_type(
    tmp_path: Path, original: str, revised: str, ok: bool
) -> None:
    """Exercise zero handling through the file reader for declared scalar, vector and label data."""
    header = "FoamFile { class volScalarField; format ascii; }\ninternalField "
    a, b = tmp_path / "ref", tmp_path / "out"
    a.write_text(header + original + ";")
    b.write_text(header + revised + ";")
    assert compare.compare_file(a, b).ok is ok


def test_binary_labels_remain_exact(tmp_path: Path) -> None:
    """A one-label difference remains visible above the double-precision integer range."""
    header = b'FoamFile { class labelList; format binary; arch "LSB;label=64;scalar=64"; }\n2('
    a, b = tmp_path / "ref", tmp_path / "out"
    a.write_bytes(header + struct.pack("<qq", 2**60, 10) + b")")
    b.write_bytes(header + struct.pack("<qq", 2**60 + 1, 10) + b")")
    assert not compare.compare_file(a, b).ok


def test_clean_build_products(tmp_path: Path) -> None:
    """Remove nested linkable build products while keeping source and internal directory links."""
    sub = tmp_path / "tree"
    sub.mkdir()
    (tmp_path / "bin").symlink_to(sub)
    (sub / "program").write_bytes(b"\x7fELF" + bytes(50))
    (sub / "lib.a").write_bytes(b"!<arch>\n" + bytes(50))
    script = sub / "app.py"
    script.write_text("print(42)")
    assert source.prepare_source(tmp_path) is None
    assert list(sub.iterdir()) == [script]
    assert _inside(tmp_path / "bin", tmp_path)
    (sub / "external").symlink_to(tmp_path.parent)
    assert not _inside(sub / "external", tmp_path)
    assert source.prepare_source(tmp_path)


def test_source_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A full indexed implementation still matches after renaming and comment changes."""
    code = b" ".join(f"int value{i} = {i};".encode() for i in range(100))
    index = tmp_path / "index"
    index.write_text(source.fingerprint(code) + "\n")
    monkeypatch.setattr(source, "_FINGERPRINTS", index)
    (tmp_path / "renamed.cpp").write_bytes(b"/* new note */\n" + code)
    assert "matches an upstream" in source.prepare_source(tmp_path)
