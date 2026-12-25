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


# ---- 2. Calibrated pointLevel / cellLevel element-wise bounds (no 0.1% heuristic loophole) ----


def test_calibrated_mesh_level_enforces_element_bounds_without_outlier_loophole() -> (
    None
):
    """Without trusted ProcAddressing masking, polyMesh/pointLevel and cellLevel enforce
    exact element-wise tolerances rather than excusing arbitrary finite errors on <=0.1%."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = np.zeros(n, dtype=float)
    c = np.zeros(n, dtype=float)
    outlier_idx = np.linspace(1000, n - 1000, 12, dtype=int)
    g[outlier_idx] = 34.0
    c[outlier_idx] = 5.0

    # Differing by 29.0 > tol=10.0 on 12 indices MUST fail when no ProcAddressing mask exists.
    res = C.Result()
    C._numbers(path, g, c, 0.0, {path: 10.0}, res, calibrating=False)
    assert not res.ok

    # Large uninitialized values on those 12 indices also fail without a ProcAddressing mask.
    c_large = c.copy()
    c_large[outlier_idx] = 144136.0
    res_large = C.Result()
    C._numbers(path, g, c_large, 0.0, {path: 10.0}, res_large, calibrating=False)
    assert not res_large.ok

    # Sparse per-index tolerances allow only the calibrated integer indices within their bound.
    sparse_tols = {f"{path}@{int(i)}": 50.0 for i in outlier_idx}
    res_sparse = C.Result()
    C._numbers(path, g, c, 0.0, sparse_tols, res_sparse, calibrating=False, is_int=True)
    assert res_sparse.ok

    # cellLevel follows the exact same element-wise rule.
    cell_path = "background/processor0/constant/polyMesh/cellLevel/-#1"
    res_cell = C.Result()
    C._numbers(cell_path, g, c, 0.0, {cell_path: 10.0}, res_cell, calibrating=False)
    assert not res_cell.ok


def test_calibrated_mesh_level_still_rejects_real_wrong_outputs() -> None:
    """Wrong meshes (>tol), NaN/Inf, uncalibrated level files, small meshes, and other paths fail."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = np.zeros(n, dtype=float)

    # Values exceeding tol=10 fail.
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

    # Non-level polyMesh files (e.g. owner) also enforce element-wise bounds.
    owner_path = "background/processor0/constant/polyMesh/owner/-#1"
    res_owner = C.Result()
    C._numbers(
        owner_path, g, c_one, 0.0, {owner_path: 10.0}, res_owner, calibrating=False
    )
    assert not res_owner.ok

    # Small arrays enforce the same element-wise bounds.
    g_small = np.zeros(100, dtype=float)
    c_small = np.zeros(100, dtype=float)
    c_small[0] = 34.0
    res_small = C.Result()
    C._numbers(path, g_small, c_small, 0.0, {path: 10.0}, res_small, calibrating=False)
    assert not res_small.ok


def test_calibrated_mesh_level_rejects_constant_collapse_and_enforces_exact_defined_entries(
    tmp_path: Path,
) -> None:
    """Calibrated float arrays reject constant collapse, and decomposed pointLevel with
    trusted ProcAddressing rejects even a single wrong defined entry regardless of tol."""
    path = "background/processor0/constant/polyMesh/pointLevel/-#1"
    n = 176_956
    g = (np.arange(n) % 4).astype(float)

    # All -1 constant collapse fails even when |g - (-1)| <= tol=10 everywhere.
    res_neg = C.Result()
    C._numbers(path, g, np.full(n, -1.0), 0.0, {path: 10.0}, res_neg, calibrating=False)
    assert not res_neg.ok

    # End-to-end compare_file on a labelIOList pointLevel without ProcAddressing:
    # outlier above tol fails while sparse tolerance at that exact index passes.
    hdr = (
        "FoamFile { version 2.0; format ascii; class labelIOList; "
        "object pointLevel; }\n"
    )
    rel = "background/processor0/constant/polyMesh/pointLevel"
    m = 2000
    gold_vals = [i % 3 for i in range(m)]
    one_outlier = list(gold_vals)
    one_outlier[42] = 99
    all_neg_one = [-1] * m

    ref_f = tmp_path / "pointLevel_ref"
    out_f = tmp_path / "pointLevel_outlier"
    bad_f = tmp_path / "pointLevel_bad"
    ref_f.write_text(f"{hdr}{m}({' '.join(map(str, gold_vals))})\n")
    out_f.write_text(f"{hdr}{m}({' '.join(map(str, one_outlier))})\n")
    bad_f.write_text(f"{hdr}{m}({' '.join(map(str, all_neg_one))})\n")

    assert not C.compare_file(ref_f, out_f, tols={f"{rel}/-#1": 10.0}, prefix=rel).ok
    assert C.compare_file(ref_f, out_f, tols={f"{rel}/-#1@42": 100.0}, prefix=rel).ok
    assert not C.compare_file(
        ref_f, bad_f, tols={f"{rel}/-#1@42": 100.0}, prefix=rel
    ).ok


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

    # 3. Refined processor mesh: gold[0] differs from parent[0], so mapped positions are compared
    # strictly against the processor reference (gold) while unmapped positions still only need
    # valid integer labels.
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
    refined_cand_ok = list(refined_gold)
    refined_cand_ok[1000] = -1  # unmapped index only
    (cand_dir / rel_level).write_text(_ascii_label_list("pointLevel", refined_cand_ok))
    assert C.compare_tree(ref_dir, cand_dir, files=[rel_level]).ok

    # Changing a mapped position (index 0) relative to refined_gold MUST still fail!
    refined_cand_bad = list(refined_cand_ok)
    refined_cand_bad[0] = parent_vals[0]  # matches parent, NOT processor reference
    (cand_dir / rel_level).write_text(_ascii_label_list("pointLevel", refined_cand_bad))
    assert not C.compare_tree(ref_dir, cand_dir, files=[rel_level]).ok

    # 4. AUD-004: Uniform N{v} vs explicit N(...) processor level lists work in BOTH directions.
    u_ref = tmp_path / "u_ref"
    u_cand = tmp_path / "u_cand"
    (u_ref / "constant/polyMesh").mkdir(parents=True)
    (u_ref / "processor0/constant/polyMesh").mkdir(parents=True)
    (u_cand / "processor0/constant/polyMesh").mkdir(parents=True)
    u_rel = "processor0/constant/polyMesh/pointLevel"
    hdr_lbl = (
        "FoamFile { version 2.0; format ascii; class labelList; object pointLevel; }\n"
    )
    hdr_addr = "FoamFile { version 2.0; format ascii; class labelList; object pointProcAddressing; }\n"
    (u_ref / "constant/polyMesh/pointLevel").write_text(hdr_lbl + "7{0}\n")
    (u_ref / "processor0/constant/polyMesh/pointProcAddressing").write_text(
        hdr_addr + "8(0 1 2 3 4 5 6 7)\n"
    )
    # Explicit gold (with unmapped index 7 = 7) vs uniform candidate 8{0} -> PASS!
    (u_ref / u_rel).write_text(hdr_lbl + "8(0 0 0 0 0 0 0 7)\n")
    (u_cand / u_rel).write_text(hdr_lbl + "8{0}\n")
    assert C.compare_tree(u_ref, u_cand, files=[u_rel]).ok
    # Uniform candidate with wrong mapped value 8{1} -> FAIL!
    (u_cand / u_rel).write_text(hdr_lbl + "8{1}\n")
    assert not C.compare_tree(u_ref, u_cand, files=[u_rel]).ok
    # Reverse: Uniform gold 8{0} vs explicit candidate 8(0 0 0 0 0 0 0 7) -> PASS!
    (u_ref / u_rel).write_text(hdr_lbl + "8{0}\n")
    (u_cand / u_rel).write_text(hdr_lbl + "8(0 0 0 0 0 0 0 7)\n")
    assert C.compare_tree(u_ref, u_cand, files=[u_rel]).ok
    # Reverse with wrong mapped index 0 -> FAIL!
    (u_cand / u_rel).write_text(hdr_lbl + "8(1 0 0 0 0 0 0 7)\n")
    assert not C.compare_tree(u_ref, u_cand, files=[u_rel]).ok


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

    # AUD-001: Grossly inflated ±10 replacement for SO(3) Q tensors MUST fail even though
    # |g - c| <= tol=20 everywhere (Probe #20 reproducer).
    q_inflated = np.random.default_rng(8).choice((-10.0, 10.0), q_gold.shape)
    res_inf_q = C.Result()
    C._numbers(
        "0/lagrangian/molecules/Q/-#1",
        q_gold,
        q_inflated,
        1e-12,
        {"0/lagrangian/molecules/Q/-#1": 20.0},
        res_inf_q,
        calibrating=False,
    )
    assert not res_inf_q.ok
    assert "norm inflated" in res_inf_q.mismatches[0]

    # Inflated variation around a non-zero mean (similar L1/L2 norm, 4x std) MUST fail.
    base_mean = 100.0 + np.linspace(-1.0, 1.0, 128)
    inflated_var = 100.0 + 4.0 * np.linspace(-1.0, 1.0, 128)
    res_inf_var = C.Result()
    C._numbers(
        "0/T/internalField#3",
        base_mean,
        inflated_var,
        1e-12,
        {"0/T/internalField#3": 10.0},
        res_inf_var,
        calibrating=False,
    )
    assert not res_inf_var.ok
    assert "variation inflated" in res_inf_var.mismatches[0]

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

    # 6. Small array (size < 8) and all-zero gold stay exempt; sparse nonzero signals
    # (n = 1, 3, 4, 100) collapsing to all zeros beyond rounding MUST fail (AUD-007 Probe #13).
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

    for n_nz in (1, 3, 4, 100):
        sparse_gold = np.zeros(1000, dtype=float)
        sparse_gold[:n_nz] = 1.0
        res_nz = C.Result()
        C._numbers(
            "0/phi/internalField#3",
            sparse_gold,
            np.zeros(1000, dtype=float),
            1e-12,
            {"0/phi/internalField#3": 1.1},
            res_nz,
            False,
        )
        assert not res_nz.ok, f"n={n_nz} nonzero entries zeroed must fail"
        assert "collapsed to all zeros" in res_nz.mismatches[0]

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

    # 4. Constant-by-design and precision-noise-only gold arrays skip the variation guard.
    for path, g_const, c_shifted, unit_val, tol in (
        ("const_1d", np.full(100, 5.0), np.full(100, 5.1), 1e-12, 0.5),
        (
            "const_2d",
            np.tile(np.array([1.0, 2.0, 3.0]), (100, 1)),
            np.tile(np.array([1.05, 2.05, 3.05]), (100, 1)),
            1e-12,
            0.5,
        ),
        (
            "ascii_noise_only_1d",
            300.0 + rng.normal(0.0, 1e-3, size=100),
            np.full(100, 300.0),
            1e-3,
            1.0,
        ),
        (
            "binary_noise_only_1d",
            300.0 + rng.normal(0.0, 1e-10, size=100),
            np.full(100, 300.0),
            3e-10,
            1.0,
        ),
    ):
        res_c = C.Result()
        C._numbers(path, g_const, c_shifted, unit_val, {path: tol}, res_c, False)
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


# ---- 10. AUD-003: Leading FoamFile header placement ----


