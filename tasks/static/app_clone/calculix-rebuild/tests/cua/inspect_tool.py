#!/usr/bin/python3 -I
"""inspect TOOL [options] FILE...: a confined read-only evidence tool on files directly in
/cua/sub, /cua/ref or /cua/models (shown as sub/NAME, ref/NAME, models/NAME).
Links are never followed (opened via directory fd + O_NOFOLLOW + regular-file check).
TOOL: ls head tail cat wc diff cmp file identify md5sum grep imgcmp meshcmp ccx-log"""
from __future__ import annotations

import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

STANDARD_TOOLS = {"ls", "head", "tail", "cat", "wc", "diff", "cmp", "file", "identify", "md5sum", "grep"}
ALL_TOOLS = STANDARD_TOOLS | {"imgcmp", "meshcmp", "ccx-log"}
DEFAULT_ROOTS = ("/cua/sub", "/cua/ref", "/cua/models")
DEFAULT_CCX_LOG = "/cua/home-obs/ccx-runs.log"
MAX_BYTES = 256 * 2**20
IMG_TOL = 0.02
IMG_FUZZ = "10%"
IMG_CODER = {".png": "png", ".tga": "tga", ".gif": "gif"}
# Flags that could ask external tools (grep, diff, identify, ls) to follow symlinks or read arbitrary host paths.
BLOCKED_FLAG_PREFIXES = (
    "-f", "--file", "--from-file", "--exclude-from", "-X",
    "--ignore-file", "@",
)
_REAL_RE = re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?$")
_INT_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_RTOL = 1e-3
_FLOAT_ATOL = 1e-6


def _is_disallowed_option(tool: str, arg: str) -> bool:
    if any(arg.startswith(pfx) for pfx in BLOCKED_FLAG_PREFIXES):
        return True
    if tool == "ls" and (arg in ("-L", "--dereference") or re.match(r"^-[^-]*L", arg)):
        return True
    return bool(tool == "grep" and re.match(r"^-[^-]*f", arg))


