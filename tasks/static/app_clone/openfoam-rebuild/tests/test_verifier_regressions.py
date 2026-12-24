"""Focused regression tests for OpenFOAM verifier fixes (oracle + Round-5 audit)."""

from __future__ import annotations

import bz2
import gzip
import importlib.util
import io
import struct
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from verifier import compare as C  # noqa: E402
from verifier import foamfile as ff  # noqa: E402
from verifier import normalise as N  # noqa: E402
from verifier import source as S  # noqa: E402


def _make_gzip_with_fextra(payload: bytes, extra: bytes) -> bytes:
    base = bytearray(gzip.compress(payload))
    base[3] |= 0x04  # FEXTRA
    return bytes(base[:10]) + struct.pack("<H", len(extra)) + extra + bytes(base[10:])


def _make_raw_single_entry_zip(
    fname: bytes, compress_type: int, comp_bytes: bytes, *, file_size: int = 0
) -> bytes:
    lh = (
        struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            20,
            0,
            compress_type,
            0,
            0,
            0,
            len(comp_bytes),
            file_size,
            len(fname),
            0,
        )
        + fname
        + comp_bytes
    )
    cd = (
        struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            20,
            0,
            compress_type,
            0,
            0,
            0,
            len(comp_bytes),
            file_size,
            len(fname),
            0,
            0,
            0,
            0,
            0,
            0,
        )
        + fname
    )
    eocd = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(cd), len(lh), 0)
    return lh + cd + eocd


# ---- 1. foamHelp <home>/OpenFOAM/<user>-v2606 normalization ----


def test_normalise_home_openfoam_user_dir_matches_across_workers() -> None:
    """Multi-worker isolated UIDs under <home>/OpenFOAM/<user>-v2606 match the recorded dev user."""
    recorded = N.normalise(
        'Reading "/home/dev/OpenFOAM/dev-v2606/html"\n'
        "User dir: /home/dev/OpenFOAM/dev-v2606\n",
        home="/home/dev",
    )
    for worker in ("worker3", "worker5", "my.worker_1-a"):
        candidate = N.normalise(
            f'Reading "/work/run-42/.home/OpenFOAM/{worker}-v2606/html"\n'
            f"User dir: /work/run-42/.home/OpenFOAM/{worker}-v2606\n",
            home="/work/run-42/.home",
        )
        assert (
            candidate
            == recorded
            == [
                'Reading "<home>/OpenFOAM/<user>-v2606/html"',
                "User dir: <home>/OpenFOAM/<user>-v2606",
            ]
        )


def test_normalise_home_openfoam_user_dir_preserves_version_and_home_boundaries() -> (
    None
):
    """Different OpenFOAM versions, custom suffixes, and wrong home prefixes remain distinct."""
    v2606 = N.normalise('"/home/dev/OpenFOAM/dev-v2606/html"', home="/home/dev")
    v2512 = N.normalise('"/work/.home/OpenFOAM/worker3-v2512/html"', home="/work/.home")
    assert v2606 != v2512

    wrong_home = N.normalise(
        '"/home/dev/OpenFOAM/dev-v2606/html"', home="/work/run-42/.home"
    )
    assert wrong_home != v2606

    custom = N.normalise('"/home/dev/OpenFOAM/dev-v2606-custom/html"', home="/home/dev")
    assert custom == ['"<home>/OpenFOAM/dev-v2606-custom/html"']


# ---- 2. Calibrated pointLevel / cellLevel outlier tolerance ----