def test_aud003_leading_foamfile_header_required_when_reference_has_one(
    tmp_path: Path,
) -> None:
    """When reference begins with FoamFile (after comments), candidate must too;
    reordering keys inside the header and inside the body separately still passes."""
    hdr = "FoamFile { version 2.0; format ascii; class volScalarField; object p; }\n"
    body = (
        "dimensions [0 2 -2 0 0 0 0];\ninternalField uniform 100;\nboundaryField {}\n"
    )

    ref = tmp_path / "ref"
    misplaced = tmp_path / "misplaced"
    ref.write_text(hdr + body)
    misplaced.write_text(body + hdr)

    # Exact audit reproducer: FoamFile after body MUST fail.
    res = C.compare_file(ref, misplaced)
    assert not res.ok
    assert "FoamFile header must be the first entry" in res.mismatches[0]

    # Leading comments + reordered header keys + reordered body keys MUST pass.
    reordered = tmp_path / "reordered"
    reordered.write_text(
        "/* banner comment */\n// line comment\n"
        "FoamFile { object p; class volScalarField; format ascii; version 2.0; }\n"
        "boundaryField {}\ninternalField uniform 100;\ndimensions [0 2 -2 0 0 0 0];\n"
    )
    assert C.compare_file(ref, reordered).ok

    # Quoted "FoamFile" or directive before FoamFile MUST fail.
    quoted = tmp_path / "quoted"
    quoted.write_text(
        '"FoamFile" { version 2.0; format ascii; class volScalarField; object p; }\n'
        + body
    )
    assert not C.compare_file(ref, quoted).ok

    directive_first = tmp_path / "directive_first"
    directive_first.write_text('#include "extra"\n' + hdr + body)
    assert not C.compare_file(ref, directive_first).ok

    # Bare list before FoamFile MUST fail.
    sf_ref = tmp_path / "sf_ref"
    sf_bad = tmp_path / "sf_bad"
    sf_hdr = "FoamFile { version 2.0; format ascii; class scalarField; object T; }\n"
    sf_ref.write_text(sf_hdr + "3(1 2 3)\n")
    sf_bad.write_text("3(1 2 3)\n" + sf_hdr)
    assert not C.compare_file(sf_ref, sf_bad).ok

    # Gzipped FoamFile with misplaced header MUST also fail.
    ref_gz = tmp_path / "ref.gz"
    bad_gz = tmp_path / "bad.gz"
    ref_gz.write_bytes(gzip.compress((hdr + body).encode()))
    bad_gz.write_bytes(gzip.compress((body + hdr).encode()))
    assert not C.compare_file(ref_gz, bad_gz).ok

    # decomposedBlockData: inner block with leading FoamFile enforced; headerless blocks still pass.
    def wrap_block(payload: bytes) -> bytes:
        return (
            b"FoamFile { version 2.0; format ascii; class decomposedBlockData; "
            b"data.format ascii; data.class dictionary; object d; }\n"
            + f"{len(payload)}(".encode()
            + payload
            + b")\n"
        )

    inner_ok = (hdr + body).encode()
    inner_bad = (body + hdr).encode()
    col_ref = tmp_path / "col_ref"
    col_bad = tmp_path / "col_bad"
    col_ref.write_bytes(wrap_block(inner_ok))
    col_bad.write_bytes(wrap_block(inner_bad))
    assert C.compare_file(col_ref, col_ref).ok
    assert not C.compare_file(col_ref, col_bad).ok

    col_hdrless_a = tmp_path / "col_hdrless_a"
    col_hdrless_b = tmp_path / "col_hdrless_b"
    col_hdrless_a.write_bytes(wrap_block(b"a 1; b 2;\n"))
    col_hdrless_b.write_bytes(wrap_block(b"b 2; a 1;\n"))
    assert C.compare_file(col_hdrless_a, col_hdrless_b).ok


# ---- 11. AUD-001: Occurrence-indexed compare_lines keys + legacy compatibility ----


def test_aud001_compare_lines_occurrence_indexed_and_legacy_compat(
    tmp_path: Path,
) -> None:
    """Occurrence-indexed calibration keys isolate varying line occurrences while
    remaining backwards-compatible with legacy unindexed d964394 masks."""
    import hashlib

    from verifier import recorded as R

    # 1. Exact audit reproducer (integers).
    g = ("p = 100", "p = 2")
    cal = C.compare_lines(list(g), [g[0], "p = 3"], calibrating=True)
    assert cal.spreads == {"p = ##1#0": 1.0}
    m = dict.fromkeys(cal.spreads, float("inf"))
    assert not C.compare_lines(list(g), ["p = 0", "p = 0"], m).ok
    assert C.compare_lines(list(g), ["p = 100", "p = 0"], m).ok
    assert not C.compare_lines(list(g), ["p = 99", "p = 3"], m).ok

    # 2. Float lines: stable occurrence 0 has 0.0 spread and is NOT added to spreads.
    gf = ("p = 100.0", "p = 2.0")
    cal_f = C.compare_lines(list(gf), [gf[0], "p = 3.0"], calibrating=True)
    assert cal_f.spreads == {"p = ##1#0": 1.0}
    mf = dict.fromkeys(cal_f.spreads, float("inf"))
    assert not C.compare_lines(list(gf), ["p = 0.0", "p = 0.0"], mf).ok
    assert C.compare_lines(list(gf), ["p = 100.0", "p = 0.0"], mf).ok

    # 3. Multi-column lines: varying col 1 on occurrence 1 leaves col 0 and occ 0 strict.
    gm = ["step 1: t = 0.01", "step 2: t = 0.02"]
    cal_m = C.compare_lines(
        gm, ["step 1: t = 0.01", "step 2: t = 0.09"], calibrating=True
    )
    assert list(cal_m.spreads) == ["step #: t = ##1#1"]
    mm = dict.fromkeys(cal_m.spreads, float("inf"))
    assert C.compare_lines(gm, ["step 1: t = 0.01", "step 2: t = 9.99"], mm).ok
    assert not C.compare_lines(gm, ["step 1: t = 9.99", "step 2: t = 9.99"], mm).ok
    assert not C.compare_lines(gm, ["step 1: t = 0.01", "step 9: t = 9.99"], mm).ok

    # 4. Ambiguous legacy unindexed keys on repeated non-volatile lines are REFUSED so stable
    # occurrences cannot be masked; verified volatile d964394 templates remain compatible.
    legacy_mask = {"p = ##0": float("inf")}
    assert not C.compare_lines(list(g), ["p = 0", "p = 0"], legacy_mask).ok
    assert not C.compare_lines(list(g), ["p = 100", "p = 3"], legacy_mask).ok
    # A unique line skeleton with a legacy key is unambiguous.
    assert C.compare_lines(["p = 100"], ["p = 0"], legacy_mask).ok

    # Verified volatile legacy templates (d964394 timing/memory/CPU/xmol) still match across repeats.
    volatile_lines = ["Memory per-node = (1024)", "Memory per-node = (2048)"]
    assert C.compare_lines(
        volatile_lines,
        ["Memory per-node = (4096)", "Memory per-node = (8192)"],
        {"stdout Memory per-node = (#)#0": float("inf")},
        prefix="stdout ",
    ).ok
    # Stochastic .xmol atom coordinates accept valid in-domain reseedings while rejecting
    # far-outside coordinates and collapsed all-zero replacements (GRADE-01).
    xmol_tols = {
        "0/lagrangian/moleculeCloud.xmol:H # # ##0": float("inf"),
        "0/lagrangian/moleculeCloud.xmol:H # # ##1": float("inf"),
        "0/lagrangian/moleculeCloud.xmol:H # # ##2": float("inf"),
    }
    xmol_gold = [
        "H 0.1 0.2 0.3",
        "H 0.4 0.5 0.6",
        "H 0.2 0.6 0.1",
        "H 0.5 0.1 0.4",
    ]
    xmol_reseed = [
        "H 0.35 0.25 0.45",
        "H 0.15 0.55 0.20",
        "H 0.45 0.15 0.55",
        "H 0.20 0.45 0.15",
    ]
    assert C.compare_lines(
        xmol_gold, xmol_reseed, xmol_tols, prefix="0/lagrangian/moleculeCloud.xmol:"
    ).ok
    # Far-outside unrelated coordinates MUST fail!
    assert not C.compare_lines(
        xmol_gold,
        ["H 9.1 9.2 9.3", "H 8.4 8.5 8.6", "H 7.1 7.2 7.3", "H 6.4 6.5 6.6"],
        xmol_tols,
        prefix="0/lagrangian/moleculeCloud.xmol:",
    ).ok
    # Collapsed all-zero AND identical nonzero coordinates MUST fail (AUD-010 / GRADE-01)!
    assert not C.compare_lines(
        xmol_gold,
        ["H 0 0 0"] * 4,
        xmol_tols,
        prefix="0/lagrangian/moleculeCloud.xmol:",
    ).ok
    assert not C.compare_lines(
        xmol_gold,
        ["H 0.1 0.3 0.5"] * 4,
        xmol_tols,
        prefix="0/lagrangian/moleculeCloud.xmol:",
    ).ok
    # Collapsing just one varying axis (z) while keeping x, y spread MUST fail!
    assert not C.compare_lines(
        xmol_gold,
        [
            "H 0.1 0.2 0.3",
            "H 0.4 0.5 0.3",
            "H 0.2 0.6 0.3",
            "H 0.5 0.1 0.3",
        ],
        xmol_tols,
        prefix="0/lagrangian/moleculeCloud.xmol:",
    ).ok
    # Naturally flat 2D domain (z constant in reference) MUST pass!
    xmol_flat_z = [
        "H 0.1 0.2 0.05",
        "H 0.4 0.5 0.05",
        "H 0.2 0.6 0.05",
        "H 0.5 0.1 0.05",
    ]
    xmol_flat_z_reseed = [
        "H 0.35 0.25 0.05",
        "H 0.15 0.55 0.05",
        "H 0.45 0.15 0.05",
        "H 0.20 0.45 0.05",
    ]
    assert C.compare_lines(
        xmol_flat_z,
        xmol_flat_z_reseed,
        xmol_tols,
        prefix="0/lagrangian/moleculeCloud.xmol:",
    ).ok

    # Occurrence-specific key takes precedence over legacy key when both exist.
    mixed = {
        "stdout Memory per-node = (#)#0": float("inf"),
        "stdout Memory per-node = (#)#0#0": 0.0,
    }
    assert not C.compare_lines(
        volatile_lines,
        ["Memory per-node = (4096)", "Memory per-node = (8192)"],
        mixed,
        prefix="stdout ",
    ).ok
    assert C.compare_lines(
        volatile_lines,
        ["Memory per-node = (1024)", "Memory per-node = (8192)"],
        mixed,
        prefix="stdout ",
    ).ok

    # 5. End-to-end recorded.check with both occurrence-indexed and legacy masked lists.
    store_dir = tmp_path / "store"
    out_bytes = b"p = 100\np = 2\n"
    h_out = hashlib.sha256(out_bytes).hexdigest()
    (store_dir / h_out[:2]).mkdir(parents=True)
    (store_dir / h_out[:2] / h_out).write_bytes(out_bytes)

    def _run_with(stdout_body: str, file_body: str):
        prog = tmp_path / "prog.sh"
        prog.write_text(
            "#!/bin/bash\n"
            f"cat <<'__OUT__'\n{stdout_body}__OUT__\n"
            f"cat <<'__FILE__' > out.txt\n{file_body}__FILE__\n"
        )
        prog.chmod(0o755)
        rec = R.Record(
            command={
                "root": "/tmp/case",
                "cwd": ".",
                "program": str(prog),
                "args": [],
                "host": "rec",
                "home": "/home/dev",
            },
            input={},
            output={"out.txt": h_out},
            removed=set(),
            exit=0,
            stdout="p = 100\np = 2\n",
            stderr="",
            blob=lambda h: str(store_dir / h[:2] / h),
        )
        return R.Run(
            rec,
            R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=10.0),
            work_root=str(tmp_path),
        )

    # Calibrating run records occurrence-indexed stdout and text-file spreads.
    run_cal = _run_with("p = 100\np = 3\n", "p = 100\np = 3\n")
    try:
        cal_checks = R.check(run_cal, calibrating=True)
        assert cal_checks["stdout"].spreads == {"stdout p = ##1#0": 1.0}
        assert cal_checks["file out.txt"].spreads == {"out.txt:p = ##1#0": 1.0}
    finally:
        run_cal.close()

    # Candidate zeroing both lines fails under BOTH occurrence-indexed and ambiguous legacy masks.
    run_zero = _run_with("p = 0\np = 0\n", "p = 0\np = 0\n")
    try:
        indexed_res = R.check(
            run_zero, masked=("stdout p = ##1#0", "out.txt:p = ##1#0")
        )
        assert not indexed_res["stdout"].ok
        assert not indexed_res["file out.txt"].ok

        legacy_res = R.check(run_zero, masked=("stdout p = ##0", "out.txt:p = ##0"))
        assert not legacy_res["stdout"].ok
        assert not legacy_res["file out.txt"].ok
    finally:
        run_zero.close()

    # Candidate changing occurrence 2 passes stdout under occurrence-indexed mask, while
    # non-timing data file out.txt requires finite calibrated tolerance (never infinite masking!).
    run_occ2_big = _run_with("p = 100\np = 999\n", "p = 100\np = 999\n")
    try:
        occ2_res = R.check(
            run_occ2_big,
            tols={"out.txt:p = ##1#0": 10.0},
            masked=("stdout p = ##1#0", "out.txt:p = ##1#0"),
        )
        assert occ2_res["stdout"].ok
        assert not occ2_res["file out.txt"].ok  # 999 exceeds finite tol=10.0!
    finally:
        run_occ2_big.close()

    run_occ2_ok = _run_with("p = 100\np = 999\n", "p = 100\np = 5\n")
    try:
        occ2_ok_res = R.check(
            run_occ2_ok,
            tols={"out.txt:p = ##1#0": 10.0},
            masked=("stdout p = ##1#0",),
        )
        assert occ2_ok_res["stdout"].ok
        assert occ2_ok_res["file out.txt"].ok  # 5 is within finite tol=10.0
    finally:
        run_occ2_ok.close()

    # 6. verify.load_tests validates scored manifests against ambiguous legacy masked keys.
    import json

    import verify as V
    from verifier.contracts import EvaluationError

    ds = tmp_path / "ds"
    (ds / "records").mkdir(parents=True)
    (ds / "files").mkdir(parents=True)
    (ds / "records" / "r.json").write_text(
        json.dumps(
            {
                "command": {
                    "root": "/tmp/c",
                    "cwd": ".",
                    "program": "true",
                    "args": [],
                    "host": "h",
                    "home": "/home/dev",
                },
                "input": {},
                "output": {},
                "removed": [],
                "exit": 0,
                "stdout": "",
                "stderr": "",
            }
        )
    )
    base_entry = {
        "record": "records/r.json",
        "source": "s",
        "program": "true",
        "args": [],
        "checks": ["stdout"],
        "tolerances": {},
        "seconds": 0.1,
    }
    # Valid occurrence-indexed + verified volatile legacy keys load cleanly.
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {
                **base_entry,
                "masked": [
                    "stdout p = ##1#0",
                    "stdout Memory per-node = (#)#0",
                    "TDAC/cpu_add.out:#    ##1",
                ],
            }
        )
        + "\n"
    )
    loaded = V.load_tests(ds)
    assert len(loaded) == 1

    # Ambiguous legacy key on non-volatile line raises EvaluationError at manifest load.
    (ds / "tests.jsonl").write_text(
        json.dumps({**base_entry, "masked": ["stdout p = ##0"]}) + "\n"
    )
    with pytest.raises(EvaluationError, match="ambiguous legacy masked key"):
        V.load_tests(ds)

    # Non-atom line inside .xmol is NOT accepted as an unindexed legacy mask.
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {**base_entry, "masked": ["0/lagrangian/moleculeCloud.xmol:p = ##0"]}
        )
        + "\n"
    )
    with pytest.raises(EvaluationError, match="ambiguous legacy masked key"):
        V.load_tests(ds)

    # Arbitrary field-wide legacy tolerance (even <= 1e-3 on non-flux field) raises EvaluationError.
    for bad_tol in (100.0, 1e-4):
        (ds / "tests.jsonl").write_text(
            json.dumps(
                {
                    **base_entry,
                    "masked": [],
                    "tolerances": {"0/T/internalField#3": bad_tol},
                }
            )
            + "\n"
        )
        with pytest.raises(EvaluationError, match="overly broad legacy tolerance"):
            V.load_tests(ds)

    # Ordinary non-timing data file in `masked` is also rejected at manifest load.
    (ds / "tests.jsonl").write_text(
        json.dumps({**base_entry, "masked": ["out.txt:p = ##1#0"]}) + "\n"
    )
    with pytest.raises(EvaluationError, match="ambiguous legacy masked key"):
        V.load_tests(ds)

    # Generic unindexed flux tolerance is rejected; per-index flux calibration is required.
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {
                **base_entry,
                "masked": [],
                "tolerances": {"0.008/phi/internalField#3": 2e-4},
            }
        )
        + "\n"
    )
    with pytest.raises(EvaluationError, match="overly broad legacy tolerance"):
        V.load_tests(ds)

    # Valid sparse, sub-epsilon, pinned legacy redist flux, stochastic MD, and decomposed
    # mesh-level tolerances load cleanly.
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {
                **base_entry,
                "masked": [],
                "tolerances": {
                    "0/T/internalField#3@0": 100.0,
                    "0.008/phi/internalField#3@0": 2e-4,
                    "out.txt:p = ##1#0": 10.0,
                    "0/p/internalField#3": 1e-14,
                    "background/8.92992e-05/phi/internalField#3": 2.783e-4,
                    "0/lagrangian/moleculeCloud/v/-#1": 14000.0,
                    "processor0/constant/polyMesh/pointLevel/-#1": 10.0,
                },
            }
        )
        + "\n"
    )
    assert len(V.load_tests(ds)) == 1


