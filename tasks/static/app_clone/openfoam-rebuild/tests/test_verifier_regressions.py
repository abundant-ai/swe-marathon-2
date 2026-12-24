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

from verifier import compare as C
from verifier import foamfile as ff
from verifier import normalise as N
from verifier import source as S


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


# ---- 8. Decomposed pointLevel / cellLevel defined-index masking ----


def _bin_label_list(obj: str, vals: np.ndarray) -> bytes:
    arr = np.asarray(vals, dtype="<i4")
    hdr = (
        b"FoamFile\n{\n    version     2.0;\n    format      binary;\n"
        b"    class       labelIOList;\n"
        b'    arch        "LSB;label=32;scalar=64";\n'
        + f"    object      {obj};\n".encode()
        + b"}\n"
    )
    return hdr + f"{len(arr)}(".encode() + arr.tobytes() + b")\n"


def _ascii_label_list(obj: str, vals: list[int] | np.ndarray) -> str:
    hdr = (
        f"FoamFile {{ version 2.0; format ascii; class labelIOList; object {obj}; }}\n"
    )
    return f"{hdr}{len(vals)}({' '.join(str(int(v)) for v in vals)})\n"


def test_decomposed_mesh_level_defined_mask_rigidbodyhull_and_variants(
    tmp_path: Path,
) -> None:
    """Decomposed pointLevel/cellLevel require exact match on defined ProcAddressing indices
    and allow arbitrary finite labels on undefined indices (>= len(parent_level))."""
    # 1. Exact rigidBodyHull/processor0 dimensions in binary: 67,237 defined + 109,719 undefined.
    n_parent = 67_237
    n_proc = 176_956
    rng = np.random.default_rng(123)
    parent_levels = rng.integers(0, 5, size=n_parent, dtype=np.int32)
    addr = np.empty(n_proc, dtype=np.int32)
    addr[:n_parent] = np.arange(n_parent, dtype=np.int32)
    addr[n_parent:] = np.arange(n_parent, n_proc, dtype=np.int32)  # >= n_parent

    gold_levels = np.empty(n_proc, dtype=np.int32)
    gold_levels[:n_parent] = parent_levels[addr[:n_parent]]
    gold_levels[n_parent:] = rng.integers(-5, 200_000, size=n_proc - n_parent)

    ref_dir = tmp_path / "ref_rbh"
    cand_dir = tmp_path / "cand_rbh"
    p_parent = ref_dir / "background/constant/polyMesh"
    p_proc = ref_dir / "background/processor0/constant/polyMesh"
    c_proc = cand_dir / "background/processor0/constant/polyMesh"
    p_parent.mkdir(parents=True)
    p_proc.mkdir(parents=True)
    c_proc.mkdir(parents=True)

    (p_parent / "pointLevel").write_bytes(_bin_label_list("pointLevel", parent_levels))
    (p_proc / "pointProcAddressing").write_bytes(
        _bin_label_list("pointProcAddressing", addr)
    )
    (p_proc / "pointLevel").write_bytes(_bin_label_list("pointLevel", gold_levels))

    rel = "background/processor0/constant/polyMesh/pointLevel"
    tols = {f"{rel}/-#1": 10.0}

    # Legitimate oracle/candidate: exact on all 67,237 defined entries, totally different finite
    # ints (all -1 or all 0) on all 109,719 undefined entries (>62% of array).
    cand_ok = gold_levels.copy()
    cand_ok[n_parent:] = -1
    (c_proc / "pointLevel").write_bytes(_bin_label_list("pointLevel", cand_ok))
    assert C.compare_file(
        p_proc / "pointLevel", c_proc / "pointLevel", tols=tols, prefix=rel
    ).ok
    # Passes even when uncalibrated (tols={}) and when called with empty prefix!
    assert C.compare_file(
        p_proc / "pointLevel", c_proc / "pointLevel", tols={}, prefix=rel
    ).ok
    assert C.compare_file(p_proc / "pointLevel", c_proc / "pointLevel").ok

    # Even 1 wrong defined entry (off by 1, well within tol=10.0) MUST fail!
    cand_one_bad = cand_ok.copy()
    cand_one_bad[42] ^= 1
    (c_proc / "pointLevel").write_bytes(_bin_label_list("pointLevel", cand_one_bad))
    res_one_bad = C.compare_file(
        p_proc / "pointLevel", c_proc / "pointLevel", tols=tols, prefix=rel
    )
    assert not res_one_bad.ok
    assert "1 of 67237 defined" in res_one_bad.mismatches[0]

    # Wholesale corruption (all -1) MUST fail!
    (c_proc / "pointLevel").write_bytes(
        _bin_label_list("pointLevel", np.full(n_proc, -1, dtype=np.int32))
    )
    assert not C.compare_file(
        p_proc / "pointLevel", c_proc / "pointLevel", tols=tols, prefix=rel
    ).ok

    # 2. ASCII cellLevel + cellProcAddressing + gzip + uniform parent N{0} via compare_tree.
    ref_tree = tmp_path / "ref_tree"
    cand_tree = tmp_path / "cand_tree"
    (ref_tree / "constant/polyMesh").mkdir(parents=True)
    (ref_tree / "processor4/constant/polyMesh").mkdir(parents=True)
    (cand_tree / "processor4/constant/polyMesh").mkdir(parents=True)

    n_cell_parent = 1200
    n_cell_proc = 2000
    cell_addr = np.concatenate(
        [np.arange(n_cell_parent), np.arange(n_cell_parent, n_cell_proc)]
    )
    cell_gold = np.concatenate(
        [np.zeros(n_cell_parent, dtype=int), np.full(800, 612, dtype=int)]
    )
    cell_cand = np.concatenate(
        [np.zeros(n_cell_parent, dtype=int), np.full(800, -1, dtype=int)]
    )
    uniform_hdr = (
        "FoamFile { version 2.0; format ascii; class labelIOList; object cellLevel; }\n"
    )
    (ref_tree / "constant/polyMesh/cellLevel.gz").write_bytes(
        gzip.compress(f"{uniform_hdr}{n_cell_parent}{{0}}\n".encode())
    )
    (ref_tree / "processor4/constant/polyMesh/cellProcAddressing.gz").write_bytes(
        gzip.compress(_ascii_label_list("cellProcAddressing", cell_addr).encode())
    )
    (ref_tree / "processor4/constant/polyMesh/cellLevel.gz").write_bytes(
        gzip.compress(_ascii_label_list("cellLevel", cell_gold).encode())
    )
    (cand_tree / "processor4/constant/polyMesh/cellLevel.gz").write_bytes(
        gzip.compress(_ascii_label_list("cellLevel", cell_cand).encode())
    )
    cell_rel = "processor4/constant/polyMesh/cellLevel.gz"
    assert C.compare_tree(ref_tree, cand_tree, files=[cell_rel]).ok

    # Non-integer / float / overflow int at an undefined position MUST fail!
    bad_float_txt = _ascii_label_list("cellLevel", cell_cand).replace(" -1)", " 1.5)")
    (cand_tree / "processor4/constant/polyMesh/cellLevel.gz").write_bytes(
        gzip.compress(bad_float_txt.encode())
    )
    assert not C.compare_tree(ref_tree, cand_tree, files=[cell_rel]).ok

    bad_big_txt = _ascii_label_list("cellLevel", cell_cand).replace(
        " -1)", f" {2**100})"
    )
    (cand_tree / "processor4/constant/polyMesh/cellLevel.gz").write_bytes(
        gzip.compress(bad_big_txt.encode())
    )
    assert not C.compare_tree(ref_tree, cand_tree, files=[cell_rel]).ok