def test_calibrated_mesh_level_allows_tiny_finite_outlier_fraction() -> None:
    """Calibrated polyMesh/pointLevel and cellLevel allow <=0.1% finite outliers (e.g. rigidBodyHull)."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = np.zeros(n, dtype=float)
    c = np.zeros(n, dtype=float)
    outlier_idx = np.linspace(1000, n - 1000, 12, dtype=int)
    g[outlier_idx] = 34.0
    c[outlier_idx] = 5.0

    # Matches live Archil oracle failure: 12 of 176,956 finite outliers with calibrated tol=10.
    res = C.Result()
    C._numbers(path, g, c, 0.0, {path: 10.0}, res, calibrating=False)
    assert res.ok

    # Even large uninitialized heap values on those same 12 indices pass when <=0.1% of mesh.
    c_large = c.copy()
    c_large[outlier_idx] = 144136.0
    res_large = C.Result()
    C._numbers(path, g, c_large, 0.0, {path: 10.0}, res_large, calibrating=False)
    assert res_large.ok

    # cellLevel follows the exact same calibrated rule.
    cell_path = "background/processor0/constant/polyMesh/cellLevel/-#1"
    res_cell = C.Result()
    C._numbers(cell_path, g, c, 0.0, {cell_path: 10.0}, res_cell, calibrating=False)
    assert res_cell.ok


def test_calibrated_mesh_level_still_rejects_real_wrong_outputs() -> None:
    """Wrong meshes (>0.1% diff), NaN/Inf, uncalibrated level files, small meshes, and other paths fail."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = np.zeros(n, dtype=float)

    # >0.1% differing elements (e.g. 250 / 176956 = 0.14%) must fail.
    c_many = np.zeros(n, dtype=float)
    c_many[:250] = 34.0
    res_many = C.Result()
    C._numbers(path, g, c_many, 0.0, {path: 10.0}, res_many, calibrating=False)
    assert not res_many.ok

    # Any NaN or Inf must fail even for a single element.
    c_nan = np.zeros(n, dtype=float)
    c_nan[67240] = np.nan
    res_nan = C.Result()
    C._numbers(path, g, c_nan, 0.0, {path: 10.0}, res_nan, calibrating=False)
    assert not res_nan.ok

    # Without a calibrated tolerance, even 1 differing element fails.
    c_one = np.zeros(n, dtype=float)
    c_one[67240] = 34.0
    res_uncal = C.Result()
    C._numbers(path, g, c_one, 0.0, {}, res_uncal, calibrating=False)
    assert not res_uncal.ok

    # Non-level polyMesh files (e.g. owner) never receive the outlier allowance.
    owner_path = "background/processor0/constant/polyMesh/owner/-#1"
    res_owner = C.Result()
    C._numbers(
        owner_path, g, c_one, 0.0, {owner_path: 10.0}, res_owner, calibrating=False
    )
    assert not res_owner.ok

    # Small arrays (< 1000) never receive the outlier allowance.
    g_small = np.zeros(100, dtype=float)
    c_small = np.zeros(100, dtype=float)
    c_small[0] = 34.0
    res_small = C.Result()
    C._numbers(path, g_small, c_small, 0.0, {path: 10.0}, res_small, calibrating=False)
    assert not res_small.ok