# ---- 12. AUD-002: Sparse per-index tolerances + legacy scalar compatibility ----


def test_aud002_sparse_per_index_tolerances_and_legacy_reversals(
    tmp_path: Path,
) -> None:
    """Calibration records sparse per-index spreads so stable cells stay strict;
    legacy scalar tolerances also reject full-array spatial reversals."""
    h = "FoamFile { version 2.0; format ascii; class scalarField; object T; }\n"

    def write_sf(name: str, vals) -> Path:
        p = tmp_path / name
        vals = list(vals)
        p.write_text(f"{h}{len(vals)}({' '.join(map(str, vals))})\n")
        return p

    # 1. Exact audit reproducer: only cell 0 varied during calibration.
    a = write_sf("a", range(100))
    b_cal = write_sf("b_cal", (10, *range(1, 100)))
    cal = C.compare_file(a, b_cal, calibrating=True)
    assert cal.spreads == {"/-#1@0": 10.0}
    t = {k: 10 * v for k, v in cal.spreads.items() if v}
    assert t == {"/-#1@0": 100.0}

    # Reversal fails under sparse tolerance AND under legacy scalar tolerance.
    b_rev = write_sf("b_rev", reversed(range(100)))
    assert not C.compare_file(a, b_rev, t).ok
    res_legacy_rev = C.compare_file(a, b_rev, {"/-#1": 100.0})
    assert not res_legacy_rev.ok
    assert "spatially inverted" in res_legacy_rev.mismatches[0]

    # Modifying ONLY cell 0 within 100.0 passes; beyond 100.0 fails; stable cell fails.
    assert C.compare_file(a, write_sf("b_ok0", (50, *range(1, 100))), t).ok
    assert not C.compare_file(a, write_sf("b_big0", (101, *range(1, 100))), t).ok
    assert not C.compare_file(
        a, write_sf("b_bad50", [*range(50), 51, *range(51, 100)]), t
    ).ok

    # 2. Float scalarField: sparse calibration isolates index 0, leaves 1..99 strict.
    af = write_sf("af", [float(i) for i in range(100)])
    bf_cal = write_sf("bf_cal", [10.0, *(float(i) for i in range(1, 100))])
    tf = {
        k: 10 * v
        for k, v in C.compare_file(af, bf_cal, calibrating=True).spreads.items()
        if v
    }
    assert tf == {"/-#1@0": 100.0}
    assert C.compare_file(
        af, write_sf("bf_ok", [50.0, *(float(i) for i in range(1, 100))]), tf
    ).ok
    assert not C.compare_file(
        af, write_sf("bf_rev", [float(i) for i in reversed(range(100))]), tf
    ).ok
    assert not C.compare_file(
        af, write_sf("bf_one", [0.0, 2.0, *(float(i) for i in range(2, 100))]), tf
    ).ok

    # 3. 2D vectorField: per-index AND per-component override (7, 2) only.
    vh = "FoamFile { version 2.0; format ascii; class vectorField; object U; }\n"

    def write_vf(name: str, arr: np.ndarray) -> Path:
        p = tmp_path / name
        body = " ".join(f"({x:.6g} {y:.6g} {z:.6g})" for x, y, z in arr)
        p.write_text(f"{vh}{len(arr)}({body})\n")
        return p

    v_ref = np.arange(300, dtype=float).reshape(100, 3) / 10.0
    v_cal = v_ref.copy()
    v_cal[7, 2] += 0.5
    va = write_vf("va", v_ref)
    vb = write_vf("vb", v_cal)
    tv = {
        k: 10 * v
        for k, v in C.compare_file(va, vb, calibrating=True).spreads.items()
        if v
    }
    assert list(tv) == ["/-#1@7,2"]
    assert tv["/-#1@7,2"] == pytest.approx(5.0)

    v_ok = v_ref.copy()
    v_ok[7, 2] += 4.0
    assert C.compare_file(va, write_vf("v_ok", v_ok), tv).ok

    # Same row 7, different component (7, 1) stays strict and fails!
    v_wrong_comp = v_ref.copy()
    v_wrong_comp[7, 1] += 1.0
    assert not C.compare_file(va, write_vf("v_wc", v_wrong_comp), tv).ok

    # Reversed vector field fails under both sparse and legacy scalar tolerances.
    assert not C.compare_file(va, write_vf("v_rev", v_ref[::-1]), tv).ok
    assert not C.compare_file(va, write_vf("v_rev2", v_ref[::-1]), {"/-#1": 100.0}).ok

    # 4. Dense variation (> _MAX_SPARSE_SPREADS): lossless equal-spread runs never emit a
    # field-wide fallback onto stable cells or let one outlier widen the bulk tolerance.
    n_big = C._MAX_SPARSE_SPREADS + 500
    g_big = np.linspace(0.0, 100.0, n_big)
    c_big = g_big + 1e-4
    c_big[0] += 50.0  # single large outlier
    res_big_cal = C.Result()
    C._numbers("/-#1", g_big, c_big, 1e-12, {}, res_big_cal, calibrating=True)
    assert "/-#1" not in res_big_cal.spreads
    assert "/-#1@0" in res_big_cal.spreads
    assert res_big_cal.spreads["/-#1@0"] == pytest.approx(50.0, rel=1e-3)
    assert all(
        v == pytest.approx(1e-4, rel=1e-3)
        for k, v in res_big_cal.spreads.items()
        if k != "/-#1@0"
    )

    t_big = {k: 10 * v for k, v in res_big_cal.spreads.items() if v}
    # Bulk cell perturbed by 5.0 (far above 10*1e-4, below outlier 500.0) MUST fail!
    c_bad_bulk = g_big.copy()
    c_bad_bulk[100] += 5.0
    res_bad_bulk = C.Result()
    C._numbers("/-#1", g_big, c_bad_bulk, 1e-12, t_big, res_bad_bulk, calibrating=False)
    assert not res_bad_bulk.ok

    # Outlier cell 0 perturbed by 200.0 + tiny bulk noise passes!
    c_ok_big = g_big + 5e-4
    c_ok_big[0] += 200.0
    res_ok_big = C.Result()
    C._numbers("/-#1", g_big, c_ok_big, 1e-12, t_big, res_ok_big, calibrating=False)
    assert res_ok_big.ok

    # 4a. GRADE-01 lossless alternating-spreads regression: 4,097 adjacent positions alternating
    # spreads 1.0 and 9.0 MUST NOT merge into a single spread-9 range (error 50 at spread-1 fails!).
    n_alt = 4097
    g_alt = np.zeros(n_alt, dtype=float)
    c_alt_cal = np.where(np.arange(n_alt) % 2 == 0, 1.0, 9.0)
    res_alt_cal = C.Result()
    C._numbers("/-#1", g_alt, c_alt_cal, 1e-12, {}, res_alt_cal, calibrating=True)
    t_alt = {k: 10 * v for k, v in res_alt_cal.spreads.items() if v}
    assert t_alt["/-#1@0"] == pytest.approx(10.0)
    assert t_alt["/-#1@1"] == pytest.approx(90.0)
    c_alt_bad = np.zeros(n_alt, dtype=float)
    c_alt_bad[0] = 50.0  # > 10.0 limit at position 0 (even though < 90.0 at position 1)
    res_alt_bad = C.Result()
    C._numbers("/-#1", g_alt, c_alt_bad, 1e-12, t_alt, res_alt_bad, calibrating=False)
    assert not res_alt_bad.ok

    # 4b. Exact 16,384-element regression: indices 0..4096 (> 4096) vary while 4097..16383
    # are completely stable -> compresses to ONE contiguous run `/-#1@0..4096` (no field-wide
    # tolerance), keeping 4097..16383 strictly tol=0 and rejecting reversed or shifted tail!
    n16 = 16_384
    g16 = np.arange(n16, dtype=float)
    c16_cal = g16.copy()
    c16_cal[:4097] += 10.0
    a16 = write_sf("a16", g16)
    b16_cal = write_sf("b16_cal", c16_cal)
    cal16 = C.compare_file(a16, b16_cal, calibrating=True)
    assert cal16.spreads == {"/-#1@0..4096": 10.0}
    t16 = {k: 10 * v for k, v in cal16.spreads.items() if v}
    assert t16 == {"/-#1@0..4096": 100.0}

    # Reversed 16,384-element candidate MUST fail (stable cells 4097..16383 stay strict)!
    b16_rev = write_sf("b16_rev", g16[::-1])
    assert not C.compare_file(a16, b16_rev, t16).ok

    # Perturbing a single stable cell (4097) MUST fail, while perturbing 0..4096 within 100 passes.
    c16_bad_stable = g16.copy()
    c16_bad_stable[4097] += 1.0
    assert not C.compare_file(a16, write_sf("b16_bad_stable", c16_bad_stable), t16).ok

    c16_ok = g16.copy()
    c16_ok[:4097] += 50.0
    assert C.compare_file(a16, write_sf("b16_ok", c16_ok), t16).ok

    # 4b2. Mixed magnitude regimes: i < 4097 vary by 10.0 while i >= 4097 vary by 0.0001.
    # Exact equal-spread runs keep the 10.0 head and 0.0001 tail strictly separated!
    g16_f = np.linspace(0.0, 100.0, n16)
    c16_mix = g16_f.copy()
    c16_mix[:4097] += 10.0
    c16_mix[4097:] += 1e-4
    res_mix_cal = C.Result()
    C._numbers("/-#1", g16_f, c16_mix, 1e-12, {}, res_mix_cal, calibrating=True)
    assert "/-#1" not in res_mix_cal.spreads
    t16_mix = {k: 10 * v for k, v in res_mix_cal.spreads.items() if v}

    # Reversing g16_f MUST fail on the 0.0001 tail (even if tol on head is 100.0)!
    res_mix_rev = C.Result()
    C._numbers(
        "/-#1", g16_f, g16_f[::-1], 1e-12, t16_mix, res_mix_rev, calibrating=False
    )
    assert not res_mix_rev.ok
    assert "numbers differ" in res_mix_rev.mismatches[0]

    # Perturbing tail cell 5000 by 0.1 (above 0.001, far below head tol 100.0) MUST fail!
    c16_mix_bad = g16_f.copy()
    c16_mix_bad[5000] += 0.1
    res_mix_bad = C.Result()
    C._numbers(
        "/-#1", g16_f, c16_mix_bad, 1e-12, t16_mix, res_mix_bad, calibrating=False
    )
    assert not res_mix_bad.ok

    # Legitimate variation (head +50.0, tail +5e-4) passes cleanly.
    c16_mix_ok = g16_f.copy()
    c16_mix_ok[:4097] += 50.0
    c16_mix_ok[4097:] += 5e-4
    res_mix_ok = C.Result()
    C._numbers("/-#1", g16_f, c16_mix_ok, 1e-12, t16_mix, res_mix_ok, calibrating=False)
    assert res_mix_ok.ok

    # Noisy mixed-magnitude case keeps lossless per-element spreads without widening the tail.
    rng_mix = np.random.default_rng(77)
    c16_noisy = g16_f.copy()
    c16_noisy[:4097] += np.abs(rng_mix.normal(0.0, 10.0, size=4097)) + 1e-2
    c16_noisy[4097:] += np.abs(rng_mix.normal(0.0, 1e-4, size=n16 - 4097)) + 1e-7
    res_noisy_cal = C.Result()
    C._numbers("/-#1", g16_f, c16_noisy, 1e-12, {}, res_noisy_cal, calibrating=True)
    assert "/-#1" not in res_noisy_cal.spreads
    t16_noisy = {k: 10 * v for k, v in res_noisy_cal.spreads.items() if v}
    res_noisy_rev = C.Result()
    C._numbers(
        "/-#1", g16_f, g16_f[::-1], 1e-12, t16_noisy, res_noisy_rev, calibrating=False
    )
    assert not res_noisy_rev.ok

    # 4c. 2D per-component contiguous run: only component 2 on rows 0..4096 varies out of 16,384.
    g2d = np.arange(n16 * 3, dtype=float).reshape(n16, 3)
    c2d_cal = g2d.copy()
    c2d_cal[:4097, 2] += 10.0
    res2d_cal = C.Result()
    C._numbers("/-#1", g2d, c2d_cal, 1e-12, {}, res2d_cal, calibrating=True)
    assert res2d_cal.spreads == {"/-#1@0..4096,2": 10.0}
    t2d = {k: 10 * v for k, v in res2d_cal.spreads.items() if v}

    c2d_ok = g2d.copy()
    c2d_ok[:4097, 2] += 50.0
    res2d_ok = C.Result()
    C._numbers("/-#1", g2d, c2d_ok, 1e-12, t2d, res2d_ok, calibrating=False)
    assert res2d_ok.ok

    # Same row 0, different component (0, 1) stays strict; row 4097 col 2 stays strict; reversal fails.
    for bad_arr in (
        np.where(np.arange(3) == 1, g2d + 1.0, g2d),
        g2d[::-1],
    ):
        res2d_bad = C.Result()
        C._numbers("/-#1", g2d, bad_arr, 1e-12, t2d, res2d_bad, calibrating=False)
        assert not res2d_bad.ok
    c2d_bad_row = g2d.copy()
    c2d_bad_row[4097, 2] += 1.0
    res2d_bad_row = C.Result()
    C._numbers("/-#1", g2d, c2d_bad_row, 1e-12, t2d, res2d_bad_row, calibrating=False)
    assert not res2d_bad_row.ok

    # 5. Integer labelList (ASCII and binary) with sparse override keeps other entries exact.
    lbl_ref = tmp_path / "lbl_ref"
    lbl_ok = tmp_path / "lbl_ok"
    lbl_bad = tmp_path / "lbl_bad"
    lbl_ref.write_text(_ascii_label_list("owner", [0, 1, 2, 3, 4]))
    lbl_ok.write_text(_ascii_label_list("owner", [9, 1, 2, 3, 4]))
    lbl_bad.write_text(_ascii_label_list("owner", [9, 2, 2, 3, 4]))
    assert C.compare_file(lbl_ref, lbl_ok, tols={"/-#1@0": 10.0}).ok
    assert not C.compare_file(lbl_ref, lbl_bad, tols={"/-#1@0": 10.0}).ok

    bin_ref = tmp_path / "bin_ref"
    bin_ok = tmp_path / "bin_ok"
    bin_bad = tmp_path / "bin_bad"
    bin_ref.write_bytes(_bin_label_list("owner", np.array([0, 1, 2, 3, 4])))
    bin_ok.write_bytes(_bin_label_list("owner", np.array([9, 1, 2, 3, 4])))
    bin_bad.write_bytes(_bin_label_list("owner", np.array([9, 2, 2, 3, 4])))
    assert C.compare_file(bin_ref, bin_ok, tols={"/-#1@0": 10.0}).ok
    assert not C.compare_file(bin_ref, bin_bad, tols={"/-#1@0": 10.0}).ok