def test_recorded_check_uses_trusted_ref_files_for_decomposed_pointlevel(
    tmp_path: Path,
) -> None:
    """recorded.check resolves pointProcAddressing & parent pointLevel from trusted dataset blobs,
    not candidate-controlled files, and refuses to mask if gold diverges from parent[addr]."""
    import hashlib

    from verifier import recorded as R

    store_dir = tmp_path / "files"

    def put(data: bytes) -> str:
        h = hashlib.sha256(data).hexdigest()
        (store_dir / h[:2]).mkdir(parents=True, exist_ok=True)
        (store_dir / h[:2] / h).write_bytes(data)
        return h

    parent_vals = [i % 4 for i in range(500)]
    addr_vals = list(range(500)) + list(range(500, 1500))  # 1000 of 1500 undefined
    gold_vals = [parent_vals[i] for i in range(500)] + [144136] * 1000
    cand_ok_vals = [parent_vals[i] for i in range(500)] + [-1] * 1000
    cand_bad_vals = list(cand_ok_vals)
    cand_bad_vals[10] = (cand_bad_vals[10] + 1) % 4

    rel_parent = "constant/polyMesh/pointLevel"
    rel_addr = "processor1/constant/polyMesh/pointProcAddressing"
    rel_level = "processor1/constant/polyMesh/pointLevel"

    h_parent = put(_ascii_label_list("pointLevel", parent_vals).encode())
    h_addr = put(_ascii_label_list("pointProcAddressing", addr_vals).encode())
    h_gold = put(_ascii_label_list("pointLevel", gold_vals).encode())

    # 1. Legitimate replay with content-addressed blobs passes despite 66.7% undefined diffs.
    out_ok_addr = tmp_path / "ok_addr"
    out_ok_lvl = tmp_path / "ok_lvl"
    out_ok_addr.write_text(_ascii_label_list("pointProcAddressing", addr_vals))
    out_ok_lvl.write_text(_ascii_label_list("pointLevel", cand_ok_vals))

    prog_ok = tmp_path / "prog_ok.sh"
    prog_ok.write_text(
        "#!/bin/bash\n"
        "mkdir -p processor1/constant/polyMesh\n"
        f"cp {out_ok_addr} {rel_addr}\n"
        f"cp {out_ok_lvl} {rel_level}\n"
    )
    prog_ok.chmod(0o755)

    rec = R.Record(
        command={
            "root": "/tmp/case",
            "cwd": ".",
            "program": str(prog_ok),
            "args": [],
            "host": "rec",
            "home": "/home/dev",
        },
        input={rel_parent: h_parent},
        output={rel_addr: h_addr, rel_level: h_gold},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda h: str(store_dir / h[:2] / h),
    )
    run = R.Run(
        rec,
        R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=10.0),
        work_root=str(tmp_path),
    )
    try:
        checks = R.check(run, tols={f"{rel_level}/-#1": 10.0})
        assert checks["exit"].ok
        assert checks["files"].ok
        assert checks[f"file {rel_addr}"].ok
        assert checks[f"file {rel_level}"].ok
    finally:
        run.close()

    # 2. Tampering with candidate pointProcAddressing cannot widen mask on pointLevel.
    tampered_addr = tmp_path / "tampered_addr"
    bad_lvl = tmp_path / "bad_lvl"
    tampered_addr.write_text(_ascii_label_list("pointProcAddressing", [999999] * 1500))
    bad_lvl.write_text(_ascii_label_list("pointLevel", cand_bad_vals))

    prog_tamper = tmp_path / "prog_tamper.sh"
    prog_tamper.write_text(
        "#!/bin/bash\n"
        "mkdir -p processor1/constant/polyMesh\n"
        f"cp {tampered_addr} {rel_addr}\n"
        f"cp {bad_lvl} {rel_level}\n"
    )
    prog_tamper.chmod(0o755)

    rec_tamper = R.Record(
        command={**rec.command, "program": str(prog_tamper)},
        input=rec.input,
        output=rec.output,
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=rec.blob,
    )
    run_t = R.Run(
        rec_tamper,
        R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=10.0),
        work_root=str(tmp_path),
    )
    try:
        checks_t = R.check(run_t, tols={f"{rel_level}/-#1": 10.0})
        assert not checks_t[f"file {rel_addr}"].ok
        assert not checks_t[f"file {rel_level}"].ok
    finally:
        run_t.close()

    # 3. If gold[defined] does NOT match parent[addr[defined]] (e.g. post-decompose refinement),
    # mask is NOT applied and uncalibrated diffs still fail.
    refined_gold = list(gold_vals)
    refined_gold[0] += 1
    ref_dir = tmp_path / "refined_ref"
    cand_dir = tmp_path / "refined_cand"
    (ref_dir / "constant/polyMesh").mkdir(parents=True)
    (ref_dir / "processor1/constant/polyMesh").mkdir(parents=True)
    (cand_dir / "processor1/constant/polyMesh").mkdir(parents=True)
    (ref_dir / rel_parent).write_text(_ascii_label_list("pointLevel", parent_vals))
    (ref_dir / rel_addr).write_text(_ascii_label_list("pointProcAddressing", addr_vals))
    (ref_dir / rel_level).write_text(_ascii_label_list("pointLevel", refined_gold))
    refined_cand = list(refined_gold)
    refined_cand[1000] = -1
    (cand_dir / rel_level).write_text(_ascii_label_list("pointLevel", refined_cand))
    assert not C.compare_tree(ref_dir, cand_dir, files=[rel_level]).ok


