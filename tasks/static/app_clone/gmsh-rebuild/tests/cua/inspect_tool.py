#!/usr/bin/python3 -I
"""Confined file-inspection tool for the CUA stage (/cua/bin/inspect).

- Confines all path arguments strictly to /cua/{sub,ref,models}.
- Opens every path component via dir_fd + O_NOFOLLOW + O_NONBLOCK so root never follows a
  symlink or opens a FIFO/device planted by the submission.
- Runs external tools (diff, cmp, head, tail, cat, wc, file, identify, compare, md5sum,
  sha256sum, grep, ls) and the built-in full-file numeric comparator (numdiff) on private copies
  inside a non-listable temp directory as INSPECT_UID (10002).
- Supports `inspect ls /cua/ref` and `inspect ls /cua/sub` safely without exposing /cua/ref to
  the submission or failing with Permission denied.
- Marks truncated stdout explicitly when output exceeds 1 MiB.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = {
    "diff", "cmp", "head", "tail", "cat", "wc", "file", "identify",
    "compare", "md5sum", "sha256sum", "grep", "ls", "numdiff",
}
ALLOWED_ROOTS = {
    "sub": "/cua/sub",
    "ref": "/cua/ref",
    "models": "/cua/models",
}
INSPECT_DIR = "/cua/inspect"
INSPECT_UID = 10002
MAX_FILE_BYTES = 1 << 30
MAX_STDOUT = 1 << 20
MAX_STDERR = 1 << 16
MAX_NUMDIFF_BYTES = 64 * (1 << 20)

NUM_RX_STD = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
NUM_RX_UNV = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+|[dD][+-]\d+)?")
QUOTE_RX = re.compile(rb'"(?:\\.|[^"\\])*"')
WHOLE_RX = re.compile(rb"[-+]?\d+")
REL_TOL = 1e-6
ABS_TOL = 1e-12

_STEP_STR = rb"(?:'(?:''|[^'])*'|\$)"
_MASK_RULES = [
    (re.compile(rb"/cua/(?:sub|ref|models)/"), b"/cua/SIDE/"),
    (re.compile(rb"/cua/home-(?:sub|ref)/"), b"/cua/home-SIDE/"),
    (re.compile(rb"/(?:opt/gold|app/rebuild)/(?:bin|lib)\b"), b"GMSH_PREFIX"),
    (re.compile(rb"\((Wall|CPU)[^)]*\)"), b"(TIME)"),
    (re.compile(rb"(Started|Stopped) on .*"), rb"\1 on DATE"),
    (re.compile(rb"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}\b"), b"DATE"),
    (re.compile(rb"(FILE_NAME\s*\(\s*)" + _STEP_STR + rb"(\s*,\s*)" + _STEP_STR + rb"(\s*,.*?\)\s*;)", re.DOTALL), rb"\1'PATH'\2'DATE'\3"),
    (re.compile(rb"(General\.Build(?:Options|Info)\s*=\s*)(['\"])[^'\"\n]*\2"), rb"\1\2MASKED\2"),
    (re.compile(rb"(ExecutableFileName\s*=\s*)(['\"])[^'\"\n]*\2"), rb"\1\2GMSH_EXE\2"),
    (re.compile(rb"(Mesh\.CpuTime\s*=\s*)[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"), rb"\1TIME"),
    (re.compile(rb"CreationDate[^\n]*"), b"CreationDate MASKED"),
]

_OPT_VOLATILE_LINE = re.compile(
    rb"^\s*(?:"
    rb"General\.Graphics\w*|"
    rb"General\.\w*(?:Position|Width|Height)\w*|"
    rb"General\.ExecutableFileName|"
    rb"General\.Build(?:Options|Info)|"
    rb"General\.OptionsFileName|"
    rb"General\.SessionFileName|"
    rb"Mesh\.CpuTime|"
    rb"Mesh\.Nb\w+|"
    rb"Mesh\.(?:Min|Avg)Quality|"
    rb"[\w.]*(?:Position|Width|Height)\b"
    rb")\s*="
)


def _resolve_confined(arg: str, cwd: str) -> tuple[str, list[str]] | None:
    """If `arg` targets a path under ALLOWED_ROOTS, return (side, relative_parts).
    Non-path arguments (grep patterns, compare metric/fuzz values) without `/` and not
    `.`/`..` return None without consulting cwd. Raises ValueError if a path argument
    escapes ALLOWED_ROOTS."""
    if arg == "null:":
        return None
    looks_like_path = arg.startswith("/") or "/" in arg or arg in (".", "..")
    if not looks_like_path:
        return None
    norm = os.path.normpath(os.path.join(cwd, arg))
    for side, root in ALLOWED_ROOTS.items():
        root_norm = os.path.normpath(root)
        if norm == root_norm:
            return side, []
        if norm.startswith(root_norm + "/"):
            rel = norm[len(root_norm) + 1:]
            parts = [p for p in rel.split("/") if p and p != "."]
            if any(p == ".." for p in parts):
                raise ValueError(f"inspect: invalid path: {arg}")
            return side, parts
    raise ValueError(f"inspect: path outside /cua/{{sub,ref,models}} is not allowed: {arg}")


def _open_dir_confined(side: str, parts: list[str]) -> int:
    """Open a directory under ALLOWED_ROOTS[side] step-by-step with O_NOFOLLOW."""
    dfd = os.open(ALLOWED_ROOTS[side], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
            os.close(dfd)
            dfd = nxt
        return dfd
    except Exception:
        os.close(dfd)
        raise


def _copy_file_confined(side: str, parts: list[str], td: str) -> str:
    """Safely copy one regular file under ALLOWED_ROOTS[side] into td without following symlinks."""
    if not parts:
        raise ValueError(f"inspect: {ALLOWED_ROOTS[side]} is a directory")
    dfd = _open_dir_confined(side, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    finally:
        os.close(dfd)
    with os.fdopen(fd, "rb") as fi:
        st = os.fstat(fi.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            raise ValueError(f"inspect: not a regular file (or over 1 GiB): {side}/{'/'.join(parts)}")
        rel_dst = os.path.join(side, *parts)
        dst = os.path.join(td, rel_dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    return rel_dst


def _format_ls_dir(side: str, parts: list[str], long_fmt: bool, show_all: bool) -> list[str]:
    """Safely list a directory under ALLOWED_ROOTS without following symlinks."""
    dfd = _open_dir_confined(side, parts)
    try:
        names = sorted(n for n in os.listdir(dfd) if show_all or not n.startswith("."))
        lines = []
        for n in names:
            st = os.stat(n, dir_fd=dfd, follow_symlinks=False)
            if long_fmt:
                mode_s = stat.filemode(st.st_mode)
                suffix = " -> [symlink]" if stat.S_ISLNK(st.st_mode) else ""
                lines.append(f"{mode_s} {st.st_nlink:2d} {st.st_size:10d} {n}{suffix}")
            else:
                lines.append(n)
        return lines
    finally:
        os.close(dfd)


def _mask_bytes(data: bytes) -> bytes:
    for rx, rep in _MASK_RULES:
        data = rx.sub(rep, data)
    return data


_MSH_ARITY = {
    1: 2, 2: 3, 3: 4, 4: 4, 5: 8, 6: 6, 7: 5, 8: 3, 9: 6, 10: 9,
    11: 10, 12: 27, 13: 18, 14: 14, 15: 1, 16: 8, 17: 20, 18: 15,
    19: 13, 20: 9, 21: 10, 22: 12, 23: 15, 24: 15, 25: 21, 26: 4,
    27: 5, 28: 6, 29: 20, 30: 35, 31: 56,
}


def _msh41_summary(data: bytes) -> dict | None:
    """Extract and validate a compact structural/geometric summary from an ASCII MSH 4.1 file."""
    if not data.startswith(b"$MeshFormat\n4.1 0 "):
        return None
    lines = data.decode("utf-8", "replace").splitlines()
    phys: list[tuple[int, int, str]] = []
    nodes: dict[int, tuple[float, float, float]] = {}
    elem_counts: dict[int, int] = {}
    curved_edges = 0
    checked_edges = 0
    n_partitions = 0
    errors: list[str] = []
    i = 0
    try:
        while i < len(lines):
            ln = lines[i].strip()
            if ln == "$PhysicalNames":
                i += 1
                cnt = int(lines[i].strip())
                i += 1
                for _ in range(cnt):
                    parts = lines[i].strip().split(None, 2)
                    phys.append((int(parts[0]), int(parts[1]), parts[2].strip('"')))
                    i += 1
                if lines[i].strip() != "$EndPhysicalNames":
                    errors.append("missing $EndPhysicalNames")
            elif ln == "$Entities":
                i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4 or any(c < 0 for c in counts):
                    errors.append("invalid $Entities counts header")
                else:
                    i += 1
                    for dim, cnt in enumerate(counts):
                        for _ in range(cnt):
                            vals = lines[i].split()
                            int(vals[0])
                            n_coords = 3 if dim == 0 else 6
                            coords = [float(v) for v in vals[1:1 + n_coords]]
                            if len(coords) != n_coords or not all(math.isfinite(c) for c in coords):
                                errors.append(f"invalid coordinates in $Entities dim {dim}")
                            pos = 1 + n_coords
                            n_phys = int(vals[pos])
                            if n_phys < 0:
                                errors.append(f"invalid physical tag count in $Entities dim {dim}")
                            pos += 1
                            for _ in range(n_phys):
                                int(vals[pos])
                                pos += 1
                            if dim > 0:
                                n_bnd = int(vals[pos])
                                if n_bnd < 0:
                                    errors.append(f"invalid bounding tag count in $Entities dim {dim}")
                                pos += 1
                                for _ in range(n_bnd):
                                    int(vals[pos])
                                    pos += 1
                            if pos != len(vals):
                                errors.append(f"unexpected trailing tokens in $Entities dim {dim}")
                            i += 1
                    if lines[i].strip() != "$EndEntities":
                        errors.append("missing $EndEntities")
            elif ln == "$PartitionedEntities":
                i += 1
                n_partitions = int(lines[i].strip())
                if n_partitions < 1:
                    errors.append(f"invalid partition count {n_partitions}")
                i += 1
                n_ghost = int(lines[i].strip())
                if n_ghost < 0:
                    errors.append(f"invalid ghost count {n_ghost}")
                i += 1
                for _ in range(max(0, n_ghost)):
                    gvals = [int(v) for v in lines[i].split()]
                    if len(gvals) != 2:
                        errors.append("invalid ghost entity row in $PartitionedEntities")
                    i += 1
                counts = [int(v) for v in lines[i].split()]
                if len(counts) != 4 or any(c < 0 for c in counts):
                    errors.append("invalid $PartitionedEntities counts header")
                else:
                    i += 1
                    total_pent = sum(counts)
                    if total_pent == 0:
                        errors.append("empty $PartitionedEntities table")
                    for dim, cnt in enumerate(counts):
                        for _ in range(cnt):
                            vals = lines[i].split()
                            # tag, parentDim, parentTag, numPartitions, part[0..numPartitions-1], ...
                            int(vals[0])
                            int(vals[1])
                            int(vals[2])
                            npart = int(vals[3])
                            if npart < 1:
                                errors.append("partitioned entity has zero partitions")
                            for p_idx in range(npart):
                                pid = int(vals[4 + p_idx])
                                if not 1 <= pid <= n_partitions:
                                    errors.append(f"partition id {pid} outside 1..{n_partitions}")
                            i += 1
                    if lines[i].strip() != "$EndPartitionedEntities":
                        errors.append("missing $EndPartitionedEntities")
            elif ln == "$Nodes":
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                nb_blocks, total_nodes, min_tag, max_tag = hdr[0], hdr[1], hdr[2], hdr[3]
                i += 1
                parsed_nodes = 0
                for _ in range(nb_blocks):
                    bparts = [int(v) for v in lines[i].split()]
                    n = bparts[3]
                    i += 1
                    tags = [int(lines[i + k]) for k in range(n)]
                    i += n
                    for k, tag in enumerate(tags):
                        coords = [float(v) for v in lines[i + k].split()[:3]]
                        if len(coords) != 3 or not all(math.isfinite(c) for c in coords):
                            errors.append(f"invalid coordinates for node {tag}")
                            continue
                        if not (min_tag <= tag <= max_tag):
                            errors.append(f"node tag {tag} outside [{min_tag}, {max_tag}]")
                        nodes[tag] = (coords[0], coords[1], coords[2])
                        parsed_nodes += 1
                    i += n
                if parsed_nodes != total_nodes or len(nodes) != total_nodes:
                    errors.append(f"$Nodes count mismatch: parsed {parsed_nodes}/{len(nodes)} vs header {total_nodes}")
                if lines[i].strip() != "$EndNodes":
                    errors.append("missing $EndNodes")
            elif ln == "$Elements":
                i += 1
                hdr = [int(v) for v in lines[i].split()]
                nb_blocks, total_elems, min_tag, max_tag = hdr[0], hdr[1], hdr[2], hdr[3]
                i += 1
                parsed_elems = 0
                seen_etags: set[int] = set()
                for _ in range(nb_blocks):
                    parts = [int(v) for v in lines[i].split()]
                    etype, n = parts[2], parts[3]
                    elem_counts[etype] = elem_counts.get(etype, 0) + n
                    expected_arity = _MSH_ARITY.get(etype)
                    i += 1
                    for k in range(n):
                        vals = [int(v) for v in lines[i + k].split()]
                        if len(vals) < 2:
                            errors.append(f"truncated element row in type {etype}")
                            continue
                        etag, ns = vals[0], vals[1:]
                        if etag in seen_etags:
                            errors.append(f"duplicate element tag {etag}")
                        else:
                            seen_etags.add(etag)
                        if not (min_tag <= etag <= max_tag):
                            errors.append(f"element tag {etag} outside [{min_tag}, {max_tag}]")
                        if expected_arity is not None and len(ns) != expected_arity:
                            errors.append(f"element {etag} type {etype} arity {len(ns)} != {expected_arity}")
                        if len(set(ns)) != len(ns):
                            errors.append(f"element {etag} type {etype} has repeated node tags")
                        bad_ref = next((nid for nid in ns if nid not in nodes), None)
                        if bad_ref is not None:
                            errors.append(f"element {etag} references missing node {bad_ref}")
                        elif etype in (9, 11):
                            pairs = ((0, 1, 3), (1, 2, 4), (2, 0, 5)) if etype == 9 else ((0, 1, 4), (1, 2, 5), (2, 0, 6))
                            for a, b, m in pairs:
                                pa, pb, pm = nodes[ns[a]], nodes[ns[b]], nodes[ns[m]]
                                mid = tuple((pa[d] + pb[d]) * 0.5 for d in range(3))
                                elen = math.dist(pa, pb)
                                if elen > 1e-12:
                                    checked_edges += 1
                                    if math.dist(pm, mid) > 1e-4 * elen:
                                        curved_edges += 1
                        parsed_elems += 1
                    i += n
                if parsed_elems != total_elems:
                    errors.append(f"$Elements count mismatch: parsed {parsed_elems} vs header {total_elems}")
                if lines[i].strip() != "$EndElements":
                    errors.append("missing $EndElements")
            i += 1
    except (ValueError, IndexError) as e:
        return {"valid": False, "status": "INVALID", "errors": [f"parse error: {e}"]}
    if not nodes or not elem_counts:
        errors.append("missing nodes or elements")
    xs = [p[0] for p in nodes.values()] if nodes else [0.0]
    ys = [p[1] for p in nodes.values()] if nodes else [0.0]
    zs = [p[2] for p in nodes.values()] if nodes else [0.0]
    return {
        "valid": not errors,
        "status": "VALID" if not errors else "INVALID",
        "errors": errors[:5],
        "nodes": len(nodes),
        "elements_by_type": dict(sorted(elem_counts.items())),
        "physical_names": phys,
        "partitions": n_partitions,
        "bbox": [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6),
                 round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)],
        "curved_mid_edges": curved_edges,
        "checked_mid_edges": checked_edges,
    }


def _inp_summary(path: Path) -> dict[str, object]:
    """Validate Abaqus .inp node definitions and element node references."""
    nodes: set[int] = set()
    elems = 0
    errors: list[str] = []
    section = ""
    try:
        for raw in path.read_text("utf-8", "replace").splitlines():
            ln = raw.strip()
            if not ln or ln.startswith("**"):
                continue
            if ln.startswith("*"):
                section = ln.upper()
                continue
            parts = [p.strip() for p in ln.split(",") if p.strip()]
            if section.startswith("*NODE") and len(parts) >= 4:
                nodes.add(int(parts[0]))
            elif section.startswith("*ELEMENT") and len(parts) >= 2:
                elems += 1
                int(parts[0])
                ns = [int(p) for p in parts[1:]]
                if len(set(ns)) != len(ns):
                    errors.append(f"element {parts[0]} repeated nodes")
                bad = next((nid for nid in ns if nid not in nodes), None)
                if bad is not None:
                    errors.append(f"element {parts[0]} missing node {bad}")
    except ValueError as e:
        errors.append(f"parse error: {e}")
    if not nodes or not elems:
        errors.append("missing nodes or elements")
    return {"valid": not errors, "status": "VALID" if not errors else "INVALID", "nodes": len(nodes), "elements": elems, "errors": errors[:5]}


def _unv_summary(path: Path) -> dict[str, object]:
    """Validate I-DEAS .unv dataset 2411 nodes and 2412 element node references."""
    nodes: set[int] = set()
    elems = 0
    errors: list[str] = []
    lines = path.read_text("utf-8", "replace").splitlines()
    i, n = 0, len(lines)
    try:
        while i < n:
            if lines[i].strip() == "-1" and i + 1 < n:
                ds = lines[i + 1].strip()
                i += 2
                if ds == "2411":
                    while i < n and lines[i].strip() != "-1":
                        hdr = lines[i].split()
                        if hdr:
                            nodes.add(int(hdr[0]))
                        i += 2
                elif ds == "2412":
                    while i < n and lines[i].strip() != "-1":
                        hdr = lines[i].split()
                        if len(hdr) >= 6:
                            el_id, etype, nn = int(hdr[0]), int(hdr[1]), int(hdr[5])
                            elems += 1
                            i += 1
                            if etype in (11, 21, 22, 23, 24):  # beam elements have 1 extra property line
                                i += 1
                            ns: list[int] = []
                            while len(ns) < nn and i < n and lines[i].strip() != "-1":
                                ns.extend(int(v) for v in lines[i].split())
                                i += 1
                            if len(ns) != nn:
                                errors.append(f"element {el_id} arity {len(ns)} != {nn}")
                            if len(set(ns)) != len(ns):
                                errors.append(f"element {el_id} repeated nodes")
                            bad = next((nid for nid in ns if nid not in nodes), None)
                            if bad is not None:
                                errors.append(f"element {el_id} missing node {bad}")
                        else:
                            i += 1
                else:
                    while i < n and lines[i].strip() != "-1":
                        i += 1
            i += 1
    except ValueError as e:
        errors.append(f"parse error: {e}")
    if not nodes or not elems:
        errors.append("missing nodes or elements")
    return {"valid": not errors, "status": "VALID" if not errors else "INVALID", "nodes": len(nodes), "elements": elems, "errors": errors[:5]}


def _line_template_and_nums(line: bytes, num_rx: re.Pattern[bytes]) -> tuple[list[bytes], list[bytes]]:
    """Split a line into literal chunks (keeping double-quoted strings intact) and unquoted numeric tokens."""
    chunks: list[bytes] = []
    nums: list[bytes] = []
    pos = 0
    for qm in QUOTE_RX.finditer(line):
        seg = line[pos:qm.start()]
        chunks.extend(num_rx.split(seg))
        nums.extend(num_rx.findall(seg))
        chunks.append(qm.group(0))
        pos = qm.end()
    tail = line[pos:]
    chunks.extend(num_rx.split(tail))
    nums.extend(num_rx.findall(tail))
    return chunks, nums


def numdiff_files(path_sub: Path, path_ref: Path, opt_mode: bool = False) -> tuple[int, str]:
    """Full-file structural + exact-integer + tolerant-float comparator.
    Returns (exit_code, report_text)."""
    a = path_sub.read_bytes()
    b = path_ref.read_bytes()
    if len(a) > MAX_NUMDIFF_BYTES or len(b) > MAX_NUMDIFF_BYTES:
        return 2, f"ERROR: file exceeds {MAX_NUMDIFF_BYTES} bytes limit for numdiff"
    if a == b:
        nlines = a.count(b"\n")
        return 0, f"OK: exact match ({nlines} lines, {len(a)} bytes)\n"

    is_opt = opt_mode or path_sub.suffix.lower() == ".opt" or path_ref.suffix.lower() == ".opt"
    is_unv = path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv"
    num_rx = NUM_RX_UNV if is_unv else NUM_RX_STD
    ma, mb = _mask_bytes(a), _mask_bytes(b)
    lines_a = ma.splitlines()
    lines_b = mb.splitlines()
    if is_opt:
        lines_a = [ln for ln in lines_a if not _OPT_VOLATILE_LINE.match(ln)]
        lines_b = [ln for ln in lines_b if not _OPT_VOLATILE_LINE.match(ln)]
        if lines_a == lines_b:
            return 0, f"OK: exact match after ignoring volatile .opt window/runtime keys ({len(lines_a)} lines compared)\n"

    n_a, n_b = len(lines_a), len(lines_b)
    tol_lines = 0
    tol_tokens = 0
    max_rel = 0.0
    max_abs = 0.0
    bad_lines = 0
    samples: list[str] = []

    for idx in range(min(n_a, n_b)):
        la, lb = lines_a[idx], lines_b[idx]
        if la == lb:
            continue
        tpl_a, nums_a = _line_template_and_nums(la, num_rx)
        tpl_b, nums_b = _line_template_and_nums(lb, num_rx)
        if tpl_a != tpl_b or len(nums_a) != len(nums_b):
            bad_lines += 1
            if len(samples) < 3:
                samples.append(
                    f"  line {idx + 1}: structure/text mismatch\n"
                    f"    sub: {la.decode('utf-8', 'replace')[:160]}\n"
                    f"    ref: {lb.decode('utf-8', 'replace')[:160]}"
                )
            continue
        line_ok = True
        line_tok_diffs = 0
        line_reason = ""
        for x, y in zip(nums_a, nums_b):
            if x == y:
                continue
            wx, wy = WHOLE_RX.fullmatch(x), WHOLE_RX.fullmatch(y)
            if wx and wy:
                if int(x) != int(y):
                    line_ok = False
                    line_reason = f"integer mismatch ({x.decode()} vs {y.decode()})"
                    break
                continue
            try:
                if is_unv:
                    fx = float(x.replace(b"D", b"e").replace(b"d", b"e"))
                    fy = float(y.replace(b"D", b"e").replace(b"d", b"e"))
                else:
                    fx = float(x)
                    fy = float(y)
            except ValueError:
                line_ok = False
                line_reason = f"unparseable float ({x.decode()} vs {y.decode()})"
                break
            if (wx or wy) and fx == fy and fx != 0.0:
                line_ok = False
                line_reason = f"integer/float format mismatch ({x.decode()} vs {y.decode()})"
                break
            abs_err = abs(fx - fy)
            scale = max(abs(fx), abs(fy))
            rel_err = abs_err / scale if scale > 0 else abs_err
            if not (math.isfinite(fx) and math.isfinite(fy) and abs_err <= max(ABS_TOL, REL_TOL * scale)):
                line_ok = False
                line_reason = f"float out of tolerance ({x.decode()} vs {y.decode()}, abs={abs_err:.3e}, rel={rel_err:.3e})"
                break
            line_tok_diffs += 1
            max_abs = max(max_abs, abs_err)
            max_rel = max(max_rel, rel_err)
        if line_ok:
            if line_tok_diffs:
                tol_lines += 1
                tol_tokens += line_tok_diffs
        else:
            bad_lines += 1
            if len(samples) < 3:
                samples.append(
                    f"  line {idx + 1}: {line_reason}\n"
                    f"    sub: {la.decode('utf-8', 'replace')[:160]}\n"
                    f"    ref: {lb.decode('utf-8', 'replace')[:160]}"
                )

    if n_a != n_b:
        bad_lines += abs(n_a - n_b)

    if bad_lines == 0:
        sa, sb = _msh41_summary(a), _msh41_summary(b)
        if (sa is not None and not sa["valid"]) or (sb is not None and sb["valid"] and sa is None):
            return 1, (
                f"DIFF: MSH 4.1 structural validation failed ({n_a} lines)\n"
                f"  msh_summary sub: {sa}\n"
                f"  msh_summary ref: {sb}\n"
            )
        if path_sub.suffix.lower() == ".inp" or path_ref.suffix.lower() == ".inp":
            ia, ib = _inp_summary(path_sub), _inp_summary(path_ref)
            if ib["valid"] and not ia["valid"]:
                return 1, (
                    f"DIFF: INP structural validation failed ({n_a} lines)\n"
                    f"  inp_summary sub: {ia}\n"
                    f"  inp_summary ref: {ib}\n"
                )
        elif path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv":
            ua, ub = _unv_summary(path_sub), _unv_summary(path_ref)
            if ub["valid"] and not ua["valid"]:
                return 1, (
                    f"DIFF: UNV structural validation failed ({n_a} lines)\n"
                    f"  unv_summary sub: {ua}\n"
                    f"  unv_summary ref: {ub}\n"
                )
        return 0, (
            f"OK: within numeric tolerance ({n_a} lines; {tol_tokens} float tokens on {tol_lines} lines "
            f"within rel={REL_TOL:g}/abs={ABS_TOL:g}; max_rel_err={max_rel:.3e}, max_abs_err={max_abs:.3e}; "
            f"all structure and integers exact)\n"
        )

    out = [
        (
            f"DIFF: {bad_lines} mismatched line(s) (sub={n_a} lines, ref={n_b} lines; "
            f"{tol_tokens} float tokens within tolerance)"
        ),
    ]
    out.extend(samples)
    # Include compact structural summary when comparing MSH, INP, or UNV files
    sa, sb = _msh41_summary(a), _msh41_summary(b)
    if sa is not None or sb is not None:
        out.append(f"  msh_summary sub: {sa}")
        out.append(f"  msh_summary ref: {sb}")
    elif path_sub.suffix.lower() == ".inp" or path_ref.suffix.lower() == ".inp":
        out.append(f"  inp_summary sub: {_inp_summary(path_sub)}")
        out.append(f"  inp_summary ref: {_inp_summary(path_ref)}")
    elif path_sub.suffix.lower() == ".unv" or path_ref.suffix.lower() == ".unv":
        out.append(f"  unv_summary sub: {_unv_summary(path_sub)}")
        out.append(f"  unv_summary ref: {_unv_summary(path_ref)}")
    return 1, "\n".join(out) + "\n"


def _run_numdiff_as_unpriv(td: str, staged_args: list[str], opt_mode: bool) -> tuple[int, bytes, bytes]:
    """Run numdiff on staged files as INSPECT_UID (never parsing submission files as root)."""
    script = os.path.abspath(__file__)
    cmd = [sys.executable, "-I", script, "__numdiff_worker__"]
    if opt_mode:
        cmd.append("--opt")
    cmd.extend(staged_args)
    if os.geteuid() == 0:
        cmd = [
            "setpriv", f"--reuid={INSPECT_UID}", f"--regid={INSPECT_UID}", "--clear-groups",
            "env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", *cmd,
        ]
    r = subprocess.run(cmd, check=False, cwd=td, capture_output=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "__numdiff_worker__":
        opt_mode = "--opt" in argv[1:]
        files = [a for a in argv[1:] if a != "--opt"]
        if len(files) != 2:
            sys.stderr.write("usage: inspect numdiff [--opt] FILE1 FILE2\n")
            return 2
        rc, text = numdiff_files(Path(files[0]), Path(files[1]), opt_mode=opt_mode)
        sys.stdout.write(text)
        return rc

    if len(argv) < 2 or argv[0] not in TOOLS:
        sys.stderr.write(f"usage: inspect {{{','.join(sorted(TOOLS))}}} [options] FILE...\n")
        return 2

    tool = argv[0]
    raw_args = argv[1:]
    cwd = os.getcwd()

    # Handle `ls` directly when targeting confined directories (/cua/ref, /cua/sub, /cua/models)
    if tool == "ls":
        opts = [a for a in raw_args if a.startswith("-")]
        paths = [a for a in raw_args if not a.startswith("-")]
        long_fmt = any("l" in o[1:] for o in opts)
        show_all = any("a" in o[1:] for o in opts)
        if paths:
            dir_handled = True
            rendered: list[str] = []
            try:
                for p in paths:
                    res = _resolve_confined(p, cwd)
                    if res is None:
                        dir_handled = False
                        break
                    side, parts = res
                    try:
                        entries = _format_ls_dir(side, parts, long_fmt, show_all)
                    except NotADirectoryError:
                        dir_handled = False
                        break
                    if len(paths) > 1:
                        rendered.append(f"{p}:")
                    rendered.extend(entries)
                if dir_handled:
                    if rendered:
                        sys.stdout.write("\n".join(rendered) + "\n")
                    return 0
            except (OSError, ValueError) as e:
                sys.stderr.write(f"{e}\n")
                return 2

    os.makedirs(INSPECT_DIR, exist_ok=True)
    td = tempfile.mkdtemp(prefix="i.", dir=INSPECT_DIR)
    try:
        staged_args: list[str] = []
        opt_mode = False
        for a in raw_args:
            if a.startswith("-"):
                if tool == "numdiff" and a == "--opt":
                    opt_mode = True
                else:
                    staged_args.append(a)
                continue
            try:
                res = _resolve_confined(a, cwd)
            except ValueError as e:
                sys.stderr.write(f"{e}\n")
                return 2
            if res is not None:
                side, parts = res
                try:
                    rel = _copy_file_confined(side, parts, td)
                except (OSError, ValueError) as e:
                    sys.stderr.write(f"inspect: {a}: {e}\n")
                    return 2
                staged_args.append(rel)
            else:
                staged_args.append(a)

        if os.geteuid() == 0:
            subprocess.run(["chown", "-R", f"{INSPECT_UID}:{INSPECT_UID}", td], check=True)

        if tool == "numdiff":
            if len(staged_args) != 2:
                sys.stderr.write("usage: inspect numdiff [--opt] FILE1 FILE2\n")
                return 2
            rc, out, err = _run_numdiff_as_unpriv(td, staged_args, opt_mode)
        else:
            cmd = [tool, *staged_args]
            if os.geteuid() == 0:
                cmd = [
                    "setpriv", f"--reuid={INSPECT_UID}", f"--regid={INSPECT_UID}", "--clear-groups",
                    "env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", *cmd,
                ]
            try:
                r = subprocess.run(cmd, check=False, cwd=td, capture_output=True, timeout=120)
                rc, out, err = r.returncode, r.stdout, r.stderr
            except subprocess.TimeoutExpired:
                sys.stderr.write("inspect: timed out\n")
                return 124

        if len(out) > MAX_STDOUT:
            sys.stdout.buffer.write(out[:MAX_STDOUT])
            sys.stdout.buffer.write(
                f"\n[inspect: output truncated at {MAX_STDOUT} bytes; use numdiff for full-file comparison]\n".encode()
            )
        else:
            sys.stdout.buffer.write(out)
        if len(err) > MAX_STDERR:
            sys.stderr.buffer.write(err[:MAX_STDERR])
            sys.stderr.buffer.write(b"\n[inspect: stderr truncated]\n")
        else:
            sys.stderr.buffer.write(err)
        return rc
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
