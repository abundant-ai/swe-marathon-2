#!/usr/bin/python3 -I
"""inspect TOOL [options] FILE...: a confined read-only evidence tool on files directly in
/cua/sub, /cua/ref or /cua/models (shown as sub/NAME, ref/NAME, models/NAME).
Links are never followed (opened via directory fd + O_NOFOLLOW + regular-file check).
TOOL: ls head tail cat wc diff cmp file identify md5sum grep imgcmp meshcmp ccx-log"""
from __future__ import annotations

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
# Flags that could ask external tools (grep, diff, identify) to read arbitrary host paths.
BLOCKED_FLAG_PREFIXES = (
    "-f", "--file", "--from-file", "--exclude-from", "-X",
    "--ignore-file", "@",
)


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
    dims: list[tuple[str, int, int]] = []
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
        dims.append((parts[0], int(parts[1]), int(parts[2])))
    (fmt_a, wa, ha), (fmt_b, wb, hb) = dims
    if (fmt_a, wa, ha) != (fmt_b, wb, hb):
        return 1, f"PIXEL_DIFF: {rel_a} ({fmt_a} {wa}x{ha}) != {rel_b} ({fmt_b} {wb}x{hb})\n"
    if data_a == data_b:
        return 0, f"PIXEL_MATCH: {fmt_a} {wa}x{ha} 0 px differ (0.00%, byte-identical)\n"
    r = subprocess.run(
        ["compare", "-metric", "AE", "-fuzz", IMG_FUZZ, f"{coder}:{img_a}[0]", f"{coder}:{img_b}[0]", "null:"],
        check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
    )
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


def _abq_sections(text: str) -> list[tuple[str, list[str]]]:
    """Parse an Abaqus/ccx mesh or BC file into (section_header, joined_records), joining lines
    continued with a trailing comma while preserving exact field order inside each record."""
    sections: list[tuple[str, list[str]]] = []
    cur_hdr = ""
    cur_recs: list[str] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            if buf:
                cur_recs.append(buf)
                buf = ""
            if cur_hdr or cur_recs:
                sections.append((cur_hdr, cur_recs))
            cur_hdr = re.sub(r"\s+", " ", line.upper())
            cur_recs = []
            continue
        if buf:
            buf = buf + " " + line
        else:
            buf = line
        if not line.endswith(","):
            cur_recs.append(re.sub(r"\s+", " ", buf))
            buf = ""
    if buf:
        cur_recs.append(re.sub(r"\s+", " ", buf))
    if cur_hdr or cur_recs:
        sections.append((cur_hdr, cur_recs))
    return sections


_FBD_REORDERABLE = frozenset({"pnt", "line", "gsur", "surf", "body", "seta", "seto", "valu", "nurl", "nurs", "shpe"})


def _compare_fbd(text_a: str, text_b: str) -> tuple[int, str]:
    """Compare .fbd files: independent entity-definition blocks may permute while preserving
    multiplicity; order-sensitive commands must stay in order."""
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
                    blocks.append(("bag", Counter(bag)))
                    bag = []
                blocks.append(("cmd", s))
        if bag:
            blocks.append(("bag", Counter(bag)))
        return blocks

    ba, bb = split_blocks(text_a), split_blocks(text_b)
    if len(ba) != len(bb):
        return 1, f"DIFF: fbd command structure differs ({len(ba)} blocks vs {len(bb)})\n"
    for idx, ((ka, va), (kb, vb)) in enumerate(zip(ba, bb), 1):
        if ka != kb:
            return 1, f"DIFF: block {idx} kind {ka} != {kb}\n"
        if ka == "cmd":
            if va != vb:
                return 1, f"DIFF: command block {idx}: '{va}' != '{vb}'\n"
        else:
            if va != vb:
                only_a = list((va - vb).elements())[:3]
                only_b = list((vb - va).elements())[:3]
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
        ca, cb = Counter(ra), Counter(rb)
        if ca != cb:
            only_a = list((ca - cb).elements())[:3]
            only_b = list((cb - ca).elements())[:3]
            return 1, (f"DIFF: section {hdr or '(top)'} differs "
                       f"(sub={len(ra)} recs, ref={len(rb)} recs); sub_only={only_a} ref_only={only_b}\n")
    return 0, f"MATCH: equivalent records (reordered, {len(sb)} sections, {total_recs} records)\n"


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
            if any(a.startswith(pfx) for pfx in BLOCKED_FLAG_PREFIXES):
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