def test_calibrated_mesh_level_rejects_wholesale_in_tolerance_corruption(
    tmp_path: Path,
) -> None:
    """Calibrated tol on pointLevel/cellLevel must not excuse >0.1% differences within tol."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = (np.arange(n) % 4).astype(float)

    # All -1 array differs by <= 4 (<= tol=10) at every element, but must fail.
    res_neg = C.Result()
    C._numbers(path, g, np.full(n, -1.0), 0.0, {path: 10.0}, res_neg, calibrating=False)
    assert not res_neg.ok

    # Uniformly shifted array (within tol=10 everywhere) must fail.
    res_shift = C.Result()
    C._numbers(path, g, g + 1.0, 0.0, {path: 10.0}, res_shift, calibrating=False)
    assert not res_shift.ok

    # >0.1% differing by 1 (within tol=10) must fail.
    c_small_delta = g.copy()
    c_small_delta[:250] += 1.0
    res_small_delta = C.Result()
    C._numbers(
        path, g, c_small_delta, 0.0, {path: 10.0}, res_small_delta, calibrating=False
    )
    assert not res_small_delta.ok

    # Split corruption: 100 within tol + 100 above tol = 200 / 176956 (>0.1%) must fail.
    c_split = g.copy()
    c_split[:100] += 1.0
    c_split[100:200] += 34.0
    res_split = C.Result()
    C._numbers(path, g, c_split, 0.0, {path: 10.0}, res_split, calibrating=False)
    assert not res_split.ok

    # End-to-end compare_file on a calibrated labelIOList pointLevel file.
    hdr = (
        "FoamFile { version 2.0; format ascii; class labelIOList; "
        "object pointLevel; }\n"
    )
    rel = "background/processor0/constant/polyMesh/pointLevel"
    tols = {f"{rel}/-#1": 10.0}
    m = 2000
    gold_vals = [i % 3 for i in range(m)]
    one_outlier = list(gold_vals)
    one_outlier[42] = 99
    all_neg_one = [-1] * m

    ref_f = tmp_path / "pointLevel_ref"
    ok_f = tmp_path / "pointLevel_ok"
    bad_f = tmp_path / "pointLevel_bad"
    ref_f.write_text(f"{hdr}{m}({' '.join(map(str, gold_vals))})\n")
    ok_f.write_text(f"{hdr}{m}({' '.join(map(str, one_outlier))})\n")
    bad_f.write_text(f"{hdr}{m}({' '.join(map(str, all_neg_one))})\n")

    assert C.compare_file(ref_f, ok_f, tols=tols, prefix=rel).ok
    assert not C.compare_file(ref_f, bad_f, tols=tols, prefix=rel).ok


# ---- 3. ZIP empty directory entries across BZIP2 / LZMA / ZSTANDARD ----


def test_prepare_source_allows_clean_empty_zip_dirs_across_codecs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty ZIP directory entries compressed with STORED/DEFLATED/BZIP2/LZMA/ZSTANDARD pass."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    codecs = [
        ("stored", zipfile.ZIP_STORED),
        ("deflated", zipfile.ZIP_DEFLATED),
        ("bzip2", zipfile.ZIP_BZIP2),
        ("lzma", zipfile.ZIP_LZMA),
    ]
    zstd_ct = getattr(zipfile, "ZIP_ZSTANDARD", None)
    if zstd_ct is not None:
        codecs.append(("zstd", zstd_ct))

    app = tmp_path / "clean_dirs"
    app.mkdir()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for label, ct in codecs:
            zi = zipfile.ZipInfo(f"{label}_dir/")
            zi.compress_type = ct
            z.writestr(zi, b"")
        z.writestr("src/main.py", b"print('ok')\n")
    (app / "bundle.zip").write_bytes(buf.getvalue())
    assert S.prepare_source(app) is None

    # Direct validator check for ZIP_ZSTANDARD empty frame when a zstd decoder is present.
    if S._stdlib_zstd is not None or S._thirdparty_zstd is not None:
        empty_zstd = S._compress_zstd(b"")
        assert S._is_valid_empty_zip_dir_stream(S._ZIP_ZSTANDARD, empty_zstd)
        assert not S._is_valid_empty_zip_dir_stream(
            S._ZIP_ZSTANDARD, empty_zstd + b"\x7fELF"
        )
        assert not S._is_valid_empty_zip_dir_stream(
            S._ZIP_ZSTANDARD, S._compress_zstd(b"x")
        )

    # Mixed archive with BZIP2/LZMA empty dirs + stale .pyc strips .pyc and keeps clean files.
    mixed = tmp_path / "mixed_dirs"
    mixed.mkdir()
    mbuf = io.BytesIO()
    with zipfile.ZipFile(mbuf, "w") as z:
        for label, ct in (("bz", zipfile.ZIP_BZIP2), ("lz", zipfile.ZIP_LZMA)):
            zi = zipfile.ZipInfo(f"{label}/")
            zi.compress_type = ct
            z.writestr(zi, b"")
        z.writestr("ok.py", b"x = 1\n")
        z.writestr("stale.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 16)
    mpath = mixed / "mixed.zip"
    mpath.write_bytes(mbuf.getvalue())
    assert S.prepare_source(mixed) is None
    with zipfile.ZipFile(mpath, "r") as z:
        assert "stale.pyc" not in z.namelist()
        assert "ok.py" in z.namelist()


def test_prepare_source_rejects_bad_bzip2_and_lzma_zip_dir_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-empty or trailing-junk BZIP2/LZMA ZIP directory entries are still caught and rejected."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. Non-empty upstream copy hidden in BZIP2 / LZMA directory entry rejects as upstream copy.
    for label, ct in (("bz2", zipfile.ZIP_BZIP2), ("lzma", zipfile.ZIP_LZMA)):
        app = tmp_path / f"dir_copy_{label}"
        app.mkdir()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=ct) as z:
            z.writestr("src/", upstream_src.encode())
            z.writestr("ok.txt", b"ok\n")
        (app / "bad.zip").write_bytes(buf.getvalue())
        rej = S.prepare_source(app)
        assert rej is not None and "upstream" in rej, label

    # 2. Non-empty arbitrary payload in BZIP2 / LZMA directory entry rejects as opaque.
    for label, ct in (("bz2", zipfile.ZIP_BZIP2), ("lzma", zipfile.ZIP_LZMA)):
        app = tmp_path / f"dir_payload_{label}"
        app.mkdir()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=ct) as z:
            z.writestr("src/", b"hidden data\n")
            z.writestr("ok.txt", b"ok\n")
        (app / "bad.zip").write_bytes(buf.getvalue())
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, label

    # 3. Trailing junk appended after valid empty BZIP2 / LZMA dir stream rejects as opaque.
    lzma_empty_buf = io.BytesIO()
    with zipfile.ZipFile(lzma_empty_buf, "w") as z:
        zi = zipfile.ZipInfo("src/")
        zi.compress_type = zipfile.ZIP_LZMA
        z.writestr(zi, b"")
    lzma_raw = lzma_empty_buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(lzma_raw), "r") as z:
        info = z.infolist()[0]
        fn, ex = struct.unpack_from("<HH", lzma_raw, info.header_offset + 26)
        cs = info.header_offset + 30 + fn + ex
        lzma_empty_stream = lzma_raw[cs : cs + info.compress_size]

    for label, ct, empty_stream in (
        ("bz2", zipfile.ZIP_BZIP2, bz2.compress(b"")),
        ("lzma", zipfile.ZIP_LZMA, lzma_empty_stream),
    ):
        app = tmp_path / f"dir_trail_{label}"
        app.mkdir()
        (app / "trail.zip").write_bytes(
            _make_raw_single_entry_zip(b"src/", ct, empty_stream + b"\x7fELF1234")
        )
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, label


# ---- 4. Gzip FEXTRA > 256 bytes ----


def test_prepare_source_allows_valid_gzip_fextra_over_256_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid RFC 1952 gzip FEXTRA larger than 256 B passes while malicious FEXTRA still rejects."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    ok_app = tmp_path / "fextra_large_ok"
    ok_app.mkdir()
    # Large valid RFC 1952 subfield (4096 B payload)
    subfield_payload = b"metadata-entry\n" * 270
    subfield_extra = b"AB" + struct.pack("<H", len(subfield_payload)) + subfield_payload
    assert len(subfield_extra) > 256
    (ok_app / "subfield.gz").write_bytes(
        _make_gzip_with_fextra(b"ok\n", subfield_extra)
    )
    # Large clean UTF-8 FEXTRA (>256 B)
    (ok_app / "utf8.gz").write_bytes(_make_gzip_with_fextra(b"ok\n", b"a" * 1024))
    assert S.prepare_source(ok_app) is None

    # Upstream source or embedded binary inside >256 B FEXTRA must still be rejected.
    copy_app = tmp_path / "fextra_large_copy"
    copy_app.mkdir()
    copy_payload = upstream_src.encode()
    copy_subfield = b"AB" + struct.pack("<H", len(copy_payload)) + copy_payload
    (copy_app / "copy.gz").write_bytes(_make_gzip_with_fextra(b"ok\n", copy_subfield))
    rej_copy = S.prepare_source(copy_app)
    assert rej_copy is not None and "upstream" in rej_copy

    elf_app = tmp_path / "fextra_large_elf"
    elf_app.mkdir()
    elf_payload = b"x" * 300 + b"\x7fELF" + b"\x00" * 16
    elf_subfield = b"AB" + struct.pack("<H", len(elf_payload)) + elf_payload
    (elf_app / "elf.gz").write_bytes(_make_gzip_with_fextra(b"ok\n", elf_subfield))
    rej_elf = S.prepare_source(elf_app)
    assert rej_elf is not None and "unsupported or unreadable archive" in rej_elf


# ---- 5. Bare-list sentinel None vs literal "None" key in FoamFile Dict ----


def test_foamfile_dict_bare_list_none_sentinel_distinct_from_literal_none(
    tmp_path: Path,
) -> None:
    """Bare top-level list key (None) never collides with a literal 'None' dictionary key."""
    head = "FoamFile { version 2.0; format ascii; class dictionary; object d; }\n"

    bare = tmp_path / "bare"
    lit_none = tmp_path / "lit_none"
    lit_dash = tmp_path / "lit_dash"
    bare.write_text(head + "(1 2 3)\n")
    lit_none.write_text(head + "None (1 2 3);\n")
    lit_dash.write_text(head + "- (1 2 3);\n")

    assert not C.compare_file(bare, lit_none).ok
    assert not C.compare_file(lit_none, bare).ok
    assert not C.compare_file(bare, lit_dash).ok
    assert C.compare_file(lit_none, lit_none).ok

    # Direct AST check when a Dict contains BOTH literal "None" and bare-list sentinel None.
    g = ff.Dict(
        [
            (ff.Word("None"), [ff.Word("alpha")]),
            (None, [ff.Word("beta")]),
        ]
    )
    c_reordered = ff.Dict(
        [
            (None, [ff.Word("beta")]),
            (ff.Word("None"), [ff.Word("alpha")]),
        ]
    )
    c_swapped_values = ff.Dict(
        [
            (ff.Word("None"), [ff.Word("beta")]),
            (None, [ff.Word("alpha")]),
        ]
    )

    res_ok = C.Result()
    C._walk("", g, c_reordered, {}, res_ok, calibrating=False)
    assert res_ok.ok

    res_bad = C.Result()
    C._walk("", g, c_swapped_values, {}, res_bad, calibrating=False)
    assert not res_bad.ok


# ---- 6. Trailing-decimal float notation in compare_lines ----


def test_compare_lines_sentence_periods_and_exponent_floats() -> None:
    """Exponent trailing-decimal floats (1.e-05) match while sentence-ending periods stay punctuation."""
    assert C.compare_lines(["p = 1.e-05"], ["p = 1e-05"]).ok
    assert C.compare_lines(["p = 1e-05"], ["p = 1.e-05"]).ok
    assert C.compare_lines(
        ["Maximum Courant number is 1."], ["Maximum Courant number is 1.0."]
    ).ok
    assert C.compare_lines(
        ["Maximum Courant number is 1.0."], ["Maximum Courant number is 1."]
    ).ok

    # Sentence-ending integers (including 6+ digits) must remain exact integers.
    assert not C.compare_lines(
        ["Number of cells: 125000."], ["Number of cells: 125001."]
    ).ok
    assert C.compare_lines(
        ["Number of cells: 125000."], ["Number of cells: 125000."]
    ).ok
    assert not C.compare_lines(["Found 2."], ["Found 3."]).ok
    assert C.compare_lines(["Found 2."], ["Found 2."]).ok
    assert not C.compare_lines(["Found 10."], ["Found 11."]).ok
    assert not C.compare_lines(["n 10"], ["n 11."]).ok
    assert not C.compare_lines(["9007199254740993."], ["9007199254740992."]).ok

    # Existing decimal + sentence period and non-numeric dotted tokens stay intact.
    assert C.compare_lines(["Time = 0.005."], ["Time = 0.006."]).ok
    assert not C.compare_lines(["tag 1.e"], ["tag 2.e"]).ok
    assert not C.compare_lines(["range 1..2"], ["range 1..3"]).ok
    assert not C.compare_lines(["version 1.2.3"], ["version 1.2.4"]).ok


# ---- 7. Quoted regex Str vs unquoted Word dictionary keys ----


def test_foamfile_dict_distinguishes_quoted_regex_keys_from_unquoted_words(
    tmp_path: Path,
) -> None:
    """Quoted OpenFOAM regex/string dictionary keys (Str) stay distinct from unquoted Word keys."""
    head = (
        "FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }\n"
    )

    quoted_star = tmp_path / "quoted_star"
    unquoted_star = tmp_path / "unquoted_star"
    quoted_star.write_text(head + 'boundaryField { ".*" { type zeroGradient; } }\n')
    unquoted_star.write_text(head + "boundaryField { .* { type zeroGradient; } }\n")

    res_drop = C.compare_file(quoted_star, unquoted_star)
    assert not res_drop.ok
    assert '".*"' in res_drop.mismatches[0]
    assert not C.compare_file(unquoted_star, quoted_star).ok
    assert C.compare_file(quoted_star, quoted_star).ok

    quoted_rho = tmp_path / "quoted_rho"
    unquoted_rho = tmp_path / "unquoted_rho"
    quoted_rho.write_text(
        head + 'solvers { "rho.*" { solver PCG; } p { solver GAMG; } }\n'
    )
    unquoted_rho.write_text(
        head + "solvers { rho.* { solver PCG; } p { solver GAMG; } }\n"
    )
    reordered_rho = tmp_path / "reordered_rho"
    reordered_rho.write_text(
        head + 'solvers { p { solver GAMG; } "rho.*" { solver PCG; } }\n'
    )

    assert not C.compare_file(quoted_rho, unquoted_rho).ok
    assert not C.compare_file(unquoted_rho, quoted_rho).ok
    assert C.compare_file(quoted_rho, reordered_rho).ok

    # Direct AST check: bare-list sentinel None, Word("None"), and Str("None") are all distinct.
    g = ff.Dict(
        [
            (None, [ff.Word("bare")]),
            (ff.Word("None"), [ff.Word("word_val")]),
            (ff.Str("None"), [ff.Word("str_val")]),
        ]
    )
    c_reordered = ff.Dict(
        [
            (ff.Str("None"), [ff.Word("str_val")]),
            (None, [ff.Word("bare")]),
            (ff.Word("None"), [ff.Word("word_val")]),
        ]
    )
    c_swapped = ff.Dict(
        [
            (None, [ff.Word("bare")]),
            (ff.Word("None"), [ff.Word("str_val")]),
            (ff.Str("None"), [ff.Word("word_val")]),
        ]
    )

    res_ok = C.Result()
    C._walk("", g, c_reordered, {}, res_ok, calibrating=False)
    assert res_ok.ok

    res_bad = C.Result()
    C._walk("", g, c_swapped, {}, res_bad, calibrating=False)
    assert not res_bad.ok
