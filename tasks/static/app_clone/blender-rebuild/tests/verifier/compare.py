"""Output comparison rules for blender-rebuild (gold A / gold B vs submission).

Supports:
  - Text & terminal logs: timing/memory/build/path masking + numeric tolerance (1e-5 rel / 1e-6 abs)
  - JSON files: structural comparison with numeric tolerance (tool/parse errors on gold raise GoldComparisonError)
  - 3D mesh files (OBJ/MTL/STL/PLY/GLB): byte-exact or numeric tolerance on coordinates
  - .blend files: on-disk compression magic verification + cross-open structural comparison
    (including packed image pixel digests) via gold Blender running as uid 10002 with -Y
  - OpenEXR / multilayer EXR / Radiance HDR: decoded via OpenImageIO under uid 10002 verifying
    subimages, dimensions, channel inventories, finite masks, and per-channel numerical NRMSE
  - Video outputs (MP4/WEBM/MKV): decoded via ffprobe/ffmpeg under uid 10002 verifying video
    stream dimensions, frame count, and decoded RGB frame RMSE
  - Rendered images (PNG/TGA/BMP/TIFF/JPEG/WEBP/JP2/DPX/CIN):
      * GUI & Workbench/EEVEE/Compositor/VSE: <= 0.5% pixels off by > 2% luminance
      * Cycles CPU path-traced renders: 4x downsampled block-mean RMSE <= 0.06
  - FBX: valid Kaydara FBX Binary header + byte-size agreement within tolerance
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HELPER_UID = 10002  # isolated unprivileged user for image/blend/EXR/video inspection tools
INSPECT_SCRIPT = Path(__file__).with_name("blend_inspect.py")
EXR_SCRIPT = Path(__file__).with_name("exr_compare.py")
VIDEO_SCRIPT = Path(__file__).with_name("video_compare.py")


class GoldComparisonError(Exception):
    """Raised when a gold-vs-gold comparison fails due to IO, parse, or inspection tool error."""


_MASK_PATTERNS = [
    re.compile(r"\bTime:\s*\d+:\d+\.\d+\b"),
    re.compile(r"\bRemaining:\s*\d+:\d+\.\d+\b"),
    re.compile(r"\bSaving:\s*\d+:\d+\.\d+\b"),
    re.compile(r"\bMem:[0-9.]+[KMG]?\b"),
    re.compile(r"\bPeak[ :][0-9.]+[KMG]?\b"),
    re.compile(r"\btook\s+[0-9.]+\s*(?:ms|s|sec)\b", re.IGNORECASE),
    re.compile(r"\bin\s+[0-9.]+\s*(?:ms|s|sec)\b", re.IGNORECASE),
    re.compile(r"\b[0-9.]+\s*(?:ms|sec)\b", re.IGNORECASE),
    re.compile(r"/tmp/[^\s'\"<>]+"),
    re.compile(r"/work/[^\s'\"<>]+"),
    re.compile(r"/data/[^\s'\"<>]+"),
    re.compile(r"/opt/gold[^\s'\"<>]*"),
    re.compile(r"/app/rebuild[^\s'\"<>]*"),
    re.compile(r"0x[0-9a-fA-F]{6,16}"),
]
_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")

_IMG_EXT = {".png", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".jpg", ".jpeg", ".jp2", ".dpx", ".cin"}
_TEXT_EXT = {".txt", ".log", ".obj", ".mtl", ".svg", ".gltf", ".json", ".csv"}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _blend_encoding(p: Path) -> str:
    head = p.read_bytes()[:8]
    if head.startswith(b"BLENDER"):
        return "plain"
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    return "unknown"


def mask_log(text: str) -> str:
    out = re.sub(r"[ \t]*\(hash [^)]*\)", "", text)
    for pat in _MASK_PATTERNS:
        out = pat.sub("<MASK>", out)
    lines = [
        ln.strip()
        for ln in out.splitlines()
        if ln.strip()
        and not ln.strip().startswith(
            ("Fra:", "Saved:", "Read blend:", "Info: Saved", "build ", "Build ", "ALSA lib", "MESA:", "libEGL")
        )
    ]
    return "\n".join(lines)


def numbers_close(a: float, b: float, rel: float = 1e-5, abs_tol: float = 1e-6) -> bool:
    if math.isnan(a) and math.isnan(b):
        return True
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


def _json_close(a, b, rel: float = 1e-4, abs_tol: float = 1e-5) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return numbers_close(float(a), float(b), rel=rel, abs_tol=abs_tol)
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_close(x, y, rel, abs_tol) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_close(a[k], b[k], rel, abs_tol) for k in a)
    return a == b


def _text_numeric_close(ta: str, tb: str, rel: float = 1e-5, abs_tol: float = 1e-6) -> tuple[bool, str]:
    la = ta.splitlines()
    lb = tb.splitlines()
    if len(la) != len(lb):
        first_a = la[0][:80] if la else ""
        first_b = lb[0][:80] if lb else ""
        for idx, (x, y) in enumerate(zip(la, lb)):
            if x != y:
                return False, f"text-diff(lines={len(la)}v{len(lb)} L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
        extra = (la[len(lb)] if len(la) > len(lb) else lb[len(la)])[:80]
        return False, f"text-diff(lines={len(la)}v{len(lb)} extra={extra!r} first={first_a!r}/{first_b!r})"
    for idx, (x, y) in enumerate(zip(la, lb)):
        if x == y:
            continue
        if _NUM_RE.sub("<N>", x) != _NUM_RE.sub("<N>", y):
            return False, f"text-diff(L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
        na = [float(m) for m in _NUM_RE.findall(x)]
        nb = [float(m) for m in _NUM_RE.findall(y)]
        if len(na) != len(nb) or not all(numbers_close(u, v, rel, abs_tol) for u, v in zip(na, nb)):
            return False, f"text-diff(num L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
    return True, "text-close"


def _run_as_helper(cmd: list[str], timeout: int = 90, home: Path | None = None) -> subprocess.CompletedProcess:
    who = {"user": HELPER_UID, "group": HELPER_UID, "extra_groups": []} if os.geteuid() == 0 else {}
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1"}
    if home is not None:
        env["HOME"] = str(home)
        env["TMPDIR"] = str(home)
    return subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        **who,
    )


def _compare_images(pa: Path, pb: Path, is_cycles: bool, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare two images via ImageMagick in a private temp dir under HELPER_UID."""
    with tempfile.TemporaryDirectory(prefix="imgcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        ca, cb = tdir / f"a{pa.suffix}", tdir / f"b{pb.suffix}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            os.chown(ca, HELPER_UID, HELPER_UID)
            os.chown(cb, HELPER_UID, HELPER_UID)

        id_a = _run_as_helper(["identify", "-format", "%w %h", str(ca)])
        id_b = _run_as_helper(["identify", "-format", "%w %h", str(cb)])
        if id_a.returncode != 0 or id_b.returncode != 0:
            if strict_gold:
                raise GoldComparisonError(f"identify failed on gold image {pa.name}")
            return False, "unreadable image"
        if id_a.stdout.strip() != id_b.stdout.strip():
            return False, f"size {id_a.stdout.strip()} vs {id_b.stdout.strip()}"
        w, h = map(int, id_a.stdout.strip().split())
        total_px = max(1, w * h)

        if is_cycles:
            sa, sb = tdir / "sa.png", tdir / "sb.png"
            _run_as_helper(["convert", str(ca), "-filter", "Box", "-resize", "25%", str(sa)])
            _run_as_helper(["convert", str(cb), "-filter", "Box", "-resize", "25%", str(sb)])
            r = _run_as_helper(["compare", "-metric", "RMSE", str(sa), str(sb), "null:"])
            txt = (r.stderr or r.stdout).strip()
            m = re.search(r"\(([0-9.]+)\)", txt)
            if not m:
                if strict_gold:
                    raise GoldComparisonError(f"compare RMSE failed on gold image {pa.name}: {txt[:80]}")
                return False, f"cycles_rmse_error:{txt[:80]}"
            rmse = float(m.group(1))
            return (rmse <= 0.06, f"cycles_block_rmse={rmse:.4f}")

        r = _run_as_helper(["compare", "-fuzz", "2%", "-metric", "AE", str(ca), str(cb), "null:"])
        txt = (r.stderr or r.stdout).strip().splitlines()[0] if (r.stderr or r.stdout) else ""
        try:
            diff_px = int(float(txt))
        except ValueError:
            if strict_gold:
                raise GoldComparisonError(f"compare AE error on gold image {pa.name}: {txt[:80]}")
            return False, f"compare error: {txt[:80]}"
        frac = diff_px / total_px
        return (frac <= 0.005, f"px_diff={diff_px}/{total_px} ({frac:.4%})")


def _compare_exr(pa: Path, pb: Path, is_cycles: bool, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Decode and numerically compare EXR/multilayer EXR/HDR via OpenImageIO under HELPER_UID."""
    with tempfile.TemporaryDirectory(prefix="exrcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        script_copy = tdir / "exr_compare.py"
        shutil.copyfile(EXR_SCRIPT, script_copy)
        ext = pa.suffix.lower() or ".exr"
        ca, cb = tdir / f"a{ext}", tdir / f"b{ext}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            for p in (script_copy, ca, cb):
                os.chown(p, HELPER_UID, HELPER_UID)
        cmd = ["python3", "-I", str(script_copy), str(ca), str(cb)]
        if is_cycles:
            cmd.append("cycles")
        r = _run_as_helper(cmd, timeout=90, home=tdir)
        if r.returncode != 0 or not r.stdout.strip():
            msg = f"exr_compare failed (rc={r.returncode}): {r.stderr.strip()[:120]}"
            if strict_gold:
                raise GoldComparisonError(msg)
            return False, msg
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
        except ValueError as exc:
            if strict_gold:
                raise GoldComparisonError(f"exr_compare invalid json: {exc}") from exc
            return False, f"exr_compare invalid json: {exc}"
        if res.get("tool_error") or (strict_gold and res.get("decode_error_b")):
            if strict_gold:
                raise GoldComparisonError(str(res.get("detail", "exr tool error")))
            return False, str(res.get("detail", "exr tool error"))
        return bool(res.get("ok")), str(res.get("detail", "exr"))


def _compare_video(pa: Path, pb: Path, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Decode and numerically compare video frames (.mp4/.webm/.mkv) via ffprobe/ffmpeg under HELPER_UID."""
    with tempfile.TemporaryDirectory(prefix="vidcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        script_copy = tdir / "video_compare.py"
        shutil.copyfile(VIDEO_SCRIPT, script_copy)
        ext = pa.suffix.lower() or ".mp4"
        ca, cb = tdir / f"a{ext}", tdir / f"b{ext}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            for p in (script_copy, ca, cb):
                os.chown(p, HELPER_UID, HELPER_UID)
        r = _run_as_helper(["python3", "-I", str(script_copy), str(ca), str(cb)], timeout=90, home=tdir)
        if r.returncode != 0 or not r.stdout.strip():
            msg = f"video_compare failed (rc={r.returncode}): {r.stderr.strip()[:120]}"
            if strict_gold:
                raise GoldComparisonError(msg)
            return False, msg
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
        except ValueError as exc:
            if strict_gold:
                raise GoldComparisonError(f"video_compare invalid json: {exc}") from exc
            return False, f"video_compare invalid json: {exc}"
        if res.get("tool_error") or (strict_gold and res.get("decode_error_b")):
            if strict_gold:
                raise GoldComparisonError(str(res.get("detail", "video tool error")))
            return False, str(res.get("detail", "video tool error"))
        return bool(res.get("ok")), str(res.get("detail", "video"))


def _compare_blend(pa: Path, pb: Path, gold_blender: Path | None, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare two .blend files: on-disk compression encoding + cross-open in gold Blender with -Y."""
    enc_a, enc_b = _blend_encoding(pa), _blend_encoding(pb)
    if enc_a != enc_b:
        return False, f"blend_encoding_mismatch({enc_a} vs {enc_b})"
    if enc_a == "unknown":
        if strict_gold:
            raise GoldComparisonError(f"unknown gold .blend magic header in {pa.name}")
        return False, "blend_encoding_unknown"

    if gold_blender is None or not gold_blender.is_file():
        if strict_gold:
            raise GoldComparisonError("gold blender unavailable for .blend inspection")
        return False, "gold blender unavailable for .blend inspection"
    with tempfile.TemporaryDirectory(prefix="blendcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        inspect_copy = tdir / "blend_inspect.py"
        shutil.copyfile(INSPECT_SCRIPT, inspect_copy)
        if os.geteuid() == 0:
            os.chown(inspect_copy, HELPER_UID, HELPER_UID)
        digests = []
        for tag, src in (("a", pa), ("b", pb)):
            copy_b = tdir / f"{tag}.blend"
            out_j = tdir / f"{tag}.json"
            shutil.copyfile(src, copy_b)
            if os.geteuid() == 0:
                os.chown(copy_b, HELPER_UID, HELPER_UID)
            cmd = [
                str(gold_blender),
                "-b",
                "--factory-startup",
                "-noaudio",
                "-Y",
                "--threads",
                "1",
                "--python-exit-code",
                "1",
                "--python",
                str(inspect_copy),
                "--",
                str(copy_b),
                str(out_j),
            ]
            r = _run_as_helper(cmd, timeout=90, home=tdir)
            if r.returncode != 0 or not out_j.is_file():
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"blend_open_{tag} failed on gold (rc={r.returncode})")
                return False, f"blend_open_{tag} failed (rc={r.returncode})"
            try:
                digests.append(json.loads(out_j.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"blend_digest_{tag} parse error: {exc}") from exc
                return False, f"blend_digest_{tag} parse error: {exc}"
        ok = _json_close(digests[0], digests[1], rel=1e-4, abs_tol=1e-4)
        return ok, f"blend_digest_match({enc_a})" if ok else f"blend_digest_mismatch({enc_a})"


def same_file(
    pa: Path,
    pb: Path,
    *,
    rel_name: str = "",
    family: str = "",
    gold_blender: Path | None = None,
    strict_gold: bool = False,
) -> tuple[bool, str]:
    """Return (matched, detail) comparing gold output `pa` against candidate/gold-B output `pb`.

    When `strict_gold=True` (Gold-A vs Gold-B stability check), IO/parse/tool errors raise
    GoldComparisonError instead of being silently treated as nondeterminism.
    """
    if not pa.is_file() or not pb.is_file():
        return False, "missing"
    if _sha256(pa) == _sha256(pb):
        return True, "byte-identical"

    ext = pa.suffix.lower()
    if ext == ".json":
        try:
            ja = json.loads(pa.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            if strict_gold:
                raise GoldComparisonError(f"gold_A json parse error ({rel_name or pa.name}): {e}") from e
            return False, f"json-error-a:{e}"
        try:
            jb = json.loads(pb.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            if strict_gold:
                raise GoldComparisonError(f"gold_B json parse error ({rel_name or pb.name}): {e}") from e
            return False, f"json-error:{e}"
        ok = _json_close(ja, jb)
        return ok, "json-close" if ok else "json-diff"

    if ext == ".blend":
        return _compare_blend(pa, pb, gold_blender, strict_gold=strict_gold)

    is_cycles = family in {"render_cycles", "shader_nodes", "upstream_render"} or "cycles" in rel_name.lower()
    if ext in {".exr", ".hdr"}:
        return _compare_exr(pa, pb, is_cycles=is_cycles, strict_gold=strict_gold)

    if ext in {".mp4", ".webm", ".mkv"}:
        return _compare_video(pa, pb, strict_gold=strict_gold)

    if ext in _IMG_EXT:
        return _compare_images(pa, pb, is_cycles=is_cycles, strict_gold=strict_gold)

    if ext == ".fbx":
        ma = pa.read_bytes()[:18]
        mb = pb.read_bytes()[:18]
        ok = ma == b"Kaydara FBX Binary" and mb == ma and abs(pa.stat().st_size - pb.stat().st_size) <= max(256, int(0.05 * pa.stat().st_size))
        return ok, f"fbx_size={pa.stat().st_size}/{pb.stat().st_size}"

    if ext in _TEXT_EXT or rel_name == "log":
        ta = pa.read_text(encoding="utf-8", errors="replace")
        tb = pb.read_text(encoding="utf-8", errors="replace")
        if rel_name == "log" or family == "cli":
            ta, tb = mask_log(ta), mask_log(tb)
        return _text_numeric_close(ta, tb)

    return False, f"binary-diff({pa.stat().st_size}/{pb.stat().st_size})"
