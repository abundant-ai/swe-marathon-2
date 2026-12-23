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
