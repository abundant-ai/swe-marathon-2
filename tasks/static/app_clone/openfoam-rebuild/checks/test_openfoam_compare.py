"""Text must match exactly; numbers may differ by one unit in the last printed digit, or by
the tolerance set for their path."""

from pathlib import Path

from openfoam_verifier import compare as C

FIELD = """FoamFile
{{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      p;
}}
dimensions      [0 2 -2 0 0 0 0];
internalField   nonuniform List<scalar> 3({values});
boundaryField
{{
    walls
    {{
        type            {wall};
    }}
}}
"""


def field(tmp_path, name, values="1.5 2.25 3", wall="zeroGradient"):
    path = tmp_path / name
    path.write_text(FIELD.format(values=values, wall=wall))
    return path


def test_identical_lines_pass():
    assert C.compare_lines(["Time = 0.005", "End"], ["Time = 0.005", "End"]).ok


def test_number_within_last_printed_digit_passes():
    assert C.compare_lines(["Time = 0.005"], ["Time = 0.006"]).ok


def test_number_beyond_last_printed_digit_fails():
    assert not C.compare_lines(["Time = 0.005"], ["Time = 0.008"]).ok


def test_text_difference_fails():
    assert not C.compare_lines(["Solving for Ux"], ["Solving for Uy"]).ok


def test_missing_line_fails():
    res = C.compare_lines(["a", "b"], ["a"])
    assert not res.ok and "2 lines expected, got 1" in res.mismatches[0]


def test_tolerance_applies_only_to_its_path():
    tols = {"x = ##0": 0.1}
    assert C.compare_lines(["x = 1.50"], ["x = 1.55"], tols).ok
    assert not C.compare_lines(["y = 1.50"], ["y = 1.55"], tols).ok


def test_integers_must_match_exactly():
    assert not C.compare_lines(["cells: 400"], ["cells: 401"]).ok


def test_field_file_within_rounding_passes(tmp_path):
    assert C.compare_file(
        field(tmp_path, "a", "1.5 2.25 3"), field(tmp_path, "b", "1.5 2.26 3")
    ).ok


def test_field_file_value_differs(tmp_path):
    res = C.compare_file(
        field(tmp_path, "a", "1.5 2.25 3"), field(tmp_path, "b", "1.5 2.3 3")
    )
    assert not res.ok and "1 of 3 numbers differ" in res.mismatches[0]


def test_field_file_wrong_length_or_word_fails(tmp_path):
    exp = field(tmp_path, "a")
    assert not C.compare_file(exp, field(tmp_path, "b", values="1.5 2.25")).ok
    assert not C.compare_file(exp, field(tmp_path, "c", wall="fixedValue")).ok


def test_field_file_reformatted_still_passes(tmp_path):
    exp = field(tmp_path, "a")
    other = tmp_path / "b"
    other.write_text(
        exp.read_text()
        .replace("    format      ascii;", "format ascii;")
        .replace("3(1.5 2.25 3)", "3\n(\n1.5\n2.25\n3\n)")
    )
    assert C.compare_file(exp, other).ok


def test_unreadable_candidate_fails(tmp_path):
    bad = tmp_path / "b"
    bad.write_text("FoamFile { version 2.0; ")
    assert not C.compare_file(field(tmp_path, "a"), bad).ok