# ---- 9. Calibrated float-array collapse guard (mdInitialise & redistributePar phi) ----


def _random_so3_batch(rng: np.random.Generator, n: int) -> np.ndarray:
    """Generate `n` uniformly distributed 3x3 proper rotation matrices flattened to (n, 9)."""
    a = rng.standard_normal((n, 3, 3))
    q, r = np.linalg.qr(a)
    signs = np.sign(np.diagonal(r, axis1=-2, axis2=-1))
    signs[signs == 0] = 1.0
    q *= signs[:, None, :]
    det = np.linalg.det(q)
    q[det < 0, :, 0] *= -1.0
    return q.reshape(n, 9)


def test_calibrated_stochastic_arrays_reject_collapse_and_pass_valid_mdinitialise(
    tmp_path: Path,
) -> None:
    """Calibrated stochastic arrays (mdInitialise Q/orientations/v/pi) accept valid re-seeding
    while rejecting all-zero or collapsed replacements across all physical scales (1e-34 to 1e3)."""
    rng = np.random.default_rng(7)
    n = 891

    # Load actual mdInitialise fixture files from repo if present; else generate faithful equivalents.
    md_dir = (
        _TESTS_DIR.parent
        / "scripts/generate/cases/options_a/mdFoam_options/0.orig/lagrangian/moleculeCloud"
    )
    if (md_dir / "Q").is_file():
        q_gold = next(v for k, v in ff.read(md_dir / "Q").entries if k is None)[1].data
        v_gold = next(v for k, v in ff.read(md_dir / "v").entries if k is None)[1].data
        pi_gold = next(v for k, v in ff.read(md_dir / "pi").entries if k is None)[
            1
        ].data
        o1_gold = next(
            v for k, v in ff.read(md_dir / "orientation1").entries if k is None
        )[1].data
        n = q_gold.shape[0]
    else:
        q_gold = _random_so3_batch(rng, n)
        o1_gold = q_gold[:, :3]
        v_gold = rng.normal(0.0, 375.0, size=(n, 3))
        pi_gold = rng.normal(0.0, 2.75e-34, size=(n, 3))

    q_reseed = _random_so3_batch(rng, n)
    o1_reseed = q_reseed[:, :3]
    v_reseed = rng.normal(0.0, float(np.sqrt(np.mean(v_gold**2))), size=v_gold.shape)
    pi_reseed = rng.normal(0.0, float(np.sqrt(np.mean(pi_gold**2))), size=pi_gold.shape)

    for label, g, c_valid, tol in (
        ("0/lagrangian/molecules/Q/-#1", q_gold, q_reseed, 20.0),
        ("0/lagrangian/molecules/orientation1/-#1", o1_gold, o1_reseed, 20.0),
        ("0/lagrangian/molecules/v/-#1", v_gold, v_reseed, 20_000.0),
        ("0/lagrangian/molecules/pi/-#1", pi_gold, pi_reseed, 2e-32),
    ):
        tols = {label: tol}
        # Genuine stochastic re-seed passes with wide margin.
        res_ok = C.Result()
        C._numbers(
            label, g, c_valid, 1e-12 * np.abs(g), tols, res_ok, calibrating=False
        )
        assert res_ok.ok, (label, res_ok.mismatches)

        # All-zero replacement fails even though |g - 0| <= tol everywhere.
        res_zero = C.Result()
        C._numbers(
            label,
            g,
            np.zeros_like(g),
            1e-12 * np.abs(g),
            tols,
            res_zero,
            calibrating=False,
        )
        assert not res_zero.ok, label
        assert "all zeros" in res_zero.mismatches[0]

        # Near-zero noise replacement (trying to bypass np.all(c == 0)) also fails.
        res_tiny = C.Result()
        C._numbers(
            label, g, 1e-6 * g, 1e-12 * np.abs(g), tols, res_tiny, calibrating=False
        )
        assert not res_tiny.ok, label
        assert "norm collapsed" in res_tiny.mismatches[0]

    # End-to-end FoamFile compare_file test on a vectorField (v).
    hdr = "FoamFile { version 2.0; format ascii; class vectorField; object v; }\n"

    def vec_str(arr: np.ndarray) -> str:
        return " ".join(f"({x:.6g} {y:.6g} {z:.6g})" for x, y, z in arr)

    ref_v = tmp_path / "v_ref"
    ok_v = tmp_path / "v_ok"
    zero_v = tmp_path / "v_zero"
    ref_v.write_text(f"{hdr}16({vec_str(v_gold[:16])})\n")
    ok_v.write_text(f"{hdr}16({vec_str(v_reseed[:16])})\n")
    zero_v.write_text(f"{hdr}16({vec_str(np.zeros((16, 3)))})\n")
    rel = "0/lagrangian/molecules/v"
    assert C.compare_file(ref_v, ok_v, tols={f"{rel}/-#1": 20_000.0}, prefix=rel).ok
    assert not C.compare_file(
        ref_v, zero_v, tols={f"{rel}/-#1": 20_000.0}, prefix=rel
    ).ok