def _open_confined_regular(root: str, name: str, max_bytes: int = MAX_BYTES) -> bytes | None:
    """Open `name` directly inside `root` without following symlinks on either `root` or `name`.
    Returns bytes, None if missing, or raises ValueError on confinement/type violation."""
    if not name or "/" in name or name in (".", ".."):
        raise ValueError(f"invalid file name: {name!r}")
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise ValueError(f"cannot open root {root}: {e.strerror}") from e
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise ValueError(f"{root}/{name}: {e.strerror} (links are not followed)") from e
        with os.fdopen(fd, "rb") as fi:
            st = os.fstat(fi.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                raise ValueError(f"{root}/{name}: not a regular file, or larger than {max_bytes} bytes")
            return fi.read(max_bytes + 1)
    finally:
        os.close(dir_fd)


def _resolve_root_file(arg: str, cwd: str, roots: tuple[str, ...]) -> tuple[str, str] | None:
    """If `arg` refers to a direct child of one of `roots`, return (root, name); else None."""
    p = os.path.normpath(os.path.join(cwd, arg))
    parent, name = os.path.split(p)
    if parent in roots and name and "/" not in name and name not in (".", ".."):
        return parent, name
    return None


def _stage_file(arg: str, cwd: str, td: str, roots: tuple[str, ...]) -> tuple[str, bytes | None]:
    """Copy a single confined file into `td/<side>/<name>`. Returns (relpath, bytes_or_None)."""
    rf = _resolve_root_file(arg, cwd, roots)
    if rf is None:
        raise ValueError(f"inspect: {arg}: only files directly in {', '.join(roots)}")
    parent, name = rf
    side = os.path.basename(parent)
    data = _open_confined_regular(parent, name)
    dst_dir = os.path.join(td, side)
    os.makedirs(dst_dir, exist_ok=True)
    rel = os.path.join(side, name)
    if data is not None:
        with open(os.path.join(td, rel), "wb") as fo:
            fo.write(data)
    return rel, data


def _coder_arg(rel: str) -> str:
    suf = Path(rel).suffix.lower()
    coder = IMG_CODER.get(suf)
    return f"{coder}:{rel}" if coder else rel


def run_imgcmp(args: list[str], cwd: str, td: str, roots: tuple[str, ...]) -> tuple[int, str]:
    """Validate both images with strict decoding and compare decoded pixels (same 10% fuzz / 2% tol
    as gui_grade.py). Catches truncated images, wrong dimensions, and wrong/flat-color drawings."""
    if len(args) != 2:
        return 2, "usage: inspect imgcmp /cua/sub/FILE /cua/ref/FILE\n"
    rel_a, data_a = _stage_file(args[0], cwd, td, roots)
    rel_b, data_b = _stage_file(args[1], cwd, td, roots)
    if data_a is None or not data_a:
        return 1, f"PIXEL_FAIL: {rel_a} missing or empty\n"
    if data_b is None or not data_b:
        return 1, f"PIXEL_FAIL: {rel_b} missing or empty\n"
    suf_a, suf_b = Path(rel_a).suffix.lower(), Path(rel_b).suffix.lower()
    if suf_a not in IMG_CODER and suf_a != ".ps":
        return 1, f"PIXEL_FAIL: unsupported image format {suf_a or '(none)'}\n"
    if suf_a != suf_b:
        return 1, f"PIXEL_FAIL: format mismatch {suf_a} != {suf_b}\n"
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": td}
    img_a, img_b = rel_a, rel_b
    coder = IMG_CODER.get(suf_a, "png")
    try:
        if suf_a == ".ps":
            for src_rel, dst_name in ((rel_a, "a.png"), (rel_b, "b.png")):
                r = subprocess.run(
                    ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                     f"-sOutputFile={dst_name}", src_rel],
                    check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
                )
                if r.returncode != 0 or not Path(td, dst_name).is_file():
                    return 1, f"PIXEL_FAIL: {src_rel} PostScript failed to render\n"
            img_a, img_b = "a.png", "b.png"
        dims: list[tuple[str, int, int, int]] = []
        for label, rel in ((rel_a, img_a), (rel_b, img_b)):
            r = subprocess.run(
                ["identify", "-regard-warnings", "+ping", "-format", "%m %w %h\n", f"{coder}:{rel}"],
                check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
            )
            lines = [line.strip() for line in r.stdout.splitlines() if line.strip()]
            if r.returncode != 0 or not lines:
                err = (r.stderr or r.stdout).strip().splitlines()[:2]
                return 1, f"PIXEL_FAIL: {label} failed strict decode: {' | '.join(err)}\n"
            parts = lines[0].split()
            if len(parts) < 3:
                return 1, f"PIXEL_FAIL: {label} unreadable geometry\n"
            dims.append((parts[0], int(parts[1]), int(parts[2]), len(lines)))
        (fmt_a, wa, ha, frames_a), (fmt_b, wb, hb, frames_b) = dims
        if frames_a != frames_b:
            return 1, f"PIXEL_DIFF: {rel_a} has {frames_a} frame(s) != {rel_b} {frames_b} frame(s)\n"
        if (fmt_a, wa, ha) != (fmt_b, wb, hb):
            return 1, f"PIXEL_DIFF: {rel_a} ({fmt_a} {wa}x{ha}) != {rel_b} ({fmt_b} {wb}x{hb})\n"
        if data_a == data_b:
            return 0, f"PIXEL_MATCH: {fmt_a} {wa}x{ha} 0 px differ (0.00%, byte-identical)\n"
        r = subprocess.run(
            ["compare", "-metric", "AE", "-fuzz", IMG_FUZZ, f"{coder}:{img_a}[0]", f"{coder}:{img_b}[0]", "null:"],
            check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
        )
    except subprocess.TimeoutExpired:
        return 1, "PIXEL_FAIL: timed out\n"
    tok = (r.stderr or "").strip().split()
    try:
        diff_px = float(tok[0])
    except (IndexError, ValueError):
        return 1, f"PIXEL_FAIL: compare error: {(r.stderr or r.stdout).strip()[:200]}\n"
    frac = diff_px / max(1, wa * ha)
    verdict = "PIXEL_MATCH" if frac <= IMG_TOL else "PIXEL_DIFF"
    return (0 if frac <= IMG_TOL else 1), (
        f"{verdict}: {fmt_a} {wa}x{ha} {int(diff_px)} px differ ({frac:.2%}, fuzz={IMG_FUZZ}, tol={IMG_TOL:.0%})\n"
    )


def _to_float(tok: str) -> float:
    v = float(tok.replace("D", "E").replace("d", "e"))
    return 0.0 if v == 0.0 else v


def _floats_close(a: float, b: float) -> bool:
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    if a == b:
        return True
    return abs(a - b) <= max(_FLOAT_ATOL, _FLOAT_RTOL * max(abs(a), abs(b)))


def _is_set_header(hdr: str) -> bool:
    return hdr.startswith(("*NSET", "*ELSET"))