def test_text_file_dates_are_ignored(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("written Wed Nov 19 22:53:01 2026\nvalue 4\n")
    b.write_text("written Mon Nov 24 09:00:00 2026\nvalue 4\n")
    assert C.compare_file(a, b).ok
    b.write_text("written Mon Nov 24 09:00:00 2026\nvalue 5\n")
    assert not C.compare_file(a, b).ok


def test_binary_file_must_be_identical(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(b"\xff\x00\x01")
    b.write_bytes(b"\xff\x00\x01")
    assert C.compare_file(a, b).ok
    b.write_bytes(b"\xff\x00\x02")
    assert not C.compare_file(a, b).ok


def test_integer_against_decimal_needs_the_decimal_precision():
    assert not C.compare_lines(["max: 5"], ["max: 5.9"]).ok
    assert not C.compare_lines(["alpha 0"], ["alpha 1.0"]).ok
    assert C.compare_lines(["max: 1"], ["max: 0.999999"]).ok
    # an expected integer allows at most its sixth significant digit, however coarse the other
    assert not C.compare_lines(["n 10"], ["n 11."]).ok
    assert not C.compare_lines(["n 1000000"], ["n 1.00001e+06"]).ok


def test_exponent_form_allows_only_the_sixth_significant_digit():
    assert not C.compare_lines(["p 1e+05"], ["p 2e+05"]).ok
    assert C.compare_lines(["p 1e+05"], ["p 1.00001e+05"]).ok


LABELS = """FoamFile
{{
    version     2.0;
    format      ascii;
    class       labelList;
    object      owner;
}}
4({values})
"""


def test_integer_lists_must_match_exactly(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text(LABELS.format(values="0 1 2 3"))
    b.write_text(LABELS.format(values="0 1 2 4"))
    assert not C.compare_file(a, b).ok
    b.write_text(LABELS.format(values="0 1. 2 4."))
    assert not C.compare_file(a, b).ok
    b.write_text(LABELS.format(values="0 1 2 3"))
    assert C.compare_file(a, b).ok


def test_dictionary_entries_in_any_order(tmp_path):
    head = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text(head + "x 1;\ny 2;\n")
    b.write_text(head + "y 2;\nx 1;\n")
    assert C.compare_file(a, b).ok
    b.write_text(head + "y 1;\nx 2;\n")
    assert not C.compare_file(a, b).ok


def test_more_digits_than_openfoam_printed_pass():
    assert C.compare_lines(["x 0.333333"], ["x 0.33333333"]).ok
    assert C.compare_lines(["x 0.5"], ["x 0.5000002"]).ok
    assert not C.compare_lines(["x 0.333333"], ["x 0.33"]).ok


def test_nan_and_infinity_match_only_themselves():
    import numpy as np

    res = C.Result()
    g = np.array([1.0, 2.0, np.nan, np.inf])
    for c in (
        [np.nan, 2.0, np.nan, np.inf],
        [1.0, np.inf, np.nan, np.inf],
        [1.0, 2.0, np.nan, -np.inf],
    ):
        res = C.Result()
        C._numbers("f", g, np.array(c), 1e-12, {}, res, False)
        assert not res.ok
    res = C.Result()
    C._numbers("f", g, g.copy(), 1e-12, {}, res, False)
    assert res.ok


def test_compressed_output_must_stay_compressed(tmp_path):
    import gzip

    text = FIELD.format(values="1.5 2.25 3", wall="zeroGradient").encode()
    packed = tmp_path / "p.gz"
    packed.write_bytes(gzip.compress(text))
    plain = tmp_path / "plain"
    plain.write_bytes(text)
    assert C.compare_file(packed, packed).ok
    assert not C.compare_file(packed, plain).ok
    assert not C.compare_file(plain, packed).ok


def test_malformed_output_fails_its_check_without_stopping_the_evaluation(tmp_path):
    """A file the reader cannot get through is the submission's fault: that check fails."""
    good = field(tmp_path, "good")
    header = FIELD.format(values="1.5 2.25 3", wall="zeroGradient").split("dimensions")[
        0
    ]
    malformed = {
        "nested": header + "internalField " + "(" * 200000 + ")" * 200000 + ";\n",
        "digits": FIELD.format(values="1 " + "9" * 5000 + " 3", wall="zeroGradient"),
    }
    for name, text in malformed.items():
        bad = tmp_path / name
        bad.write_text(text)
        res = C.compare_file(good, bad)
        assert not res.ok
        assert "not a valid OpenFOAM file" in res.mismatches[0]


def test_truncated_gzip_trailer_fails(tmp_path):
    import gzip

    text = FIELD.format(values="1.5 2.25 3", wall="zeroGradient").encode()
    packed = tmp_path / "p.gz"
    raw = gzip.compress(text)
    packed.write_bytes(raw)
    truncated = tmp_path / "trunc.gz"
    truncated.write_bytes(raw[:-4])
    res = C.compare_file(packed, truncated)
    assert not res.ok
    assert "not a valid OpenFOAM file" in res.mismatches[0]


def test_extreme_exponent_against_integer_fails_cleanly(tmp_path: Path) -> None:
    """Verify extreme candidate exponents fail without raising Decimal errors.

    Covers both `compare_lines` and FoamFile dictionary comparisons when an
    exact expected integer is compared against a candidate whose exponent
    exceeds `Decimal` limits.

    Args:
        tmp_path: Pytest temporary directory for synthetic FoamFile inputs.
    """
    line_res = C.compare_lines(["0"], ["1e99999999999999999999"])
    assert not line_res.ok
    assert "1e99999999999999999999" in line_res.mismatches[0]

    head = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"
    exp = tmp_path / "exp"
    cand = tmp_path / "cand"
    exp.write_text(head + "x 0;\n")
    cand.write_text(head + "x 1e99999999999999999999;\n")
    foam_res = C.compare_file(exp, cand)
    assert not foam_res.ok
    assert "expected 0, got 1e99999999999999999999" in foam_res.mismatches[0]


def test_oversized_integer_array_against_float_array_fails_cleanly(
    tmp_path: Path,
) -> None:
    """Verify huge integer arrays fail cleanly instead of raising OverflowError.

    Covers FoamFile comparison when an expected float array is compared against
    an object-dtype candidate array containing a Python integer larger than
    IEEE-754 float64 range (`2**1050`).

    Args:
        tmp_path: Pytest temporary directory for synthetic FoamFile inputs.
    """
    head = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"
    exp = tmp_path / "exp"
    cand = tmp_path / "cand"
    exp.write_text(head + "a ( 1.0 );\n")
    cand.write_text(head + f"a ( {2**1050} );\n")
    res = C.compare_file(exp, cand)
    assert not res.ok
    assert "non-finite or out-of-range numeric value" in res.mismatches[0]


def test_literal_hash_cannot_bypass_numeric_comparison() -> None:
    """Literal '#' characters must never match numeric slots in compare_lines."""
    assert not C.compare_lines(["value = 1.25"], ["value = #"]).ok
    assert not C.compare_lines(["# 1.25"], ["1.25 #"]).ok
    assert not C.compare_lines(["1.25 # 2.50"], ["# 1.25 #"]).ok
    assert C.compare_lines(["# 1.25"], ["# 1.26"]).ok
    diff = C.compare_lines(["x = 1.25", "end"], ["x = #"])
    assert not diff.ok and "first difference at line 1" in diff.mismatches[0]


def test_terminal_punctuation_preserves_numeric_tolerance() -> None:
    """Sentence-ending periods keep numeric tolerance without breaking versions or IPs."""
    assert C.compare_lines(["Residual = 0.0124."], ["Residual = 0.0123."]).ok
    assert not C.compare_lines(["Residual = 0.0124."], ["Residual = 0.0129."]).ok
    assert not C.compare_lines(["Residual = 0.0124."], ["Residual = 0.0124"]).ok
    assert C.compare_lines(["Tol = 1.2e-5. Next"], ["Tol = 1.20001e-5. Next"]).ok
    # Version numbers, IPs, dotted filenames, and ranges remain exact text.
    assert not C.compare_lines(["OpenFOAM 2.0.1"], ["OpenFOAM 2.0.2"]).ok
    assert not C.compare_lines(["host 192.168.1.1"], ["host 192.168.1.2"]).ok
    assert not C.compare_lines(["mesh 1.2.stl"], ["mesh 1.3.stl"]).ok
    assert not C.compare_lines(["range 1..5"], ["range 2..5"]).ok


def test_negative_binary_list_length_fails_without_looping(tmp_path: Path) -> None:
    """Negative binary list lengths must raise ParseError instead of rewinding the cursor."""
    import pytest
    from openfoam_verifier import foamfile as ff

    header = (
        b'FoamFile { class labelList; format binary; arch "LSB;label=32;scalar=64"; }\n'
    )
    # Include ')' before '-1(' so the old code rewound self.i into an infinite loop.
    malformed = header + b"/* ) */ -1(\x00\x00\x00\x00)\n"
    with pytest.raises(ff.ParseError, match="negative binary list length"):
        ff.parse(malformed)

    ref = tmp_path / "ref"
    bad = tmp_path / "bad"
    ref.write_text(LABELS.format(values="0 1 2 3"))
    bad.write_bytes(malformed)
    res = C.compare_file(ref, bad)
    assert not res.ok
    assert "not a valid OpenFOAM file" in res.mismatches[0]


def test_multimember_gzip_foamfile_and_size_cap(tmp_path: Path, monkeypatch) -> None:
    """RFC 1952 multi-member gzip streams decompress completely while enforcing MAX_GUNZIPPED."""
    import gzip

    import pytest
    from openfoam_verifier import foamfile as ff

    text = FIELD.format(values="1.5 2.25 3", wall="zeroGradient").encode()
    split = len(text) // 2
    single = tmp_path / "single.gz"
    multi = tmp_path / "multi.gz"
    single.write_bytes(gzip.compress(text, mtime=100))
    multi.write_bytes(
        gzip.compress(text[:split], mtime=200) + gzip.compress(text[split:], mtime=300)
    )
    assert C.compare_file(single, multi).ok
    assert C.compare_file(multi, single).ok

    # Truncated second member or trailing garbage must fail cleanly.
    bad_tail = tmp_path / "bad_tail.gz"
    bad_tail.write_bytes(gzip.compress(text[:split]) + b"garbage")
    res_bad = C.compare_file(single, bad_tail)
    assert not res_bad.ok and "not a valid OpenFOAM file" in res_bad.mismatches[0]

    # Enforced across all members combined (including when remaining budget reaches 0).
    monkeypatch.setattr(ff, "MAX_GUNZIPPED", 64)
    over = gzip.compress(b"A" * 64) + gzip.compress(b"B")
    with pytest.raises(ff.ParseError, match="compressed content too large"):
        ff._gunzip(over)
    exact = gzip.compress(b"A" * 64) + gzip.compress(b"")
    assert ff._gunzip(exact) == b"A" * 64


def test_gzipped_non_foam_files_compare_decompressed_content(tmp_path: Path) -> None:
    """Non-FoamFile .gz outputs compare decompressed text/bytes rather than raw gzip bytes."""
    import gzip

    stl_ref = b"solid box\n  facet normal 0 0 1\n    vertex 0.0124 0 0\n  endfacet\nendsolid box\n"
    stl_ok = b"solid box\n  facet normal 0 0 1\n    vertex 0.0123 0 0\n  endfacet\nendsolid box\n"
    stl_bad = b"solid box\n  facet normal 0 0 1\n    vertex 0.0199 0 0\n  endfacet\nendsolid box\n"

    ref_gz = tmp_path / "ref.stl.gz"
    ok_gz = tmp_path / "ok.stl.gz"
    bad_gz = tmp_path / "bad.stl.gz"
    trunc_gz = tmp_path / "trunc.stl.gz"
    ref_gz.write_bytes(gzip.compress(stl_ref, mtime=100, compresslevel=1))
    ok_gz.write_bytes(gzip.compress(stl_ok, mtime=999999, compresslevel=9))
    bad_gz.write_bytes(gzip.compress(stl_bad, mtime=999999))
    trunc_gz.write_bytes(gzip.compress(stl_ref)[:-4])

    assert C.compare_file(ref_gz, ok_gz).ok
    assert not C.compare_file(ref_gz, bad_gz).ok
    res_trunc = C.compare_file(ref_gz, trunc_gz)
    assert not res_trunc.ok and "invalid gzip file" in res_trunc.mismatches[0]

    # Binary (non-UTF-8) .vtk.gz compares exact decompressed bytes despite gzip header diffs.
    bin_payload = b"\x00\xff\xfe\x80binary-vtk-data"
    bin_ref = tmp_path / "ref.vtk.gz"
    bin_same = tmp_path / "same.vtk.gz"
    bin_diff = tmp_path / "diff.vtk.gz"
    bin_ref.write_bytes(gzip.compress(bin_payload, mtime=1))
    bin_same.write_bytes(gzip.compress(bin_payload, mtime=2))
    bin_diff.write_bytes(gzip.compress(bin_payload + b"\x01", mtime=2))
    assert C.compare_file(bin_ref, bin_same).ok
    assert not C.compare_file(bin_ref, bin_diff).ok

    # Double-gzipped FoamFile must not silently pass.
    foam_bytes = FIELD.format(values="1.5 2.25 3", wall="zeroGradient").encode()
    foam_gz = tmp_path / "p.gz"
    foam_double_gz = tmp_path / "p_double.gz"
    foam_gz.write_bytes(gzip.compress(foam_bytes))
    foam_double_gz.write_bytes(gzip.compress(gzip.compress(foam_bytes)))
    assert not C.compare_file(foam_gz, foam_double_gz).ok


def test_candidate_size_and_gunzip_cap_prevents_oom(
    tmp_path: Path, monkeypatch
) -> None:
    """Oversized uncompressed, gzipped, or token-bomb candidate files fail cleanly before OOM."""
    import gzip

    assert C._candidate_cap(100) == 16 << 20
    assert C._candidate_cap(20 << 20) == 320 << 20
    assert C._candidate_cap(100 << 20) == 512 << 20
    assert C._candidate_cap(600 << 20) == 1200 << 20

    monkeypatch.setattr(C, "MIN_CANDIDATE_CAP_BYTES", 2048)
    monkeypatch.setattr(C, "MAX_CANDIDATE_FOAM_BYTES", 8192)

    ref = field(tmp_path, "ref", "1.5 2.25 3")
    big = tmp_path / "big"
    big.write_text(
        ref.read_text().replace("3(1.5 2.25 3)", "5000(" + "0 " * 5000 + ")")
    )
    res_big = C.compare_file(ref, big)
    assert not res_big.ok and "output file too large" in res_big.mismatches[0]

    # Gzipped candidate exceeding the relative uncompressed cap fails cleanly in _gunzip.
    ref_gz = tmp_path / "ref.gz"
    bomb_gz = tmp_path / "bomb.gz"
    ref_gz.write_bytes(gzip.compress(ref.read_bytes()))
    bomb_gz.write_bytes(gzip.compress(b"FoamFile { }\n" + b"0 " * 10000))
    res_gz = C.compare_file(ref_gz, bomb_gz)
    assert not res_gz.ok and "compressed content too large" in res_gz.mismatches[0]

    # Raw text file exceeding cap fails cleanly.
    raw_ref = tmp_path / "raw_ref.txt"
    raw_big = tmp_path / "raw_big.txt"
    raw_ref.write_text("x 1.0\n")
    raw_big.write_text("x 1.0\n" * 2000)
    res_raw = C.compare_file(raw_ref, raw_big)
    assert not res_raw.ok and "output file too large" in res_raw.mismatches[0]

    # Token-count cap bounds parse amplification even under the byte cap.
    import pytest
    from openfoam_verifier import foamfile as ff

    with pytest.raises(ff.ParseError, match="too many tokens"):
        ff.parse(
            b"FoamFile { format ascii; class scalarField; }\n500(" + b"0 " * 500 + b")",
            max_tokens=100,
        )


def test_binary_foamfile_rejects_ascii_list_payload(tmp_path: Path) -> None:
    """A format-binary FoamFile with ASCII list numbers fails parsing instead of matching binary."""
    import struct

    import pytest
    from openfoam_verifier import foamfile as ff

    bin_hdr = (
        b"FoamFile\n{\n    version     2.0;\n    format      binary;\n"
        b'    class       scalarField;\n    arch        "LSB;label=32;scalar=64";\n'
        b"    object      p;\n}\n"
    )
    real_bin = tmp_path / "real_bin"
    fake_ascii_in_bin = tmp_path / "fake_ascii_in_bin"
    real_bin.write_bytes(bin_hdr + b"2(" + struct.pack("<dd", 1.5, 2.25) + b")\n")
    fake_ascii_in_bin.write_bytes(bin_hdr + b"2(1.5 2.25)\n")

    assert C.compare_file(real_bin, real_bin).ok
    with pytest.raises(ff.ParseError, match="invalid binary scalar list"):
        ff.parse(fake_ascii_in_bin.read_bytes())
    res = C.compare_file(real_bin, fake_ascii_in_bin)
    assert not res.ok and "not a valid OpenFOAM file" in res.mismatches[0]

    # Hybrid binary volScalarField (ASCII header + dimensions + boundaryField, binary internalField) passes.
    vol_hdr = (
        b"FoamFile\n{\n    version     2.0;\n    format      binary;\n"
        b'    class       volScalarField;\n    arch        "LSB;label=32;scalar=64";\n'
        b"    object      p;\n}\n"
        b"dimensions      [0 2 -2 0 0 0 0];\n"
    )
    vol_tail = (
        b";\nboundaryField\n{\n    inlet\n    {\n        type fixedValue;\n"
        b"        value uniform 0;\n    }\n}\n"
    )
    vol_good = tmp_path / "vol_good"
    vol_bad = tmp_path / "vol_bad"
    vol_good.write_bytes(
        vol_hdr
        + b"internalField   nonuniform List<scalar> 2("
        + struct.pack("<dd", 1.5, 2.25)
        + b")"
        + vol_tail
    )
    vol_bad.write_bytes(
        vol_hdr + b"internalField   nonuniform List<scalar> 2(1.5 2.25)" + vol_tail
    )
    assert C.compare_file(vol_good, vol_good).ok
    res_vol = C.compare_file(vol_good, vol_bad)
    assert not res_vol.ok and "not a valid OpenFOAM file" in res_vol.mismatches[0]

    # Untyped list of dicts in a format-binary file (polyBoundaryMesh) still parses as ASCII.
    bnd = tmp_path / "boundary"
    bnd.write_text(
        "FoamFile { version 2.0; format binary; class polyBoundaryMesh; object boundary; }\n"
        "2(\n    inlet { type patch; nFaces 10; startFace 0; }\n"
        "    outlet { type patch; nFaces 10; startFace 10; }\n)\n"
    )
    assert C.compare_file(bnd, bnd).ok


def test_celltable_and_fvsolution_dictionary_reordering(tmp_path: Path) -> None:
    """Numerically-keyed dicts (cellTable) and semicolon-terminated subdicts (fvSolution) parse and reorder."""
    from openfoam_verifier import foamfile as ff

    cell_table_a = (
        "FoamFile { version 2.0; format ascii; class dictionary; object cellTable; }\n"
        "1\n{\n    Label fluid;\n    MaterialType fluid;\n}\n"
        "2\n{\n    Label solid;\n    MaterialType solid;\n}\n"
    )
    cell_table_b = (
        "FoamFile { version 2.0; format ascii; class dictionary; object cellTable; }\n"
        "2\n{\n    MaterialType solid;\n    Label solid;\n}\n"
        "1\n{\n    MaterialType fluid;\n    Label fluid;\n}\n"
    )
    cell_table_bad = cell_table_b.replace("Label solid;", "Label gas;")
    assert isinstance(ff.parse(cell_table_a.encode()), ff.Dict)
    cta, ctb, ctbad = tmp_path / "cta", tmp_path / "ctb", tmp_path / "ctbad"
    cta.write_text(cell_table_a)
    ctb.write_text(cell_table_b)
    ctbad.write_text(cell_table_bad)
    assert C.compare_file(cta, ctb).ok
    assert not C.compare_file(cta, ctbad).ok

    # Also verify non-'dictionary' class cellTable with numeric subdict keys.
    ct_custom_a = tmp_path / "ct_custom_a"
    ct_custom_b = tmp_path / "ct_custom_b"
    ct_custom_a.write_text(
        cell_table_a.replace("class dictionary;", "class cellTable;")
    )
    ct_custom_b.write_text(
        cell_table_b.replace("class dictionary;", "class cellTable;")
    )
    assert C.compare_file(ct_custom_a, ct_custom_b).ok

    fv_sol_a = (
        "FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }\n"
        "solvers\n{\n"
        "    p\n    {\n        solver PCG;\n        tolerance 1e-06;\n    };\n"
        "    U\n    {\n        solver smoothSolver;\n        relTol 0.1;\n    };\n"
        "};\n"
    )
    fv_sol_b = (
        "FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }\n"
        "solvers\n{\n"
        "    U\n    {\n        relTol 0.1;\n        solver smoothSolver;\n    }\n"
        "    p\n    {\n        tolerance 1e-06;\n        solver PCG;\n    };\n"
        "}\n"
    )
    fv_sol_bad = fv_sol_b.replace("solver PCG;", "solver GAMG;")
    assert isinstance(ff.parse(fv_sol_a.encode()), ff.Dict)
    fva, fvb, fvbad = tmp_path / "fva", tmp_path / "fvb", tmp_path / "fvbad"
    fva.write_text(fv_sol_a)
    fvb.write_text(fv_sol_b)
    fvbad.write_text(fv_sol_bad)
    assert C.compare_file(fva, fvb).ok
    assert not C.compare_file(fva, fvbad).ok


def test_dictionary_numeric_keys_followed_by_lists_reorder(tmp_path: Path) -> None:
    """In class dictionary/IOdictionary, numeric keys with list values parse as dict entries."""
    from openfoam_verifier import foamfile as ff

    for cls in ("dictionary", "IOdictionary"):
        hdr = f"FoamFile {{ version 2.0; format ascii; class {cls}; object d; }}\n"
        txt_a = hdr + "1 (1 2 3);\n2 (4 5 6);\n"
        txt_b = hdr + "2 (4 5 6);\n1 (1 2 3);\n"
        txt_bad = hdr + "2 (4 5 7);\n1 (1 2 3);\n"

        parsed = ff.parse(txt_a.encode())
        assert isinstance(parsed, ff.Dict)
        assert parsed.keys() == ["FoamFile", "1", "2"]

        fa, fb, fbad = (
            tmp_path / f"{cls}_a",
            tmp_path / f"{cls}_b",
            tmp_path / f"{cls}_bad",
        )
        fa.write_text(txt_a)
        fb.write_text(txt_b)
        fbad.write_text(txt_bad)
        assert C.compare_file(fa, fb).ok
        assert not C.compare_file(fa, fbad).ok


def test_sentence_ending_period_after_integer_stays_exact() -> None:
    """Sentence-ending periods after integers keep the integer exact while floats stay tolerant."""
    assert not C.compare_lines(["Found 2."], ["Found 3."]).ok
    assert not C.compare_lines(["Found 2. Next"], ["Found 3. Next"]).ok
    assert C.compare_lines(["Found 2. Next"], ["Found 2. Next"]).ok
    assert C.compare_lines(["Residual = 0.0124."], ["Residual = 0.0123."]).ok
    assert C.compare_lines(["Residual = 0.0124. Next"], ["Residual = 0.0123. Next"]).ok


def test_decomposed_block_data_propagates_caps_and_bounds_depth(
    tmp_path: Path,
) -> None:
    """decomposedBlockData blocks inherit decompress=False, shared max_tokens, and depth limit."""
    import gzip

    import pytest
    from openfoam_verifier import foamfile as ff

    def wrap_block(payload: bytes) -> bytes:
        return (
            b"FoamFile { version 2.0; format ascii; class decomposedBlockData; "
            b"data.format ascii; data.class dictionary; object p; }\n"
            + f"{len(payload)}(".encode()
            + payload
            + b")\n"
        )

    # 1. Clean 1-level and 2-level decomposedBlockData parse normally.
    leaf = b"x 1;\n"
    level1 = wrap_block(leaf)
    level2 = wrap_block(level1)
    assert isinstance(ff.parse(level1, decompress=False), ff.Dict)
    assert isinstance(ff.parse(level2, decompress=False), ff.Dict)

    # 2. Nested decomposedBlockData beyond depth 2 raises ParseError.
    level3 = wrap_block(level2)
    with pytest.raises(ff.ParseError, match="nested decomposedBlockData too deep"):
        ff.parse(level3, decompress=False)

    # 3. Gzipped block inside uncompressed decomposedBlockData must NOT decompress.
    gz_block = gzip.compress(b"x " + b"0 " * 50000 + b";\n")
    with_gz_block = wrap_block(gz_block)
    with pytest.raises(ff.ParseError):
        ff.parse(with_gz_block, decompress=False)
    with pytest.raises(ff.ParseError):
        ff.parse(with_gz_block, decompress=True)

    ref_file = tmp_path / "ref_collated"
    cand_file = tmp_path / "cand_collated"
    ref_file.write_bytes(level1)
    cand_file.write_bytes(with_gz_block)
    res = C.compare_file(ref_file, cand_file)
    assert not res.ok and "not a valid OpenFOAM file" in res.mismatches[0]

    # 4. Shared max_tokens counter is enforced cumulatively across all blocks.
    block = b"a 1; b 2; c 3; d 4;\n"  # 12 tokens per block
    many_blocks = (
        b"FoamFile { version 2.0; format ascii; class decomposedBlockData; "
        b"data.format ascii; data.class dictionary; object p; }\n"
        + (f"{len(block)}(".encode() + block + b")\n")
        * 20
    )
    with pytest.raises(ff.ParseError, match="too many tokens"):
        ff.parse(many_blocks, decompress=False, max_tokens=80)


def test_foamfile_gunzip_multimember_is_linear_time() -> None:
    """80k concatenated empty gzip members decode in linear time via foamfile._gunzip."""
    import gzip
    import time

    from openfoam_verifier import foamfile as ff

    blob = gzip.compress(b"") * 80000 + gzip.compress(b"FoamFile { }\n")
    t0 = time.monotonic()
    out = ff._gunzip(blob)
    elapsed = time.monotonic() - t0
    assert out == b"FoamFile { }\n"
    assert elapsed < 2.0, f"_gunzip took too long ({elapsed:.2f}s)"


def test_trailing_dot_scientific_notation_matches_without_relaxing_integers() -> None:
    """Scientific notation like 1.e-05 matches 1e-05 while sentence-ending integers stay exact."""
    assert C.compare_lines(["p = 1.e-05"], ["p = 1e-05"]).ok
    assert C.compare_lines(["p = 1e-05"], ["p = 1.e-05"]).ok
    assert C.compare_lines(["p = 1.e-05"], ["p = 1.00001e-05"]).ok
    assert C.compare_lines(["p = 1.E+05"], ["p = 1e+05"]).ok
    assert not C.compare_lines(["p = 1.e-05"], ["p = 2.e-05"]).ok
    assert not C.compare_lines(["p = 1.e-05"], ["p = 2e-05"]).ok
    # Trailing dot without exponent digits after an integer must remain exact text.
    assert not C.compare_lines(["Found 2."], ["Found 3."]).ok
    assert C.compare_lines(["Found 2."], ["Found 2."]).ok
    assert not C.compare_lines(["tag 1.e"], ["tag 2.e"]).ok


def test_nul_containing_binary_files_compare_byte_for_byte(tmp_path: Path) -> None:
    """Files with NUL bytes (e.g. binary STL) are never compared with text numeric tolerance."""
    import gzip

    ref = tmp_path / "ref.stl"
    same = tmp_path / "same.stl"
    diff = tmp_path / "diff.stl"
    payload = b"solid\x00" + b"\x00" * 74 + b"1.5"
    ref.write_bytes(payload)
    same.write_bytes(payload)
    diff.write_bytes(b"solid\x00" + b"\x00" * 74 + b"1.6")

    assert C.compare_file(ref, same).ok
    res = C.compare_file(ref, diff)
    assert not res.ok and "binary file differs" in res.mismatches[0]

    # Same protection applies after gunzipping .stl.gz files.
    ref_gz = tmp_path / "ref.stl.gz"
    diff_gz = tmp_path / "diff.stl.gz"
    ref_gz.write_bytes(gzip.compress(payload))
    diff_gz.write_bytes(gzip.compress(b"solid\x00" + b"\x00" * 74 + b"1.6"))
    res_gz = C.compare_file(ref_gz, diff_gz)
    assert not res_gz.ok and "binary file differs" in res_gz.mismatches[0]


def test_mixed_numeric_lists_preserve_large_integer_precision(tmp_path: Path) -> None:
    """Mixed integer/float FoamFile lists do not lose precision on integers above 2^53."""
    head = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"

    def write(name: str, body: str) -> Path:
        p = tmp_path / name
        p.write_text(head + body)
        return p

    ref = write("ref", "coeffs (9007199254740992 0.5);\n")
    diff_int = write("diff_int", "coeffs (9007199254740993 0.5);\n")
    diff_float_ok = write("diff_float_ok", "coeffs (9007199254740992 0.6);\n")
    diff_float_bad = write("diff_float_bad", "coeffs (9007199254740992 0.9);\n")

    assert not C.compare_file(ref, diff_int).ok
    assert not C.compare_file(
        diff_int, write("float_cand", "coeffs (9007199254740992.0 0.5);\n")
    ).ok
    assert C.compare_file(ref, diff_float_ok).ok
    assert not C.compare_file(ref, diff_float_bad).ok

    # 2D stacked mixed lists (int64 row + float64 row) also preserve large integer precision.
    ref_2d = write("ref_2d", "rows ((9007199254740992 1) (0.5 2.0));\n")
    diff_2d = write("diff_2d", "rows ((9007199254740993 1) (0.5 2.0));\n")
    assert C.compare_file(ref_2d, ref_2d).ok
    assert not C.compare_file(ref_2d, diff_2d).ok

    # Huge (> float64 max) integer inside a mixed list compares cleanly without OverflowError.
    huge = 2**1050
    ref_huge = write("ref_huge", f"coeffs ({huge} 0.5);\n")
    same_huge = write("same_huge", f"coeffs ({huge} 0.6);\n")
    diff_huge = write("diff_huge", f"coeffs ({huge + 1} 0.5);\n")
    assert C.compare_file(ref_huge, same_huge).ok
    assert not C.compare_file(ref_huge, diff_huge).ok


def test_leading_foamfile_header_position_enforced(tmp_path: Path) -> None:
    """When the reference starts with FoamFile, the candidate must also lead with FoamFile."""
    hdr = "FoamFile { version 2.0; format ascii; class volScalarField; object p; }\n"
    body = (
        "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform 100;\nboundaryField {}\n"
    )
    ref = tmp_path / "ref"
    misplaced = tmp_path / "misplaced"
    reordered = tmp_path / "reordered"
    ref.write_text(hdr + body)
    misplaced.write_text(body + hdr)
    reordered.write_text(
        "// comment\nFoamFile { object p; class volScalarField; format ascii; version 2.0; }\n"
        "boundaryField {}\ndimensions [0 2 -2 0 0 0 0];\ninternalField uniform 100;\n"
    )
    assert not C.compare_file(ref, misplaced).ok
    assert C.compare_file(ref, reordered).ok


def test_compare_lines_occurrence_indexed_masks_and_legacy_fallback() -> None:
    """Occurrence-indexed line masks isolate varying occurrences; ambiguous legacy keys
    on repeated non-volatile lines are refused while volatile d964394 keys still work."""
    g = ["p = 100", "p = 2"]
    cal = C.compare_lines(g, ["p = 100", "p = 3"], calibrating=True)
    assert cal.spreads == {"p = ##1#0": 1.0}
    m = dict.fromkeys(cal.spreads, float("inf"))
    assert not C.compare_lines(g, ["p = 0", "p = 0"], m).ok
    assert C.compare_lines(g, ["p = 100", "p = 0"], m).ok
    assert not C.compare_lines(g, ["p = 0", "p = 0"], {"p = ##0": float("inf")}).ok
    # Verified volatile legacy template still works across repeated lines.
    assert C.compare_lines(
        ["Mesh refined in = 0.1 s.", "Mesh refined in = 0.2 s."],
        ["Mesh refined in = 1.5 s.", "Mesh refined in = 2.5 s."],
        {"stdout Mesh refined in = # s.#0": float("inf")},
        prefix="stdout ",
    ).ok
    assert C.is_valid_masked_key("stdout p = ##1#0")
    assert C.is_valid_masked_key("stdout Memory per-node = (#)#0")
    assert not C.is_valid_masked_key("stdout p = ##0")


def test_sparse_per_index_tolerances_and_legacy_reversal_guard(tmp_path: Path) -> None:
    """Sparse per-index calibration prevents a single varying cell from excusing full-field reversal."""
    h = "FoamFile { version 2.0; format ascii; class scalarField; object T; }\n"
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text(f"{h}100({' '.join(map(str, range(100)))})\n")
    b.write_text(f"{h}100({' '.join(map(str, (10, *range(1, 100))))})\n")
    t = {
        k: 10 * v
        for k, v in C.compare_file(a, b, calibrating=True).spreads.items()
        if v
    }
    assert t == {"/-#1@0": 100.0}
    b.write_text(f"{h}100({' '.join(map(str, reversed(range(100))))})\n")
    assert not C.compare_file(a, b, t).ok
    assert not C.compare_file(a, b, {"/-#1": 100.0}).ok

    # > 4096 varying positions (0..4096 of 16,384) compress into one contiguous run key
    # while leaving stable positions 4097..16383 strict so reversal is rejected.
    a16, b16 = tmp_path / "a16", tmp_path / "b16"
    a16.write_text(f"{h}16384({' '.join(map(str, range(16384)))})\n")
    b16.write_text(
        f"{h}16384({' '.join(str(i + 10 if i < 4097 else i) for i in range(16384))})\n"
    )
    t16 = {
        k: 10 * v
        for k, v in C.compare_file(a16, b16, calibrating=True).spreads.items()
        if v
    }
    assert t16 == {"/-#1@0..4096": 100.0}
    b16.write_text(f"{h}16384({' '.join(map(str, reversed(range(16384))))})\n")
    assert not C.compare_file(a16, b16, t16).ok

    # Mixed magnitude regimes (i < 4097 vary by 10.0, i >= 4097 vary by 0.0001) keep
    # lossless bounds so the 0.0001 tail stays tight and reversal is rejected.
    am, bm = tmp_path / "am", tmp_path / "bm"
    g_vals = [f"{i * 100.0 / 16383:.6f}" for i in range(16384)]
    m_vals = [
        f"{(i * 100.0 / 16383) + (10.0 if i < 4097 else 0.0001):.6f}"
        for i in range(16384)
    ]
    am.write_text(f"{h}16384({' '.join(g_vals)})\n")
    bm.write_text(f"{h}16384({' '.join(m_vals)})\n")
    tm = {
        k: 10 * v
        for k, v in C.compare_file(am, bm, calibrating=True).spreads.items()
        if v
    }
    assert "/-#1" not in tm
    bm.write_text(f"{h}16384({' '.join(reversed(g_vals))})\n")
    assert not C.compare_file(am, bm, tm).ok


def test_structural_list_counts_must_be_exact_integers(tmp_path: Path) -> None:
    """AUD-005 / GRADE-06: Top-level and nested structural list counts must be exact integers
    while non-count table entries and nested floats retain ordinary numeric tolerance."""
    hdr = "FoamFile { version 2.0; format ascii; class labelList; object owner; }\n"
    ref = tmp_path / "ref"
    bad_val = tmp_path / "bad_val"
    bad_float = tmp_path / "bad_float"
    ok_file = tmp_path / "ok"
    ref.write_text(hdr + "100000{0}\n")
    bad_val.write_text(hdr + "99999.0{0}\n")
    bad_float.write_text(hdr + "100000.0{0}\n")
    ok_file.write_text(hdr + "100000{0}\n")

    assert C.compare_file(ref, ok_file).ok
    res_val = C.compare_file(ref, bad_val)
    assert not res_val.ok and "exact list count" in res_val.mismatches[0]
    res_flt = C.compare_file(ref, bad_float)
    assert not res_flt.ok and "exact list count" in res_flt.mismatches[0]

    # Nested faceList counts (Probe #11 / GRADE-06): 4.0, 4.00001, 4e0, and 5 must all fail.
    fhdr = "FoamFile { version 2.0; format ascii; class faceList; object faces; }\n"
    fref = tmp_path / "faces_ref"
    fref.write_text(fhdr + "2(4(0 1 2 3) 4(4 5 6 7))\n")
    for label, body in (
        ("decimal", "2(4.0(0 1 2 3) 4(4 5 6 7))\n"),
        ("frac", "2(4.00001(0 1 2 3) 4(4 5 6 7))\n"),
        ("exp", "2(4e0(0 1 2 3) 4(4 5 6 7))\n"),
        ("off_by_one", "2(5(0 1 2 3) 4(4 5 6 7))\n"),
    ):
        cand = tmp_path / f"faces_{label}"
        cand.write_text(fhdr + body)
        res = C.compare_file(fref, cand)
        assert not res.ok, f"nested count variant {label} must fail"
        assert "exact list count" in res.mismatches[0]

    # Nested sized float list: inner float rounding passes while inner count decimal fails.
    dhdr = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"
    nref = tmp_path / "nested_ref"
    nok = tmp_path / "nested_ok"
    nbad = tmp_path / "nested_bad"
    nref.write_text(dhdr + "lists 2(2(1.25 2.50) 2(3.75 4.00));\n")
    nok.write_text(dhdr + "lists 2(2(1.26 2.50) 2(3.75 4.00));\n")
    nbad.write_text(dhdr + "lists 2(2.0(1.25 2.50) 2(3.75 4.00));\n")
    assert C.compare_file(nref, nok).ok
    assert not C.compare_file(nref, nbad).ok

    # Non-count (time, vector) table entry retains normal integer-vs-decimal tolerance.
    tref = tmp_path / "tbl_ref"
    tok = tmp_path / "tbl_ok"
    tref.write_text(dhdr + "table ((0 (1 2 3)) (1 (4 5 6)));\n")
    tok.write_text(dhdr + "table ((0 (1 2 3)) (1.0 (4 5 6)));\n")
    assert C.compare_file(tref, tok).ok


def test_grade06_printed_sized_list_counts_require_exact_integers() -> None:
    """GRADE-06: Printed sized-list counts (such as setSet box counts and nested printed lists)
    require exact integer tokens while coordinates inside the list retain float tolerance."""
    ref = ["    boxes 1((0 0 0) (0.04 0.04 0.01))"]
    assert C.compare_lines(ref, ref).ok
    # Coordinate rounding (1 ULP in 0.04) still passes when count is exact integer 1.
    assert C.compare_lines(ref, ["    boxes 1((0 0 0) (0.05 0.04 0.01))"]).ok
    # Non-integer or mismatched count tokens MUST fail!
    for bad in (
        "    boxes 1.0((0 0 0) (0.04 0.04 0.01))",
        "    boxes 1.00001((0 0 0) (0.04 0.04 0.01))",
        "    boxes 1e0((0 0 0) (0.04 0.04 0.01))",
        "    boxes 2((0 0 0) (0.04 0.04 0.01))",
        f"    boxes {'9' * 5000}((0 0 0) (0.04 0.04 0.01))",
    ):
        assert not C.compare_lines(ref, [bad]).ok, f"expected failure for {bad!r}"

    # Nested printed sized lists and uniform braced counts also enforce exact integers.
    nested_ref = ["2(4(0 1 2 3) 4(4 5 6 7))", "5{0.12}"]
    assert C.compare_lines(nested_ref, ["2(4(0 1 2 3) 4(4 5 6 7))", "5{0.13}"]).ok
    assert not C.compare_lines(nested_ref, ["2(4.0(0 1 2 3) 4(4 5 6 7))", "5{0.12}"]).ok
    assert not C.compare_lines(nested_ref, ["2(4e0(0 1 2 3) 4(4 5 6 7))", "5{0.12}"]).ok
    assert not C.compare_lines(nested_ref, ["2(4(0 1 2 3) 4(4 5 6 7))", "5.0{0.12}"]).ok


def test_aud011_pi_global_must_match_q_times_pi(tmp_path: Path) -> None:
    """AUD-011: Calibrated `piGlobal` must equal candidate `Q @ pi` (allowing coherent
    independent reseedings while rejecting untransformed `pi` or inverted `-Q @ pi`)."""
    import numpy as np
    from openfoam_verifier import foamfile as ff

    md_dir = (
        Path(__file__).resolve().parent.parent
        / "scripts/generate/cases/options_a/mdFoam_options/0.orig/lagrangian/moleculeCloud"
    )
    q_gold = next(v for k, v in ff.read(md_dir / "Q").entries if k is None)[1].data
    pi_gold = next(v for k, v in ff.read(md_dir / "pi").entries if k is None)[1].data
    n = pi_gold.shape[0]
    base = "0/lagrangian/moleculeCloud"
    ref_files = {
        f"{base}/Q": md_dir / "Q",
        f"{base}/pi": md_dir / "pi",
        f"{base}/piGlobal": md_dir / "piGlobal",
        f"{base}/orientation1": md_dir / "orientation1",
        f"{base}/orientation2": md_dir / "orientation2",
        f"{base}/orientation3": md_dir / "orientation3",
    }
    tols = {
        f"{base}/Q/-#1": 20.0,
        f"{base}/pi/-#1": 2e-32,
        f"{base}/piGlobal/-#1": 2e-32,
    }

    def _header(obj: str) -> str:
        raw = (md_dir / obj).read_text()
        return raw.split(f"\n{n}\n", 1)[0] + f"\n{n}\n"

    def write_cloud(
        folder: Path, q_mat: np.ndarray, pi_arr: np.ndarray, pi_glb: np.ndarray
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        q_flat = q_mat.reshape(n, 9)
        (folder / "Q").write_text(
            _header("Q")
            + "(\n"
            + "\n".join("(" + " ".join(f"{v:.8g}" for v in row) + ")" for row in q_flat)
            + "\n)\n"
        )
        for obj, arr in (
            ("pi", pi_arr),
            ("piGlobal", pi_glb),
            ("orientation1", q_mat[:, :, 0]),
            ("orientation2", q_mat[:, :, 1]),
            ("orientation3", q_mat[:, :, 2]),
        ):
            (folder / obj).write_text(
                _header(obj)
                + "(\n"
                + "\n".join(f"({x:.8g} {y:.8g} {z:.8g})" for x, y, z in arr)
                + "\n)\n"
            )

    rng = np.random.default_rng(123)
    a = rng.normal(size=(n, 3, 3))
    q_new, r_mat = np.linalg.qr(a)
    d = np.sign(np.diagonal(r_mat, axis1=-2, axis2=-1))
    d[d == 0] = 1.0
    q_new = q_new * d[:, None, :]
    neg = np.linalg.det(q_new) < 0
    q_new[neg, :, 0] *= -1.0
    pi_rms = float(np.sqrt(np.mean(pi_gold**2)))
    pi_new = rng.normal(0.0, pi_rms, size=(n, 3))
    pi_glb_new = np.einsum("nij,nj->ni", q_new, pi_new)

    # 1. Coherent reseeded (Q', pi', Q' @ pi') passes all three files.
    c_ok = tmp_path / "ok"
    write_cloud(c_ok, q_new, pi_new, pi_glb_new)
    for rel in (f"{base}/Q", f"{base}/pi", f"{base}/piGlobal"):
        res = C.compare_file(
            ref_files[rel],
            c_ok / rel.rsplit("/", 1)[-1],
            tols,
            prefix=rel,
            ref_files=ref_files,
        )
        assert res.ok, (rel, res.mismatches)

    # 2. Untransformed piGlobal = pi MUST fail.
    c_unrot = tmp_path / "unrot"
    write_cloud(c_unrot, q_new, pi_new, pi_new)
    res_unrot = C.compare_file(
        ref_files[f"{base}/piGlobal"],
        c_unrot / "piGlobal",
        tols,
        prefix=f"{base}/piGlobal",
        ref_files=ref_files,
    )
    assert not res_unrot.ok
    assert "Q @ pi" in res_unrot.mismatches[0]

    # 3. Inverted piGlobal = -Q @ pi MUST fail (both with new seed and gold Q).
    c_inv = tmp_path / "inv"
    write_cloud(c_inv, q_new, pi_new, -pi_glb_new)
    res_inv = C.compare_file(
        ref_files[f"{base}/piGlobal"],
        c_inv / "piGlobal",
        tols,
        prefix=f"{base}/piGlobal",
        ref_files=ref_files,
    )
    assert not res_inv.ok
    assert "Q @ pi" in res_inv.mismatches[0]

    c_inv_gold = tmp_path / "inv_gold"
    q_gold_mat = q_gold.reshape(n, 3, 3)
    write_cloud(
        c_inv_gold, q_gold_mat, pi_gold, -np.einsum("nij,nj->ni", q_gold_mat, pi_gold)
    )
    res_inv_g = C.compare_file(
        ref_files[f"{base}/piGlobal"],
        c_inv_gold / "piGlobal",
        tols,
        prefix=f"{base}/piGlobal",
        ref_files=ref_files,
    )
    assert not res_inv_g.ok