def test_calibrated_flux_arrays_reject_partial_wipe_and_preserve_valid_noise() -> None:
    """Calibrated flux arrays (e.g. redistributePar phi) fail when >=52% of flux or most nonzero
    entries are zeroed, while genuine flux noise, sparse dust-zeroing, and masked paths pass."""
    path = "background/8.92992e-05/phi/internalField#3"
    rng = np.random.default_rng(99)

    # Realistic multi-scale phi: 1,800 moderate faces (52% of total L1 flux) + 200 large faces (48%).
    small_faces = rng.choice([-1.0, 1.0], size=1800) * (0.52 / 1800)
    large_faces = rng.choice([-1.0, 1.0], size=200) * (0.48 / 200)
    phi_gold = np.concatenate([small_faces, large_faces])
    tol = 0.001  # larger than every small face (2.89e-4), smaller than large faces (2.4e-3)
    tols = {path: tol}

    # 1. Genuine redistributePar noise on a subset of faces passes cleanly.
    phi_noisy = phi_gold + rng.normal(0.0, 1e-5, size=phi_gold.size)
    res_ok = C.Result()
    C._numbers(path, phi_gold, phi_noisy, 1e-12, tols, res_ok, calibrating=False)
    assert res_ok.ok

    # 2. Wiping 52% of total L1 flux by zeroing faces with |phi| <= tol MUST fail
    # (even though L2 norm ratio stays > 0.94!).
    phi_wiped = np.where(np.abs(phi_gold) <= tol, 0.0, phi_gold)
    assert np.linalg.norm(phi_wiped) / np.linalg.norm(phi_gold) > 0.90
    res_wiped = C.Result()
    C._numbers(path, phi_gold, phi_wiped, 1e-12, tols, res_wiped, calibrating=False)
    assert not res_wiped.ok
    assert "norm collapsed" in res_wiped.mismatches[0]

    # 3. Zeroing 85% of significant nonzero faces while keeping a few huge spikes MUST fail.
    phi_spiky = np.concatenate([np.full(10, 10.0), np.full(190, 0.1)])
    phi_spiky_zeroed = np.concatenate([np.full(10, 10.0), np.zeros(190)])
    res_spiky = C.Result()
    C._numbers(
        path,
        phi_spiky,
        phi_spiky_zeroed,
        1e-12,
        {path: 0.5},
        res_spiky,
        calibrating=False,
    )
    assert not res_spiky.ok
    assert "nonzero entries collapsed" in res_spiky.mismatches[0]

    # 4. Sparse alpha.water with 1e-14 solver noise in air cells becoming 0.0 MUST pass.
    alpha_gold = np.concatenate([np.ones(100), np.full(900, 1e-14)])
    alpha_cand = np.concatenate([np.ones(100), np.zeros(900)])
    res_alpha = C.Result()
    C._numbers(
        "0.1/alpha.water/internalField#3",
        alpha_gold,
        alpha_cand,
        1e-19,
        {"0.1/alpha.water/internalField#3": 1e-6},
        res_alpha,
        calibrating=False,
    )
    assert res_alpha.ok

    # 5. Explicitly masked path (tol = inf) still allows all-zero candidate.
    res_masked = C.Result()
    C._numbers(
        path,
        phi_gold,
        np.zeros_like(phi_gold),
        1e-12,
        {path: float("inf")},
        res_masked,
        False,
    )
    assert res_masked.ok

    # 6. Small array (size < 8), all-zero gold, and sparse stray-noise (n_sig < 4) stay exempt.
    res_small = C.Result()
    C._numbers(
        "small", np.ones(3), np.zeros(3), 1e-12, {"small": 10.0}, res_small, False
    )
    assert res_small.ok

    res_all_zero_gold = C.Result()
    C._numbers(
        "zero",
        np.zeros(20),
        np.zeros(20),
        1e-12,
        {"zero": 1.0},
        res_all_zero_gold,
        False,
    )
    assert res_all_zero_gold.ok

    stray_gold = np.zeros(50)
    stray_gold[:2] = 1e-16
    res_stray = C.Result()
    C._numbers(
        "stray", stray_gold, np.zeros(50), 1e-21, {"stray": 1e-15}, res_stray, False
    )
    assert res_stray.ok

    # 7. Exact match / within units alone always passes (Golden Rule).
    tiny_gold = np.full(20, 5e-16)
    res_units = C.Result()
    C._numbers(
        "within_units",
        tiny_gold,
        np.zeros(20),
        1e-15,
        {"within_units": 1e-6},
        res_units,
        False,
    )
    assert res_units.ok