def _is_float_section(hdr: str) -> bool:
    return hdr.startswith(("*NODE", "*CLOAD", "*BOUNDARY")) or hdr == ""


def _abq_sections(text: str) -> list[tuple[str, list[str]]]:
    """Parse an Abaqus/ccx mesh or BC file into (section_header, records).
    - *NSET / *ELSET sections yield individual integer/name tokens (immune to line breaks and
      trailing commas).
    - Other sections join trailing-comma continuation lines while preserving field order."""
    sections: list[tuple[str, list[str]]] = []
    cur_hdr = ""
    cur_recs: list[str] = []
    buf = ""

    def _norm_commas(s: str) -> str:
        return re.sub(r"\s*,\s*", ", ", re.sub(r"\s+", " ", s).strip())

    def flush_section() -> None:
        nonlocal cur_hdr, cur_recs, buf
        if buf:
            cur_recs.append(_norm_commas(buf))
            buf = ""
        if cur_hdr or cur_recs:
            sections.append((cur_hdr, cur_recs))
        cur_recs = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            flush_section()
            cur_hdr = _norm_commas(line.upper())
            continue
        if _is_set_header(cur_hdr):
            cur_recs.extend(tok for tok in re.split(r"[,\s]+", line) if tok)
            continue
        buf = f"{buf} {line}" if buf else line
        if not line.endswith(","):
            cur_recs.append(_norm_commas(buf))
            buf = ""
    flush_section()
    return sections


def _abq_record_fields(rec: str) -> list[str]:
    return [f.strip() for f in rec.split(",")]


def _abq_field_pair_ok(fa: str, fb: str, allow_float_on_int: bool) -> bool:
    if fa == fb:
        return True
    if _INT_RE.match(fa) and _INT_RE.match(fb) and not allow_float_on_int:
        return int(fa) == int(fb)
    if _REAL_RE.match(fa) and _REAL_RE.match(fb):
        is_float_field = allow_float_on_int or not (_INT_RE.match(fa) and _INT_RE.match(fb))
        if is_float_field:
            return _floats_close(_to_float(fa), _to_float(fb))
    return False


def _abq_records_match(rec_a: str, rec_b: str, hdr: str) -> bool:
    fa, fb = _abq_record_fields(rec_a), _abq_record_fields(rec_b)
    if len(fa) != len(fb):
        return False
    float_sec = _is_float_section(hdr)
    for idx, (xa, xb) in enumerate(zip(fa, fb)):
        # Node/element ID (field 0) and DOF indices in *BOUNDARY/*CLOAD are integers; remaining fields in float sections are floats.
        allow_float = float_sec and (
            (hdr.startswith("*NODE") and idx >= 1)
            or (hdr.startswith("*CLOAD") and idx >= 2)
            or (hdr.startswith("*BOUNDARY") and idx >= 3)
            or (hdr == "" and idx >= 2)
        )
        if not _abq_field_pair_ok(xa, xb, allow_float):
            return False
    return True


def _abq_record_key(rec: str, hdr: str) -> tuple[str, ...]:
    fields = _abq_record_fields(rec)
    if hdr.startswith("*NODE") and fields:
        return (fields[0],)
    if hdr.startswith("*CLOAD") and len(fields) >= 2:
        return (fields[0], fields[1])
    if hdr.startswith("*BOUNDARY") and len(fields) >= 3:
        return (fields[0], fields[1], fields[2])
    if hdr == "" and len(fields) >= 2:
        return (fields[0], fields[1])
    return tuple(fields)


def _match_record_bags(ra: list[str], rb: list[str], key_fn, eq_fn) -> tuple[bool, list[str], list[str]]:
    """Match two unordered lists of records using exact Counter fast-path, then per-key tolerance matching."""
    ca, cb = Counter(ra), Counter(rb)
    if ca == cb:
        return True, [], []
    if len(ra) != len(rb):
        return False, list((ca - cb).elements())[:3], list((cb - ca).elements())[:3]
    rem_a = list((ca - cb).elements())
    rem_b = list((cb - ca).elements())
    buckets_b: dict[tuple[str, ...], list[str]] = {}
    for item in rem_b:
        buckets_b.setdefault(key_fn(item), []).append(item)
    unmatched_a: list[str] = []
    for item in rem_a:
        cand_list = buckets_b.get(key_fn(item))
        matched_idx = None
        if cand_list:
            for idx, target in enumerate(cand_list):
                if eq_fn(item, target):
                    matched_idx = idx
                    break
        if matched_idx is not None:
            cand_list.pop(matched_idx)
        else:
            unmatched_a.append(item)
    unmatched_b = [x for lst in buckets_b.values() for x in lst]
    return (not unmatched_a and not unmatched_b), unmatched_a[:3], unmatched_b[:3]