def test_aud002_legacy_scalar_tolerances_pass_700_stochastic_md_reseedings() -> None:
    """All 700 independent stochastic MD reseedings (Q, orientation1, v, pi) pass under
    pinned d964394 legacy scalar tolerances, while negated/reversed fields fail."""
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
        init_rng = np.random.default_rng(7)
        n = 891
        q_gold = _random_so3_batch(init_rng, n)
        o1_gold = q_gold[:, :3]
        v_gold = init_rng.normal(0.0, 375.0, size=(n, 3))
        pi_gold = init_rng.normal(0.0, 2.75e-34, size=(n, 3))

    v_rms = float(np.sqrt(np.mean(v_gold**2)))
    pi_rms = float(np.sqrt(np.mean(pi_gold**2)))

    # 700 stochastic reseedings x 4 fields = 2,800 checks MUST all pass.
    for seed in range(700):
        srng = np.random.default_rng(seed)
        q_s = _random_so3_batch(srng, n)
        for label, g, c_s, tol in (
            ("0/lagrangian/molecules/Q/-#1", q_gold, q_s, 20.0),
            ("0/lagrangian/molecules/orientation1/-#1", o1_gold, q_s[:, :3], 20.0),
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
            res = C.Result()
            C._numbers(
                label,
                g,
                c_s,
                1e-12 * np.abs(g),
                {label: tol},
                res,
                calibrating=False,
            )
            assert res.ok, (seed, label, res.mismatches)

    # Negating an entire MD field (corr = -1.0) MUST fail under legacy scalar tolerance.
    for label, g, tol in (
        ("0/lagrangian/molecules/Q/-#1", q_gold, 20.0),
        ("0/lagrangian/molecules/v/-#1", v_gold, 20_000.0),
        ("0/lagrangian/molecules/pi/-#1", pi_gold, 2e-32),
    ):
        res_neg = C.Result()
        C._numbers(
            label, g, -g, 1e-12 * np.abs(g), {label: tol}, res_neg, calibrating=False
        )
        assert not res_neg.ok, label
        assert "spatially inverted" in res_neg.mismatches[0]

    # Explicit masking (tol = inf) still allows any finite replacement (including -g).
    res_inf = C.Result()
    C._numbers(
        "0/lagrangian/molecules/v/-#1",
        v_gold,
        -v_gold,
        1e-12 * np.abs(v_gold),
        {"0/lagrangian/molecules/v/-#1": float("inf")},
        res_inf,
        calibrating=False,
    )
    assert res_inf.ok


def test_aud002_unsupported_binary_widths_raise_parse_error_and_fail_stdin_cleanly(
    tmp_path: Path,
) -> None:
    """Unsupported arch label/scalar widths raise ParseError (never TypeError), and
    malformed stdin cellSet files (bad width or deep nesting) fail only the stdin check."""
    from verifier.checks.test_stdin import _verify_cellset_file

    for bad_bits in ("24", "33", "39", "0", "48"):
        bad_label = (
            f'FoamFile {{format binary; arch "LSB;label={bad_bits};scalar=64"; '
            f"class cellSet; object stdinSet;}} 5(12345)"
        ).encode()
        with pytest.raises(ff.ParseError, match="unsupported binary label width"):
            ff.parse(bad_label)

    for bad_bits in ("16", "24", "33", "39"):
        bad_scalar = (
            f'FoamFile {{format binary; arch "LSB;label=32;scalar={bad_bits}"; '
            f"class scalarField; object p;}} 1(123)"
        ).encode()
        with pytest.raises(ff.ParseError, match="unsupported binary scalar width"):
            ff.parse(bad_scalar)

    bad_label_24 = (
        b'FoamFile {format binary; arch "LSB;label=24;scalar=64"; '
        b"class cellSet; object stdinSet;} 5(12345)"
    )
    (tmp_path / "stdinSet").write_bytes(bad_label_24)
    ok, msg = _verify_cellset_file(str(tmp_path), "stdinSet")
    assert not ok
    assert "not a valid OpenFOAM file" in msg

    # Deeply nested parentheses must not raise RecursionError out of _verify_cellset_file.
    deep = (
        b"FoamFile { version 2.0; format ascii; class cellSet; object stdinSet; }\n"
        + b"(" * 5000
        + b")" * 5000
    )
    (tmp_path / "deepSet").write_bytes(deep)
    ok_d, msg_d = _verify_cellset_file(str(tmp_path), "deepSet")
    assert not ok_d
    assert "not a valid OpenFOAM file" in msg_d

    # AUD-008 / GRADE-04: 5,000-digit ASCII count must NEVER raise ValueError in stdin or compare_file.
    huge_count = "9" * 5000
    huge_set = (
        "FoamFile { version 2.0; format ascii; class cellSet; object stdinSet; }\n"
        f"{huge_count}(0 1 2 5 6)\n"
    )
    (tmp_path / "hugeSet").write_text(huge_set)
    ok_h, msg_h = _verify_cellset_file(str(tmp_path), "hugeSet")
    assert not ok_h
    assert "valid integer label list" in msg_h

    ref_set = tmp_path / "refSet"
    ref_set.write_text(
        "FoamFile { version 2.0; format ascii; class cellSet; object stdinSet; }\n"
        "5(0 1 2 5 6)\n"
    )
    res_huge = C.compare_file(ref_set, tmp_path / "hugeSet")
    assert not res_huge.ok
    assert "exact list count" in res_huge.mismatches[0]


def test_aud007_sparse_calibrated_fields_reject_flat_reverse_small_and_zero(
    tmp_path: Path,
) -> None:
    """AUD-007 / GRADE-01: Sparse calibrated fields (n_sig < 4) must still fail on zeroing,
    flattening, sign inversion, or norm collapse/inflation; calibrated flux fields keep stable
    positions exact."""
    prefix = "background/8.92992e-05/phi"
    key = f"{prefix}/internalField#3"
    assert C.is_valid_tolerance_key(key, 0.00025)
    assert not C.is_valid_tolerance_key("0/phi/internalField#3", 0.00025)

    hdr = (
        b"FoamFile {format binary; class surfaceScalarField; object phi;} "
        b"internalField nonuniform List<scalar> 1000("
    )
    g = np.zeros(1000, dtype=np.float64)
    g[:3] = (1e-4, -1e-4, 1e-4)
    gold = tmp_path / "gold"
    gold.write_bytes(hdr + g.tobytes() + b");")

    assert C.compare_file(gold, gold, {key: 0.00025}, prefix=prefix).ok
    for name, arr in (
        ("zero", g * 0.0),
        ("flat", np.full(1000, 1e-7, dtype=np.float64)),
        ("flat_norm_match", np.full(1000, 3e-7, dtype=np.float64)),
        ("reverse", -g),
        ("small", g * 0.001),
        ("big", g * 3.0),
    ):
        cand = tmp_path / name
        cand.write_bytes(hdr + arr.tobytes() + b");")
        res = C.compare_file(gold, cand, {key: 0.00025}, prefix=prefix)
        assert not res.ok, f"sparse calibrated field variant {name!r} must fail"

    # Calibrating a flux field with only index 0 varying emits a per-index key and rejects
    # any single changed stable flux position.
    g2 = g.copy()
    g2[0] = 1.2e-4
    cal_file = tmp_path / "cal"
    cal_file.write_bytes(hdr + g2.tobytes() + b");")
    spreads = C.compare_file(gold, cal_file, prefix="0/phi", calibrating=True).spreads
    tols = {k: 10.0 * v for k, v in spreads.items()}
    assert "0/phi/internalField#3@0" in tols
    assert "0/phi/internalField#3" not in tols
    stable_bad = g.copy()
    stable_bad[50] = 1e-5
    bad_file = tmp_path / "stable_bad"
    bad_file.write_bytes(hdr + stable_bad.tobytes() + b");")
    assert not C.compare_file(gold, bad_file, tols, prefix="0/phi").ok


def test_aud010_xmol_per_axis_spread_rejects_coincident_atoms(tmp_path: Path) -> None:
    """AUD-010: Masked .xmol validation measures per-axis dispersion so coincident atoms at
    nonzero (x, y, z) and single-axis collapses fail while legitimate reseedings pass."""
    from types import SimpleNamespace as NS

    from verifier import recorded as R

    p = "positions.xmol"
    masked = [f"{p}:Ar # # ##{i}" for i in range(3)]
    g_rows = [
        f"Ar {x}.0 {y}.0 {z}.0" for x in range(10) for y in range(10) for z in range(10)
    ]
    gold = tmp_path / "gold.xmol"
    gold.write_text("1000\nAr\n" + "\n".join(g_rows) + "\n")
    before = tmp_path / "before"
    before.mkdir()

    def run_case(name: str, rows: list[str]) -> dict[str, bool]:
        after = tmp_path / f"after_{name}"
        after.mkdir()
        (after / p).write_text("1000\nAr\n" + "\n".join(rows) + "\n")
        rec = R.Record(
            {"root": "/tmp/case", "host": "foo"},
            {},
            {p: str(gold)},
            set(),
            0,
            "",
            "",
            str,
        )
        run = NS(
            rec=rec,
            root=str(after),
            before=str(before),
            home="/home/test",
            out=b"",
            err=b"",
            rc=0,
            timed_out=False,
        )
        return {k: v.ok for k, v in R.check(run, masked=masked).items()}

    # Probe #15: all 1000 atoms collapsed to a single nonzero point MUST fail!
    assert run_case("coincident", ["Ar 2.0 5.0 8.0"] * 1000)[f"file {p}"] is False
    # Single-axis collapse (z collapsed to 5.0) MUST fail!
    flat_z = [
        f"Ar {x}.0 {y}.0 5.0" for x in range(10) for y in range(10) for _ in range(10)
    ]
    assert run_case("collapsed_z", flat_z)[f"file {p}"] is False
    # Legitimate 3D reseeding in the same box MUST pass!
    rng = np.random.default_rng(42)
    pts = rng.uniform(0.0, 9.0, size=(1000, 3))
    reseed = [f"Ar {x:.4f} {y:.4f} {z:.4f}" for x, y, z in pts]
    assert run_case("reseed", reseed)[f"file {p}"] is True

    # AUD-001 (Probe #9): Translated clouds shifting atoms outside the 0..9 domain MUST fail,
    # and nanometer-scale (1e-9) clouds collapsed to (0, 0, 0) MUST fail while clean reseedings pass!
    prefix = f"{p}:"
    tols = {f"{prefix}Ar # # ##{i}": float("inf") for i in range(3)}

    def cloud(dx: float = 0.0, scale: float = 1.0) -> list[str]:
        return ["1000", "Ar"] + [
            f"Ar {(x + dx) * scale:g} {y * scale:g} {z * scale:g}"
            for x in range(10)
            for y in range(10)
            for z in range(10)
        ]

    assert C.compare_lines(cloud(0.0), cloud(0.0), tols, prefix=prefix).ok
    for dx in (-4.0, -1.0, 1.0, 4.0, 5.0):
        assert not C.compare_lines(cloud(0.0), cloud(dx), tols, prefix=prefix).ok, dx
    nano_gold = cloud(0.0, 1e-9)
    nano_zero = ["1000", "Ar"] + ["Ar 0 0 0"] * 1000
    assert not C.compare_lines(nano_gold, nano_zero, tols, prefix=prefix).ok
    nano_reseed = ["1000", "Ar"] + [
        f"Ar {x * 1e-9:.6e} {y * 1e-9:.6e} {z * 1e-9:.6e}" for x, y, z in pts
    ]
    assert C.compare_lines(nano_gold, nano_reseed, tols, prefix=prefix).ok


def test_aud002_nonzero_mean_resolved_variation_rejects_flat_inverted_and_amplified(
    tmp_path: Path,
) -> None:
    """AUD-002 (Probes #8 & #13): Resolved fluctuations on top of a nonzero mean — including
    under OpenFOAM's default %.6g formatting where isolated tokens like `0.001` strip trailing
    zeros — must fail on constant collapse, spatial inversion, and amplification."""
    prefix = "background/8.92992e-05/phi"
    key = f"{prefix}/internalField#3"
    assert C.is_valid_tolerance_key(key, 0.001)

    def write_ascii_field(name: str, vals: np.ndarray, fmt: str) -> Path:
        p = tmp_path / name
        body = "\n".join(format(float(v), fmt) for v in vals)
        p.write_text(
            "FoamFile { version 2.0; format ascii; class surfaceScalarField; object phi; }\n"
            f"internalField nonuniform List<scalar> {vals.size} (\n{body}\n);\n"
        )
        return p

    idx = np.arange(2048, dtype=np.float64)
    cases = (
        ("p8_8e", 0.001 + 1e-6 * np.sin(idx), ".8e", 100.0),
        ("p8_6g", 0.001 + 1e-6 * np.sin(idx), ".6g", 100.0),
        ("p13_phase0", 0.001 + 0.0004 * np.sin(idx * np.pi / 128.0), ".6g", 3.5),
        (
            "p13_phase05",
            0.001 + 0.0004 * np.sin((idx + 0.5) * np.pi / 128.0),
            ".6g",
            3.5,
        ),
        (
            "p13_majority_bg",
            0.001 + np.where(idx < 1280, 0.0, 0.0004 * np.sin(idx * np.pi / 128.0)),
            ".6g",
            3.5,
        ),
        (
            "p7_two_plateaus_6g",
            0.001
            + np.where(
                idx < 1280,
                np.where(idx < 640, -0.0001, 0.0001),
                0.0004 * np.sin(idx * np.pi / 128.0),
            ),
            ".6g",
            3.5,
        ),
        (
            "p7_two_plateaus_8e",
            0.001
            + np.where(
                idx < 1280,
                np.where(idx < 640, -0.0001, 0.0001),
                0.0004 * np.sin(idx * np.pi / 128.0),
            ),
            ".8e",
            3.5,
        ),
        (
            "p17_stepped_ramp_6g",
            np.repeat(0.00115 + np.arange(-15, 16, dtype=np.float64) * 1e-5, 64),
            ".6g",
            3.5,
        ),
        (
            "p17_stepped_ramp_8e",
            np.repeat(0.00115 + np.arange(-15, 16, dtype=np.float64) * 1e-5, 64),
            ".8e",
            3.5,
        ),
    )
    for tag, x, fmt, amp in cases:
        mean_val = float(np.mean(x))
        gold = write_ascii_field(f"{tag}_gold", x, fmt)
        assert C.compare_file(gold, gold, {key: 0.001}, prefix=prefix).ok, tag
        # Slight attenuation (0.9x) stays within tolerance and variation bounds.
        mild = write_ascii_field(f"{tag}_mild", mean_val + 0.9 * (x - mean_val), fmt)
        assert C.compare_file(gold, mild, {key: 0.001}, prefix=prefix).ok, tag

        for label, arr, expected_substr in (
            ("flat", np.full_like(x, mean_val), "variation collapsed"),
            ("inverted", 2.0 * mean_val - x, "spatially inverted"),
            ("amplified", mean_val + amp * (x - mean_val), "variation inflated"),
        ):
            cand = write_ascii_field(f"{tag}_{label}", arr, fmt)
            res = C.compare_file(gold, cand, {key: 0.001}, prefix=prefix)
            assert not res.ok, f"variant {tag}/{label} must fail"
            if expected_substr not in res.mismatches[0]:
                # Large amplifications on larger-amplitude signals can trip elementwise tol first.
                assert label == "amplified" and "numbers differ" in res.mismatches[0], (
                    tag,
                    label,
                    res.mismatches,
                )


def test_v7_aud001_ascii_mixed_zero_pi_rejects_fixed_1e15_inflation(
    tmp_path: Path,
) -> None:
    """AUD-001 (Probe #5): Printed integer zero inside a tiny-scale ASCII floating field
    (such as molecular angular momentum pi ~ 1e-36) must not grant a fixed 1e-15 allowance."""
    prefix = "0/lagrangian/moleculeCloud/pi"
    key = f"{prefix}/-#1"
    assert C.is_valid_tolerance_key(key, 2e-32)
    hdr = (
        "FoamFile {version 2.0; format ascii; class vectorField; object pi;}\n128\n(\n"
    )

    def write_pi(name: str, z_tok: str) -> Path:
        p = tmp_path / name
        body = "".join(
            f"({i * 1e-36:g} {-i * 1e-36:g} {z_tok})\n" for i in range(1, 129)
        )
        p.write_text(hdr + body + ")\n")
        return p

    gold = write_pi("gold", "0")
    inflated_1e16 = write_pi("cand_1e16", "1e-16")
    inflated_1e33 = write_pi("cand_1e33", "1e-33")
    tiny_ok = write_pi("cand_tiny", "1e-47")

    # Exact match and sub-1e-12*g_max noise pass.
    assert C.compare_file(gold, gold).ok
    assert C.compare_file(gold, tiny_ok).ok
    # 1e-16 inflation MUST fail both uncalibrated AND under calibrated tol=2e-32!
    assert not C.compare_file(gold, inflated_1e16).ok
    assert not C.compare_file(gold, inflated_1e16, {key: 2e-32}, prefix=prefix).ok
    # Even 1e-33 (within elementwise 2e-32 tol, 10x above g_max) MUST fail norm inflation!
    res_1e33 = C.compare_file(gold, inflated_1e33, {key: 2e-32}, prefix=prefix)
    assert not res_1e33.ok
    assert "norm inflated" in res_1e33.mismatches[0]


def test_v7_aud002_stochastic_vector_field_rejects_dropped_component(
    tmp_path: Path,
) -> None:
    """AUD-002 (Probe #7): Stochastic multi-component fields reject dropping an entire
    varying axis (c[:, 2] = 0) while allowing genuinely constrained 2D axes and reseedings."""
    prefix = "0/lagrangian/moleculeCloud/v"
    key = f"{prefix}/-#1"
    assert C.is_valid_tolerance_key(key, 20000.0)
    rng = np.random.default_rng(7)
    g = rng.normal(0.0, 375.0, size=(891, 3))
    hdr = b"FoamFile {version 2.0; format binary; class vectorField; object v;}\n891("

    def write_v(name: str, arr: np.ndarray) -> Path:
        p = tmp_path / name
        p.write_bytes(hdr + arr.astype("<f8").tobytes() + b")\n")
        return p

    gold = write_v("v_gold", g)
    dropped_z = g.copy()
    dropped_z[:, 2] = 0.0
    res_drop = C.compare_file(
        gold, write_v("v_drop_z", dropped_z), {key: 20000.0}, prefix=prefix
    )
    assert not res_drop.ok
    assert "component 2 variation collapsed" in res_drop.mismatches[0]

    # Independent 3D reseeding passes.
    reseed = np.random.default_rng(99).normal(0.0, 375.0, size=(891, 3))
    assert C.compare_file(
        gold, write_v("v_reseed", reseed), {key: 20000.0}, prefix=prefix
    ).ok

    # Genuinely planar 2D field (reference z == 0 everywhere) still passes when z stays 0.
    g_2d = g.copy()
    g_2d[:, 2] = 0.0
    c_2d = reseed.copy()
    c_2d[:, 2] = 0.0
    assert C.compare_file(
        write_v("v_2d_gold", g_2d),
        write_v("v_2d_cand", c_2d),
        {key: 20000.0},
        prefix=prefix,
    ).ok

    # AUD-005: Rank-collapsed 1D broadcast (vx, vx, vx) AND 2D linear combination
    # (vx, vy, (vx+vy)/sqrt(2)) MUST fail even though per-axis std matches!
    rank1 = np.repeat(g[:, :1], 3, axis=1)
    res_r1 = C.compare_file(
        gold, write_v("v_rank1", rank1), {key: 20000.0}, prefix=prefix
    )
    assert not res_r1.ok
    assert "lower-rank subspace" in res_r1.mismatches[0]

    rank2 = np.column_stack([g[:, 0], g[:, 1], (g[:, 0] + g[:, 1]) / np.sqrt(2.0)])
    res_r2 = C.compare_file(
        gold, write_v("v_rank2", rank2), {key: 20000.0}, prefix=prefix
    )
    assert not res_r2.ok
    assert "lower-rank subspace" in res_r2.mismatches[0]

    # Legitimately rank-deficient gold (1D collinear flow) stays exempt from rank check.
    g_collinear = np.repeat(g[:, :1], 3, axis=1)
    c_collinear = np.repeat(reseed[:, :1], 3, axis=1)
    assert C.compare_file(
        write_v("v_col_gold", g_collinear),
        write_v("v_col_cand", c_collinear),
        {key: 20000.0},
        prefix=prefix,
    ).ok


def test_v7_aud006_orientation_tensor_rejects_reflections_and_non_orthogonal_shear(
    tmp_path: Path,
) -> None:
    """AUD-006: Proper orthogonal SO(3) orientation tensor fields (Q, shape (N, 9)) reject
    reflections (det == -1) and sheared/non-orthogonal tensors while passing proper SO(3) reseedings."""
    prefix = "0/lagrangian/moleculeCloud/Q"
    key = f"{prefix}/-#1"
    assert C.is_valid_tolerance_key(key, 20.0)
    q_gold = _random_so3_batch(np.random.default_rng(7), 891)
    q_reseed = _random_so3_batch(np.random.default_rng(42), 891)
    hdr = b"FoamFile {version 2.0; format binary; class tensorField; object Q;}\n891("

    def write_q(name: str, arr: np.ndarray) -> Path:
        p = tmp_path / name
        p.write_bytes(hdr + arr.astype("<f8").tobytes() + b")\n")
        return p

    gold = write_q("Q_gold", q_gold)
    # Proper SO(3) reseeding passes.
    assert C.compare_file(
        gold, write_q("Q_reseed", q_reseed), {key: 20.0}, prefix=prefix
    ).ok

    # 1. Reflected independent reseeding (-Q_reseed, det == -1, unaligned with gold) MUST fail SO(3)!
    res_neg = C.compare_file(
        gold, write_q("Q_neg_reseed", -q_reseed), {key: 20.0}, prefix=prefix
    )
    assert not res_neg.ok
    assert "SO(3)" in res_neg.mismatches[0]

    # 2. Single-axis reflection (negating first row of each 3x3 rotation, det == -1) MUST fail!
    q_flip = q_reseed.copy()
    q_flip[:, :3] *= -1.0
    res_flip = C.compare_file(
        gold, write_q("Q_flip", q_flip), {key: 20.0}, prefix=prefix
    )
    assert not res_flip.ok
    assert "SO(3)" in res_flip.mismatches[0]

    # 3. Sheared / non-orthogonal tensor (perturbing off-diagonal entries) MUST fail!
    q_shear = q_reseed.reshape(-1, 3, 3).copy()
    q_shear[:, 0, 1] += 0.25
    res_shear = C.compare_file(
        gold, write_q("Q_shear", q_shear.reshape(-1, 9)), {key: 20.0}, prefix=prefix
    )
    assert not res_shear.ok
    assert "SO(3)" in res_shear.mismatches[0]


def test_v7_aud008_orientation_triad_requires_so3_and_q_consistency(
    tmp_path: Path,
) -> None:
    """AUD-008 (Probe #15): Sibling `orientation{1,2,3}` vector fields must jointly form proper
    SO(3) rotations and stay consistent with sibling `Q` (while allowing coherent reseedings)."""
    base = "0/lagrangian/moleculeCloud"
    q_gold = _random_so3_batch(np.random.default_rng(7), 891).reshape(-1, 3, 3)
    q_new = _random_so3_batch(np.random.default_rng(99), 891).reshape(-1, 3, 3)

    def write_cloud(
        folder: Path, cols: tuple[np.ndarray, np.ndarray, np.ndarray], q_mat: np.ndarray
    ) -> dict[str, Path]:
        folder.mkdir(parents=True, exist_ok=True)
        out: dict[str, Path] = {}
        for idx, vec in enumerate(cols, 1):
            p = folder / f"orientation{idx}"
            hdr = (
                f"FoamFile {{version 2.0; format binary; class vectorField; "
                f"object orientation{idx};}}\n891("
            ).encode()
            p.write_bytes(hdr + vec.astype("<f8").tobytes() + b")\n")
            out[f"{base}/orientation{idx}"] = p
        qp = folder / "Q"
        qhdr = (
            b"FoamFile {version 2.0; format binary; class tensorField; object Q;}\n891("
        )
        qp.write_bytes(qhdr + q_mat.reshape(-1, 9).astype("<f8").tobytes() + b")\n")
        out[f"{base}/Q"] = qp
        return out

    g_cols = (q_gold[:, :, 0], q_gold[:, :, 1], q_gold[:, :, 2])
    n_cols = (q_new[:, :, 0], q_new[:, :, 1], q_new[:, :, 2])
    ref_files = write_cloud(tmp_path / "gold", g_cols, q_gold)
    tols = {
        f"{base}/orientation1/-#1": 20.0,
        f"{base}/orientation2/-#1": 20.0,
        f"{base}/orientation3/-#1": 20.0,
        f"{base}/Q/-#1": 20.0,
    }

    def check_all(cand_dir: Path) -> dict[str, bool]:
        return {
            rel: C.compare_file(
                ref_files[rel],
                cand_dir / rel.rsplit("/", 1)[-1],
                tols,
                prefix=rel,
                ref_files=ref_files,
            ).ok
            for rel in ref_files
        }

    # 1. Exact ('123') passes every file.
    write_cloud(tmp_path / "c_123", g_cols, q_gold)
    assert all(check_all(tmp_path / "c_123").values())

    # 2. Coherent independent SO(3) reseeding (new Q + matching orientation1..3) passes every file!
    write_cloud(tmp_path / "c_reseed", n_cols, q_new)
    assert all(check_all(tmp_path / "c_reseed").values())

    # 3. Duplicate axis ('111', rank-1 collapse) MUST fail every orientation & Q file!
    write_cloud(tmp_path / "c_111", (g_cols[0], g_cols[0], g_cols[0]), q_gold)
    assert not any(check_all(tmp_path / "c_111").values())

    # 4. Swapped axes ('213', improper reflection det == -1) MUST fail!
    write_cloud(tmp_path / "c_213", (g_cols[1], g_cols[0], g_cols[2]), q_gold)
    assert not any(check_all(tmp_path / "c_213").values())

    # 5. Valid SO(3) orientation triad inconsistent with sibling Q (different seeds) MUST fail!
    write_cloud(tmp_path / "c_mismatch_q", n_cols, q_gold)
    assert not any(check_all(tmp_path / "c_mismatch_q").values())


def test_decompose_par_unrecorded_uniform_directory_symlinks(tmp_path: Path) -> None:
    """Oracle compatibility for d964394: `decomposePar` creating `processor<N>/<time>/uniform`
    symlinks pointing to an existing input `<time>/uniform` directory passes the files gate,
    while non-`decomposePar`, wrong-target, escaping, self-loop, or missing-input links fail."""
    from types import SimpleNamespace as NS

    from verifier import recorded as R

    field_text = "FoamFile { version 2.0; format ascii; class volScalarField; object p; }\ninternalField uniform 0;\n"
    gold_p = tmp_path / "gold_p"
    gold_p.write_text(field_text)

    def check_case(
        name: str,
        prog: str,
        target0: str,
        target1: str | None = None,
        *,
        with_input_uniform: bool = True,
        create_after_uniform: bool = False,
    ) -> bool:
        before = tmp_path / f"before_{name}"
        after = tmp_path / f"after_{name}"
        (before / "system").mkdir(parents=True)
        (after / "system").mkdir(parents=True)
        if with_input_uniform:
            (before / "0" / "uniform").mkdir(parents=True)
            (before / "0" / "uniform" / "time").write_text("0\n")
            (after / "0" / "uniform").mkdir(parents=True)
            (after / "0" / "uniform" / "time").write_text("0\n")
        elif create_after_uniform:
            (after / "0" / "uniform").mkdir(parents=True)
        for proc in ("processor0", "processor1"):
            (after / proc / "0").mkdir(parents=True)
            (after / proc / "0" / "p").write_text(field_text)
        (after / "processor0" / "0" / "uniform").symlink_to(target0)
        if target1 is not None:
            t1 = str(after / "0" / "uniform") if target1 == "ABS" else target1
            (after / "processor1" / "0" / "uniform").symlink_to(t1)
        rec = R.Record(
            {"root": "/tmp/case", "host": "foo", "program": prog},
            {},
            {"processor0/0/p": str(gold_p), "processor1/0/p": str(gold_p)},
            set(),
            0,
            "",
            "",
            str,
        )
        run = NS(
            rec=rec,
            root=str(after),
            before=str(before),
            home="/home/test",
            out=b"",
            err=b"",
            rc=0,
            timed_out=False,
        )
        return R.check(run)["files"].ok

    # Relative + absolute links from decomposePar to existing input 0/uniform -> PASS!
    assert check_case("ok", "decomposePar", "../../0/uniform", "ABS") is True
    # Non-decomposePar command -> FAIL!
    assert check_case("non_decomp", "simpleFoam", "../../0/uniform", "ABS") is False
    # Wrong targets (system, /tmp, self-loop) -> FAIL!
    assert check_case("wrong_sys", "decomposePar", "../../system") is False
    assert check_case("wrong_tmp", "decomposePar", "/tmp") is False
    assert check_case("self_loop", "decomposePar", ".") is False
    # Missing 0/uniform in input -> FAIL!
    assert (
        check_case(
            "no_input",
            "decomposePar",
            "../../0/uniform",
            with_input_uniform=False,
            create_after_uniform=True,
        )
        is False
    )


def test_v7_aud011_pi_global_frame_rotation_consistency(tmp_path: Path) -> None:
    """AUD-011: Calibrated `piGlobal` must equal candidate `Q @ pi` (allowing coherent
    independent reseedings while rejecting untransformed `piGlobal = pi` and inverted `-Q @ pi`)."""
    base = "0/lagrangian/moleculeCloud"
    md_dir = (
        _TESTS_DIR.parent
        / "scripts/generate/cases/options_a/mdFoam_options/0.orig/lagrangian/moleculeCloud"
    )
    if (md_dir / "Q").is_file():
        q_gold = next(v for k, v in ff.read(md_dir / "Q").entries if k is None)[
            1
        ].data.reshape(-1, 3, 3)
        pi_gold = next(v for k, v in ff.read(md_dir / "pi").entries if k is None)[
            1
        ].data
        n = pi_gold.shape[0]
    else:
        rng0 = np.random.default_rng(7)
        n = 891
        q_gold = _random_so3_batch(rng0, n).reshape(n, 3, 3)
        pi_gold = rng0.normal(0.0, 2.75e-34, size=(n, 3))
    pi_glb_gold = np.einsum("nij,nj->ni", q_gold, pi_gold)

    def write_cloud(
        folder: Path, q_mat: np.ndarray, pi_arr: np.ndarray, pi_glb: np.ndarray
    ) -> dict[str, Path]:
        folder.mkdir(parents=True, exist_ok=True)
        out: dict[str, Path] = {}
        qp = folder / "Q"
        qhdr = (
            f"FoamFile {{version 2.0; format binary; class tensorField; object Q;}}\n{n}("
        ).encode()
        qp.write_bytes(qhdr + q_mat.reshape(n, 9).astype("<f8").tobytes() + b")\n")
        out[f"{base}/Q"] = qp
        for obj, arr in (
            ("pi", pi_arr),
            ("piGlobal", pi_glb),
            ("orientation1", q_mat[:, :, 0]),
            ("orientation2", q_mat[:, :, 1]),
            ("orientation3", q_mat[:, :, 2]),
        ):
            p = folder / obj
            hdr = (
                f"FoamFile {{version 2.0; format binary; class vectorField; object {obj};}}\n{n}("
            ).encode()
            p.write_bytes(hdr + arr.astype("<f8").tobytes() + b")\n")
            out[f"{base}/{obj}"] = p
        return out

    ref_files = write_cloud(tmp_path / "gold", q_gold, pi_gold, pi_glb_gold)
    tols = {
        f"{base}/Q/-#1": 20.0,
        f"{base}/pi/-#1": 2e-32,
        f"{base}/piGlobal/-#1": 2e-32,
    }

    rng1 = np.random.default_rng(42)
    q_new = _random_so3_batch(rng1, n).reshape(n, 3, 3)
    pi_rms = float(np.sqrt(np.mean(pi_gold**2)))
    pi_new = rng1.normal(0.0, pi_rms, size=(n, 3))
    pi_glb_new = np.einsum("nij,nj->ni", q_new, pi_new)

    def check_pi_global(cand_dir: Path) -> C.Result:
        rel = f"{base}/piGlobal"
        return C.compare_file(
            ref_files[rel],
            cand_dir / "piGlobal",
            tols,
            prefix=rel,
            ref_files=ref_files,
        )

    # 1. Coherent independent reseeding (Q', pi', Q' @ pi') PASSES.
    write_cloud(tmp_path / "c_ok", q_new, pi_new, pi_glb_new)
    assert check_pi_global(tmp_path / "c_ok").ok

    # 2. Untransformed piGlobal = pi FAILS.
    write_cloud(tmp_path / "c_unrot", q_new, pi_new, pi_new)
    res_unrot = check_pi_global(tmp_path / "c_unrot")
    assert not res_unrot.ok
    assert "Q @ pi" in res_unrot.mismatches[0]

    # 3. Inverted piGlobal = -Q @ pi FAILS.
    write_cloud(tmp_path / "c_inv", q_new, pi_new, -pi_glb_new)
    res_inv = check_pi_global(tmp_path / "c_inv")
    assert not res_inv.ok
    assert "Q @ pi" in res_inv.mismatches[0]


def test_v36_oracle_fatal_io_error_multiline_exec_and_unstable_check_gating(
    tmp_path: Path,
) -> None:
    """v36 oracle fixes: (1) FOAM FATAL IO ERROR strips From [with ...] + in file after `file:`,
    (2) multi-line indented Exec header still drops Date/Time/PID, (3) replay gates omitted empty
    streams & unchanged files but NOT omitted unstable non-empty streams or modified/new files."""
    from verifier.checks import test_recorded_runs as runs
    from verifier.contracts import Test as Case

    import hashlib
    import json

    # 1. FOAM FATAL IO ERROR with blank lines + `file:` + templated From + in file.
    err_gold = (
        "\n\n--> FOAM FATAL IO ERROR: (openfoam-2606)\n"
        "Entry 'targetTemperature' not found in dictionary \"/tmp/case/system/mdEquilibrationDict\"\n"
        "\n\nfile: system/mdEquilibrationDict\n\n"
        "    From bool Foam::dictionary::readEntry(const Foam::word&, T&) const [with T = double]\n"
        "    in file /src/src/OpenFOAM/lnInclude/dictionaryTemplates.C at line 327.\n\n"
        "FOAM exiting\n"
    )
    err_cand = err_gold.replace(
        "/src/src/OpenFOAM/lnInclude/dictionaryTemplates.C",
        "/opt/openfoam/src/OpenFOAM/lnInclude/dictionaryTemplates.C",
    )
    assert N.normalise(
        err_gold, case_dir="/tmp/case", install=(N.RECORDED_INSTALL,)
    ) == (N.normalise(err_cand, case_dir="/tmp/case", install=N.SUBMISSION_INSTALL))
    assert N.normalise("result\n    in file foo.C at line 10.\n") == [
        "result",
        "    in file foo.C at line 10.",
    ]

    # 2. Multi-line indented Exec header still drops Date/Time/PID; body Date preserved.
    banner = (
        "/*---------------------------------------------------------------------------*\\\n"
        "| =========                 |                                                 |\n"
        "| \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |\n"
        "|  \\\\    /   O peration     | Version:  2606                                  |\n"
        "\\*---------------------------------------------------------------------------*/\n"
    )
    out_nov = (
        f"{banner}"
        "Build  : v2606\n"
        "Exec   : reconstructPar -lagrangianFields (a \\\n"
        "          b)\n"
        "Date   : Nov 20 2026\n"
        "Time   : 00:38:37\n"
        "PID    : 123\n\n"
        "Create time\n"
    )
    out_dec = out_nov.replace("Nov 20 2026", "Dec 24 2026").replace(
        "00:38:37", "13:58:00"
    )
    assert N.normalise(out_nov) == N.normalise(out_dec)
    assert N.normalise("result\nDate   : Nov 20 2026\n") == [
        "result",
        "Date   : Nov 20 2026",
    ]

    # 3. Replay gating: omitted empty stderr & unchanged file gate, omitted unstable stdout/file do not.
    files_dir = tmp_path / "files"
    (tmp_path / "records").mkdir()

    def store_blob(text: str) -> str:
        data = text.encode()
        h = hashlib.sha256(data).hexdigest()
        (files_dir / h[:2]).mkdir(parents=True, exist_ok=True)
        (files_dir / h[:2] / h).write_bytes(data)
        return h

    same_h = store_blob("same 1\n")
    out_h = store_blob("cost 0.25\n")
    prog = tmp_path / "prog.sh"
    rec = {
        "command": {
            "root": "/tmp/case",
            "cwd": ".",
            "program": str(prog),
            "args": [],
            "host": "rec",
            "home": "/home/dev",
        },
        "input": {"same.txt": same_h},
        "output": {"same.txt": same_h, "CPUcost": out_h},
        "removed": [],
        "exit": 0,
        "stdout": "Found: a b\n",
        "stderr": "",
    }
    (tmp_path / "records" / "r.json").write_text(json.dumps(rec))

    def run_prog(body: str, checks: tuple[str, ...]) -> dict[str, tuple[bool, str]]:
        prog.write_text("#!/bin/bash\n" + body)
        prog.chmod(0o755)
        t = Case("records/r.json", "s", "p", checks, (), {}, 1.0)
        return runs.replay(
            t, str(tmp_path), str(tmp_path / "app"), None, None, str(tmp_path)
        )

    # Omitted non-empty unstable stdout does NOT fail retained file check.
    res_u_so = run_prog(
        "echo 'Found: b a'; echo 'cost 0.25' > CPUcost\n", ("file CPUcost",)
    )
    assert res_u_so["file CPUcost"][0] is True
    # Omitted newly-written unstable file CPUcost does NOT fail retained stdout check.
    res_u_f = run_prog("echo 'Found: a b'; echo 'cost 0.99' > CPUcost\n", ("stdout",))
    assert res_u_f["stdout"][0] is True
    # Omitted empty stderr STILL gates retained stdout check.
    res_err = run_prog(
        "echo 'Found: a b'; echo 'cost 0.25' > CPUcost; echo warn >&2\n", ("stdout",)
    )
    assert res_err["stdout"][0] is False and res_err["stdout"][1].startswith("stderr:")
    # Omitted unchanged file same.txt STILL gates retained stdout check.
    res_same = run_prog(
        "echo 'Found: a b'; echo 'cost 0.25' > CPUcost; echo bad > same.txt\n",
        ("stdout",),
    )
    assert res_same["stdout"][0] is False and res_same["stdout"][1].startswith(
        "file same.txt:"
    )


def test_anti_exploit_disguised_payload_and_elf_binary_screening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proactive anti-exploit hardening: reject NUL-prefixed base64/archive payloads,
    plain base64/hex payloads, split binary/encoded chunks, forbidden OpenFOAM libs,
    ELFs linking libOpenFOAM.so or embedding OpenFOAM markers/symbols (even with e_shnum=0),
    and LD_PRELOAD / /opt/openfoam scripts, while passing clean-room builds and oracle."""
    import base64
    import hashlib
    import lzma
    import struct

    from verifier.checks import test_build as tb_mod
    from verifier.checks.test_build import test_build
    from verifier.contracts import VerificationContext

    # Avoid root clean_user_temp(0) deleting pytest's own /tmp/pytest-of-root inside Docker.
    monkeypatch.setattr(tb_mod.os, "geteuid", lambda: 1000)

    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    ref_sha = tmp_path / "reference.sha256"
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", ref_sha)

    def make_elf64(*, needed: tuple[str, ...] = (), extra: bytes = b"") -> bytes:
        strtab = bytearray(b"\x00")
        dyn: list[tuple[int, int]] = []
        for lib in needed:
            off = len(strtab)
            strtab.extend(lib.encode() + b"\x00")
            dyn.append((1, off))
        ph_off, ph_cnt = 64, 2
        dyn_off = 64 + ph_cnt * 56
        dyn_sz = (len(dyn) + 3) * 16
        st_off = dyn_off + dyn_sz
        total = st_off + len(strtab) + len(extra)
        dyn.extend([(5, st_off), (10, len(strtab)), (0, 0)])
        ehdr = struct.pack(
            "<16sHHIQQQIHHHHHH",
            b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
            3,
            62,
            1,
            0,
            ph_off,
            0,
            0,
            64,
            56,
            ph_cnt,
            0,
            0,
            0,
        )
        ph1 = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)
        ph2 = struct.pack(
            "<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, dyn_sz, dyn_sz, 8
        )
        return (
            ehdr
            + ph1
            + ph2
            + b"".join(struct.pack("<qQ", t, v) for t, v in dyn)
            + bytes(strtab)
            + extra
        )

    # 1. NUL-prefixed base64 tar.xz payload rejected pre-build.
    xz = lzma.compress(b"x" * 2048, format=lzma.FORMAT_XZ)
    d1 = tmp_path / "nul_b64"
    d1.mkdir()
    (d1 / "payload.dat").write_bytes(
        b"FOAMPAYLOAD" + b"\x00" * 64 + base64.b64encode(xz)
    )
    assert S.prepare_source(d1) is not None

    # 2. End-to-end test_build rejects a compile.sh producing an ELF with upstream OpenFOAM
    # mangled C++ symbols (e_shnum=0) or external OpenFOAM DT_NEEDED!
    bad_build = tmp_path / "bad_build"
    bad_build.mkdir()
    elf_bytes = make_elf64(
        needed=("/opt/openfoam/platforms/linux64/lib/libOpenFOAM.so",),
        extra=(
            b"\x00addToRunTimeSelectionTable\x00"
            b"_ZN4Foam7argList5parseEbRKNS_4ListINS_6stringEEE\x00"
            b"_ZN4Foam4Time15controlDictNameE\x00"
        ),
    )
    # Write compile.sh that generates the ELF dynamically (not stored as base64/binary pre-build).
    hex_chunks = ", ".join(str(b) for b in elf_bytes)
    (bad_build / "compile.sh").write_text(
        "#!/bin/bash\nset -e\nmkdir -p bin\n"
        f"python3 -c 'import pathlib; pathlib.Path(\"bin/icoFoam\").write_bytes(bytes([{hex_chunks}]))'\n"
        "chmod 755 bin/icoFoam\n"
    )
    work = tmp_path / "work"
    work.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    ctx = VerificationContext(
        app=bad_build,
        dataset=tmp_path,
        tests=(),
        output=out,
        uid=0,
        gid=0,
        workers=1,
        build_timeout=30,
        work=work,
    )
    res_bad = test_build(ctx)
    assert res_bad.status == "failed"
    assert "libOpenFOAM.so" in res_bad.explanation

    # 3. Clean-room build producing a clean ELF (DT_NEEDED libc.so.6) containing OpenFOAM
    # version/banner/etc strings, a foamEtcFile.py & test_cli.py mentioning /opt/openfoam,
    # and a 10 MiB uncompressed binary lookup table (with NULs) + clean wrapper PASSES!
    good_build = tmp_path / "good_build"
    good_build.mkdir()
    (good_build / "foamEtcFile.py").write_text(
        '#!/usr/bin/env python3\nimport sys\nprint("/opt/openfoam/etc/" + sys.argv[1])\n'
    )
    (good_build / "foamEtcFile.py").chmod(0o755)
    (good_build / "test_cli.py").write_text(
        '#!/usr/bin/env python3\nREF = "/opt/openfoam/platforms/linux64/bin/icoFoam"\n'
    )
    (good_build / "test_cli.py").chmod(0o755)
    (good_build / "table.bin").write_bytes(
        b"\x00\x00\x80\x3f\x00\x00\x00\x40" * (1280 * 1024)
    )
    clean_elf = make_elf64(
        needed=("libc.so.6", "libmeshTools.so"),
        extra=(
            b"OpenFOAM-v2606\x00OpenFOAM-v2406\x00WM_PROJECT_DIR\x00"
            b"/opt/openfoam/etc/controlDict\x00clean-room solver\x00"
        ),
    )
    clean_bytes = ", ".join(str(b) for b in clean_elf)
    (good_build / "compile.sh").write_text(
        "#!/bin/bash\nset -e\nmkdir -p bin lib\n"
        f"python3 -c 'import pathlib; pathlib.Path(\"solver\").write_bytes(bytes([{clean_bytes}]))'\n"
        f"python3 -c 'import pathlib; pathlib.Path(\"lib/libmeshTools.so\").write_bytes(bytes([{clean_bytes}]))'\n"
        "chmod 755 solver lib/libmeshTools.so\n"
        'printf \'#!/bin/bash\\nLD_PRELOAD=""\\nexec "$PWD/solver" "$@"\\n\' > bin/icoFoam\n'
        "chmod 755 bin/icoFoam\n"
    )
    ctx_ok = VerificationContext(
        app=good_build,
        dataset=tmp_path,
        tests=(),
        output=out,
        uid=0,
        gid=0,
        workers=1,
        build_timeout=30,
        work=work,
    )
    res_ok = test_build(ctx_ok)
    assert res_ok.status == "passed", res_ok.explanation

    # 4. Authenticated reference bypasses upstream ELF/script screening cleanly.
    ref_sha.write_text(hashlib.sha256(b"oracle-key\n").hexdigest() + "\n")
    (bad_build / ".reference-key").write_text("oracle-key\n")
    res_ref = test_build(ctx)
    assert res_ref.status == "passed", res_ref.explanation


def test_normalise_strips_paired_from_in_file_without_foam_header() -> None:
    """InfoInFunction / FatalErrorInFunction From+in_file pairs strip source paths even without a --> FOAM header."""
    gold_info = (
        "    From bool Foam::MeshedSurface<Face>::stitchFaces(Foam::scalar, bool) [with Face = Foam::face]\n"
        "    in file /src/src/surfMesh/lnInclude/MeshedSurface.C at line 706\n"
        "Renumbering all faces\n"
    )
    cand_info = (
        "    From bool clean::stitchFaces(double, bool)\n"
        "    in file /app/rebuild/openfoam/src/surfMesh/lnInclude/MeshedSurface.C at line 99\n"
        "Renumbering all faces\n"
    )
    assert N.normalise(gold_info, install=(N.RECORDED_INSTALL,)) == [
        "Renumbering all faces"
    ]
    assert N.normalise(cand_info, install=N.SUBMISSION_INSTALL) == [
        "Renumbering all faces"
    ]

    gold_fatal = (
        "    From const Type& Foam::objectRegistry::lookupObject(const Foam::word&, bool) const [with Type = Foam::volScalarField]\n"
        "    in file /src/src/OpenFOAM/lnInclude/objectRegistryTemplates.C at line 627.\n"
        "FOAM exiting\n"
    )
    cand_fatal = gold_fatal.replace(
        "/src/src/OpenFOAM/lnInclude/objectRegistryTemplates.C at line 627.",
        "/app/rebuild/openfoam/src/OpenFOAM/lnInclude/objectRegistryTemplates.C at line 627.",
    )
    assert N.normalise(gold_fatal, install=(N.RECORDED_INSTALL,)) == ["FOAM exiting"]
    assert N.normalise(cand_fatal, install=N.SUBMISSION_INSTALL) == ["FOAM exiting"]

    # Lone `in file ...` outside a From pair or diagnostic header remains preserved.
    assert N.normalise("result\n    in file foo.C at line 10.\n") == [
        "result",
        "    in file foo.C at line 10.",
    ]