def test_calibrated_arrays_reject_constant_distribution_collapse_and_allow_constant_gold(
    tmp_path: Path,
) -> None:
    """Repeating a single non-zero particle or constant value fails on genuinely varying gold
    arrays, while stochastic re-seedings and constant-by-design gold arrays pass."""
    rng = np.random.default_rng(2026)
    n = 891

    md_dir = (
        _TESTS_DIR.parent
        / "scripts/generate/cases/options_a/mdFoam_options/0.orig/lagrangian/moleculeCloud"
    )
    if (md_dir / "Q").is_file():
        q_gold = next(v for k, v in ff.read(md_dir / "Q").entries if k is None)[1].data
        v_gold = next(v for k, v in ff.read(md_dir / "v").entries if k is None)[1].data
        pi_gold = next(v for k, v in ff.read(md_dir / "pi").entries if k is None)[
            1
        ].data
        o1_gold = next(
            v for k, v in ff.read(md_dir / "orientation1").entries if k is None
        )[1].data
        n = q_gold.shape[0]
    else:
        q_gold = _random_so3_batch(rng, n)
        o1_gold = q_gold[:, :3]
        v_gold = rng.normal(0.0, 375.0, size=(n, 3))
        pi_gold = rng.normal(0.0, 2.75e-34, size=(n, 3))

    # 1. Repeating a single non-zero particle (or near-constant jitter) across all rows MUST fail
    # even when L1/L2 norms and nonzero count match gold.
    for label, g, tol in (
        ("0/lagrangian/molecules/Q/-#1", q_gold, 20.0),
        ("0/lagrangian/molecules/orientation1/-#1", o1_gold, 20.0),
        ("0/lagrangian/molecules/v/-#1", v_gold, 20_000.0),
        ("0/lagrangian/molecules/pi/-#1", pi_gold, 2e-32),
    ):
        tols = {label: tol}
        rms_row = np.sqrt(np.mean(g**2, axis=0))
        c_const = np.tile(rms_row, (g.shape[0], 1))
        res_const = C.Result()
        C._numbers(
            label, g, c_const, 1e-12 * np.abs(g), tols, res_const, calibrating=False
        )
        assert not res_const.ok, label
        assert "variation collapsed" in res_const.mismatches[0]

        # Near-constant particle with tiny 1e-3 relative jitter MUST also fail.
        c_near = c_const + rng.normal(0.0, 1e-3 * float(np.std(g)), size=g.shape)
        res_near = C.Result()
        C._numbers(
            label, g, c_near, 1e-12 * np.abs(g), tols, res_near, calibrating=False
        )
        assert not res_near.ok, label
        assert "variation collapsed" in res_near.mismatches[0]

    # Repeating a single actual rotation matrix (with strong within-row variation) MUST fail.
    res_q0 = C.Result()
    C._numbers(
        "0/lagrangian/molecules/Q/-#1",
        q_gold,
        np.tile(q_gold[0], (q_gold.shape[0], 1)),
        1e-12 * np.abs(q_gold),
        {"0/lagrangian/molecules/Q/-#1": 20.0},
        res_q0,
        calibrating=False,
    )
    assert not res_q0.ok
    assert "variation collapsed" in res_q0.mismatches[0]

    # 2. Genuine stochastic re-seedings across multiple seeds pass cleanly.
    v_rms = float(np.sqrt(np.mean(v_gold**2)))
    pi_rms = float(np.sqrt(np.mean(pi_gold**2)))
    for seed in range(5):
        srng = np.random.default_rng(100 + seed)
        q_seed = _random_so3_batch(srng, n)
        for label, g, c_seed, tol in (
            ("0/lagrangian/molecules/Q/-#1", q_gold, q_seed, 20.0),
            ("0/lagrangian/molecules/orientation1/-#1", o1_gold, q_seed[:, :3], 20.0),
            (
                "0/lagrangian/molecules/v/-#1",
                v_gold,
                srng.normal(0.0, v_rms, size=v_gold.shape),
                20_000.0,
            ),
            (
                "0/lagrangian/molecules/pi/-#1",
                pi_gold,
                srng.normal(0.0, pi_rms, size=pi_gold.shape),
                2e-32,
            ),
        ):
            res_seed = C.Result()
            C._numbers(
                label,
                g,
                c_seed,
                1e-12 * np.abs(g),
                {label: tol},
                res_seed,
                calibrating=False,
            )
            assert res_seed.ok, (seed, label, res_seed.mismatches)

    # 3. 1D scalar array with genuine variation replaced by constant RMS scalar MUST fail.
    s_gold = rng.normal(0.0, 2.0, size=64)
    s_const = np.full_like(s_gold, float(np.sqrt(np.mean(s_gold**2))))
    res_1d = C.Result()
    C._numbers(
        "0.1/p/internalField#3",
        s_gold,
        s_const,
        1e-12,
        {"0.1/p/internalField#3": 20.0},
        res_1d,
        False,
    )
    assert not res_1d.ok
    assert "variation collapsed" in res_1d.mismatches[0]

    # 4. Constant-by-design and near-constant gold arrays skip the variation guard.
    for path, g_const, c_shifted, tol in (
        ("const_1d", np.full(100, 5.0), np.full(100, 5.1), 0.5),
        (
            "const_2d",
            np.tile(np.array([1.0, 2.0, 3.0]), (100, 1)),
            np.tile(np.array([1.05, 2.05, 3.05]), (100, 1)),
            0.5,
        ),
        (
            "near_const_1d",
            300.0 + rng.normal(0.0, 1e-3, size=100),
            np.full(100, 300.0),
            1.0,
        ),
    ):
        res_c = C.Result()
        C._numbers(path, g_const, c_shifted, 1e-12, {path: tol}, res_c, False)
        assert res_c.ok, (path, res_c.mismatches)

    # 5. End-to-end FoamFile compare_file rejects repeated constant particle vector.
    hdr = "FoamFile { version 2.0; format ascii; class vectorField; object v; }\n"

    def vec_str(arr: np.ndarray) -> str:
        return " ".join(f"({x:.6g} {y:.6g} {z:.6g})" for x, y, z in arr)

    ref_v = tmp_path / "v_ref_dist"
    const_v = tmp_path / "v_const_dist"
    v_sub = v_gold[:16]
    v_rep = np.tile(np.sqrt(np.mean(v_sub**2, axis=0)), (16, 1))
    ref_v.write_text(f"{hdr}16({vec_str(v_sub)})\n")
    const_v.write_text(f"{hdr}16({vec_str(v_rep)})\n")
    rel = "0/lagrangian/molecules/v"
    res_e2e = C.compare_file(ref_v, const_v, tols={f"{rel}/-#1": 20_000.0}, prefix=rel)
    assert not res_e2e.ok
    assert "variation collapsed" in res_e2e.mismatches[0]