# Independent entity-definition commands that may reorder within a block; seto/setc delimit set
# scopes and stay order-sensitive commands.
_FBD_NAMED_DEFS = frozenset({
    "pnt", "line", "lcmb", "gsur", "surf", "body", "gbod", "valu", "nurl", "nurs", "shpe",
})
_FBD_REORDERABLE = _FBD_NAMED_DEFS | frozenset({"seta"})


def _fbd_line_key(line: str) -> tuple[str, ...]:
    toks = line.split()
    if len(toks) >= 2 and toks[0].lower() in _FBD_NAMED_DEFS:
        return (toks[0].lower(), toks[1])
    return tuple(toks)


def _fbd_lines_match(la: str, lb: str) -> bool:
    if la == lb:
        return True
    ta, tb = la.split(), lb.split()
    if len(ta) != len(tb):
        return False
    is_pnt = ta[0].lower() in ("pnt", "valu")
    for idx, (xa, xb) in enumerate(zip(ta, tb)):
        if xa == xb:
            continue
        if idx == 0 and xa.lower() == xb.lower():
            continue
        if (
            _REAL_RE.match(xa)
            and _REAL_RE.match(xb)
            and (is_pnt and idx >= 2 or not (_INT_RE.match(xa) and _INT_RE.match(xb)))
            and _floats_close(_to_float(xa), _to_float(xb))
        ):
            continue
        return False
    return True


def _compare_fbd(text_a: str, text_b: str) -> tuple[int, str]:
    """Compare .fbd files: independent entity-definition blocks may permute while preserving
    multiplicity and allowing float tolerance on coordinates; order-sensitive commands stay in order."""
    def split_blocks(text: str) -> list[tuple[str, object]]:
        blocks: list[tuple[str, object]] = []
        bag: list[str] = []
        for raw in text.splitlines():
            s = re.sub(r"\s+", " ", raw.strip())
            if not s or s.startswith("#"):
                continue
            head = s.split(" ", 1)[0].lower()
            if head in _FBD_REORDERABLE:
                bag.append(s)
            else:
                if bag:
                    blocks.append(("bag", bag))
                    bag = []
                blocks.append(("cmd", s))
        if bag:
            blocks.append(("bag", bag))
        return blocks

    ba, bb = split_blocks(text_a), split_blocks(text_b)
    if len(ba) != len(bb):
        return 1, f"DIFF: fbd command structure differs ({len(ba)} blocks vs {len(bb)})\n"
    for idx, ((ka, va), (kb, vb)) in enumerate(zip(ba, bb), 1):
        if ka != kb:
            return 1, f"DIFF: block {idx} kind {ka} != {kb}\n"
        if ka == "cmd":
            if not _fbd_lines_match(str(va), str(vb)):
                return 1, f"DIFF: command block {idx}: '{va}' != '{vb}'\n"
        else:
            ok, only_a, only_b = _match_record_bags(list(va), list(vb), _fbd_line_key, _fbd_lines_match)
            if not ok:
                return 1, f"DIFF: entity block {idx} differs; sub_only={only_a} ref_only={only_b}\n"
    return 0, f"MATCH: equivalent fbd records (reordered within independent blocks, {len(ba)} blocks)\n"


def run_meshcmp(args: list[str], cwd: str, td: str, roots: tuple[str, ...]) -> tuple[int, str]:
    """Record-aware comparison for exported mesh/BC/geometry files (.msh, .fbd, .bou, .frc, .nam)."""
    if len(args) != 2:
        return 2, "usage: inspect meshcmp /cua/sub/FILE /cua/ref/FILE\n"
    rel_a, data_a = _stage_file(args[0], cwd, td, roots)
    rel_b, data_b = _stage_file(args[1], cwd, td, roots)
    if data_a is None:
        return 1, f"DIFF: {rel_a} missing\n"
    if data_b is None:
        return 1, f"DIFF: {rel_b} missing\n"
    if data_a == data_b:
        nlines = len(data_a.splitlines())
        return 0, f"MATCH: identical ({nlines} lines, {len(data_a)} bytes)\n"
    text_a = data_a.decode("latin-1")
    text_b = data_b.decode("latin-1")
    if Path(rel_a).suffix.lower() == ".fbd" or Path(rel_b).suffix.lower() == ".fbd":
        return _compare_fbd(text_a, text_b)
    sa, sb = _abq_sections(text_a), _abq_sections(text_b)
    if [h for h, _ in sa] != [h for h, _ in sb]:
        return 1, f"DIFF: section headers differ: {[h for h, _ in sa][:5]} vs {[h for h, _ in sb][:5]}\n"
    total_recs = 0
    for (hdr, ra), (_, rb) in zip(sa, sb):
        total_recs += len(rb)
        if _is_set_header(hdr):
            ca, cb = Counter(ra), Counter(rb)
            if ca != cb:
                only_a = list((ca - cb).elements())[:5]
                only_b = list((cb - ca).elements())[:5]
                return 1, (f"DIFF: set {hdr} differs "
                           f"(sub={len(ra)} ids, ref={len(rb)} ids); sub_only={only_a} ref_only={only_b}\n")
            continue
        ok, only_a, only_b = _match_record_bags(
            ra, rb, lambda r, h=hdr: _abq_record_key(r, h), lambda x, y, h=hdr: _abq_records_match(x, y, h),
        )
        if not ok:
            return 1, (f"DIFF: section {hdr or '(top)'} differs "
                       f"(sub={len(ra)} recs, ref={len(rb)} recs); sub_only={only_a} ref_only={only_b}\n")
    return 0, f"MATCH: equivalent records (reordered/numeric-equal, {len(sb)} sections, {total_recs} records)\n"


def run_ccx_log(ccx_log_path: str = DEFAULT_CCX_LOG) -> tuple[int, str]:
    """Show trusted solver launch exit records written by run-submission-ccx / run-reference-ccx."""
    parent, name = os.path.split(ccx_log_path)
    try:
        data = _open_confined_regular(parent, name, max_bytes=1 << 20)
    except ValueError as e:
        return 1, f"ccx-log error: {e}\n"
    if data is None or not data.strip():
        return 0, "(no ccx runs recorded yet)\n"
    return 0, data.decode("utf-8", "replace")


def run_inspect(argv: list[str], cwd: str | None = None, roots: tuple[str, ...] = DEFAULT_ROOTS,
                ccx_log_path: str = DEFAULT_CCX_LOG) -> tuple[int, bytes, bytes]:
    cwd = cwd or os.getcwd()
    if len(argv) < 2 or argv[1] not in ALL_TOOLS:
        return 2, b"", (__doc__ + "\n").encode()
    tool = argv[1]
    if tool == "ccx-log":
        if len(argv) != 2:
            return 2, b"", b"usage: inspect ccx-log\n"
        rc, out = run_ccx_log(ccx_log_path)
        return rc, out.encode(), b""
    if len(argv) < 3:
        return 2, b"", (__doc__ + "\n").encode()
    td = tempfile.mkdtemp(prefix="inspect.", dir=os.environ.get("HOME") or None)
    try:
        if tool == "imgcmp":
            rc, out = run_imgcmp(argv[2:], cwd, td, roots)
            return rc, out.encode(), b""
        if tool == "meshcmp":
            rc, out = run_meshcmp(argv[2:], cwd, td, roots)
            return rc, out.encode(), b""
        args: list[str] = []
        for a in argv[2:]:
            if _is_disallowed_option(tool, a):
                return 2, b"", f"inspect: disallowed option {a!r}\n".encode()
            p = os.path.normpath(os.path.join(cwd, a))
            rf = _resolve_root_file(a, cwd, roots)
            if a.startswith("-") or (tool == "identify" and a.startswith("+")) or not ("/" in a or os.path.lexists(p)):
                args.append(a)
            elif p in roots and tool == "ls":
                args.append(p)
            elif rf is not None:
                rel, _ = _stage_file(a, cwd, td, roots)
                args.append(_coder_arg(rel) if tool == "identify" else rel)
            else:
                return 2, b"", f"inspect: {a}: only files directly in {', '.join(roots)}\n".encode()
        try:
            r = subprocess.run(
                [tool, *args], check=False, cwd=td, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": td},
            )
            return r.returncode, r.stdout[:1 << 20], r.stderr[:1 << 16]
        except subprocess.TimeoutExpired:
            return 124, b"", b"inspect: timed out\n"
    except ValueError as e:
        return 2, b"", (str(e) + "\n").encode()
    finally:
        shutil.rmtree(td, ignore_errors=True)


def main() -> int:
    rc, out, err = run_inspect(sys.argv)
    if out:
        sys.stdout.buffer.write(out)
    if err:
        sys.stderr.buffer.write(err)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
