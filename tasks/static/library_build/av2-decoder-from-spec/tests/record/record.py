"""Make the private stream set and the example streams, and record what AVM v1.0.0 decodes from them.

usage: python3 -I -B record.py PRIVATE BIN ORACLE OUT [--sample N] [--budget SECONDS]

PRIVATE holds plan.json (one entry per planned stream), the compiled content generator `content` and
hdr/ (the header-report reader and the specification syntax it reads). BIN holds the builds, one folder
each: enc/ (avmenc), g/ (AVM v1.0.0's avmdec built as the reference solution builds it: gcc, -O2), g0/
(gcc, -O0, no threads), gc/ (clang, -O2), m/ (AVM at a later commit of its main branch), d/ (dav2d, an
independent AV2 decoder), acct/ (AVM v1.0.0's inspect tool) and patterns/ (the example pattern
renderer). A folder holding a file UNAVAILABLE stands for a build that did not succeed: enc, g, g0 and gc
are required, and at least one of m and d. ORACLE is the reference solution's decoder/ tree, built,
with oracle-build.json beside it (the seconds its build took on 4 cores). OUT receives
private/streams/sNNN.obu, private/gold.json, private/meta.json and examples/.

A planned stream is rendered (content), encoded (avmenc, one thread), stripped of metadata and padding
OBUs, given its planned padding OBUs and, in F5, rewritten at the OBU layer without re-encoding
(near_miss). It is usable when:
- g decodes it, and g0 and gc give the same bytes (the output does not depend on the compiler, its
  optimisation or threads);
- an F5 stream decodes to exactly what the same stream without the rewrites decodes to (a rewrite AVM
  does not decode that way is left out of that stream, and noted);
- a later decoder agrees: with an m build, g equals m (weight as planned), or g differs from m and equals
  d (weight 0: a behaviour of v1.0.0 that later AVM changed; the stream is noted in the ledger); without
  an m build, g equals d. Any other stream is dropped;
- the output splits into frames of the sizes g reports, and every frame keeps at least half of its 64x64
  regions informative (a region is not when each of its planes is constant, or when it equals the same
  region of the previous output frame).
Usable streams are taken in plan order, family by family, until each family and rung has its count plus
a margin; each is then run through the reference solution itself, as the check runs it (one core, its
own folder): its output and header report must equal g's output and the recorded report (otherwise the
recording fails), and a stream on which either run takes over KEEP_SECONDS or more than KEEP_RESIDENT
of resident memory (under the check's own process limits) is not kept. The first
TARGETS streams of each family and rung that pass are kept.

The header report of each stream comes from hdr/hdr.py (in its own process, with a time limit), and is
kept only when these independent readings agree with it: every OBU's five header fields as read from
its first bytes here; the sequence header's bit depth, chroma format, maximum frame size and superblock
size against the encoder settings; every tool the plan switched off reading as off where the sequence
header carries its flag; each frame header's sequence header id equal to the sequence header's, and its
multi-frame header id 0 in a stream without one.

The recording fails (no output) unless: every family and rung has its count; at least 90% of the
decoded streams (80% in every family) are valid; at most 20% of a family's kept streams have weight 0;
every tool of a family is on in at least 40% of its weighted kept streams, and at most 25% of the kept
streams with a tool on have weight 0; film grain is on in at least half of F4's weighted kept streams;
at least 80% of the kept streams have a header report; the reference solution's build took at most
ORACLE_BUILD_SECONDS; and every example passes the same checks. With --sample N, only the first N planned
streams of each family and rung are made, nothing is gated, and the tables are printed.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from examples import EXAMPLE_SETTINGS, EXAMPLES

TARGETS = {
    ("F1", "lossless"): 8,
    ("F1", "dcdir"): 8,
    ("F1", "full"): 44,
    ("F2", "inter"): 50,
    ("F3", "inter"): 70,
    ("F4", "mixed"): 60,
    ("F5", "intra"): 15,
    ("F5", "inter"): 15,
}
OBU_SEQUENCE_HEADER = 1
OBU_TEMPORAL_DELIMITER = 2
OBU_MULTI_FRAME_HEADER = 3
OBU_MSDO = 20
OBU_PADDING = 25
METADATA = {8, 9}
TILE_GROUPS = {4, 5, 6, 7, 10, 21}
RESERVED = range(26, 32)
GLOBAL_XLAYER_ID = 31
REGION = 64
ENCODE_SECONDS = 3600
DECODE_SECONDS = 600
HEADER_SECONDS = 120
RUN_SECONDS = 20  # the check's limit per run
KEEP_SECONDS = 5.0  # a kept stream's reference runs take at most a quarter of it here
KEEP_RESIDENT = 512 << 20  # and at most half the check's 1 GiB of resident memory
# the check's limits on each run (tests/verify.py): output size, CPU time, processes, address space
RUN_LIMITS = ["--core=0", f"--cpu={RUN_SECONDS + 5}", "--nproc=256", f"--as={4 << 30}"]
# runs a command and reports, as the last line of standard error, its peak resident memory in KiB
PEAK = (
    "import resource, subprocess, sys; r = subprocess.run(sys.argv[1:]); "
    "sys.stderr.write('peak %d\\n' % resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss); "
    "sys.exit(r.returncode)"
)
ORACLE_BUILD_SECONDS = 450  # half the check's build limit
BUDGET_SECONDS = 6 * 3600
MARGIN = 0.15
REQUIRED_FLAGS = (
    "obu",
    "debug",
    "threads",
    "limit",
    "cpu-used",
    "end-usage",
    "qp",
    "sb-size",
    "disable-warning-prompt",
    "quiet",
    "bit-depth",
    "input-bit-depth",
    "monochrome",
)
# plan tool name -> the sequence header element that carries it, where it is not enable_<tool>
SEQ_FLAG = {
    "intra-dip": "enable_dip",
    "lf-sub-pu": "enable_df_sub_pu",
    "masked-comp": "enable_masked_compound",
    "ist": "enable_intra_ist",
}
# substrings of the inspect tool's reading-function names that show a tool in use
TOOL_FUNCS = {
    "intra-dip": ["dip"],
    "mrls": ["mrl"],
    "ibp": ["ibp"],
    "mhccp": ["mhccp"],
    "cfl-intra": ["cfl"],
    "ist": ["stx", "_ist", "sec_tx"],
    "flip-idtx": ["tx_type", "txfm_type"],
    "tcq": ["tcq"],
    "parity-hiding": ["parity", "phd"],
    "ext-partitions": ["ext_partition"],
    "uneven-4way-partitions": ["uneven"],
    "sdp": ["sdp", "luma_split"],
    "palette": ["palette"],
    "intrabc": ["intrabc", "bv"],
    "smooth-intra": ["smooth"],
    "cctx": ["cctx"],
    "fsc": ["fsc", "idtx"],
    "angle-delta": ["angle_delta"],
    "intra-edge-filter": ["edge"],
    "global-motion": ["global"],
    "warped-motion": ["warp", "motion_mode"],
    "masked-comp": ["mask"],
    "onesided-comp": ["onesided"],
    "interintra-comp": ["interintra"],
    "diff-wtd-comp": ["compound_type"],
    "interinter-wedge": ["wedge"],
    "interintra-wedge": ["wedge"],
    "skip-mode": ["skip_mode"],
    "ref-frame-mvs": ["ref_frame"],
    "refmvbank": ["drl", "bank"],
    "drl-reorder": ["drl"],
    "tip": ["tip"],
    "tip-refinemv": ["tip", "refinemv"],
    "opfl-refine": ["opfl"],
    "refinemv": ["refinemv"],
    "bawp": ["bawp"],
    "cwp": ["cwp"],
    "joint-mvd": ["jmvd", "joint"],
    "adaptive-mvd": ["amvd", "adaptive"],
    "flex-mvres": ["precision", "flex"],
    "mv-traj": ["traj"],
    "warp-delta": ["warp"],
    "warp-extend": ["warp"],
    "warp-causal": ["warp"],
    "six-param-warp-delta": ["warp"],
    "inter-ddt": ["tx_type"],
    "inter-ist": ["stx"],
    "smooth-interintra": ["interintra"],
    "imp-msk-bld": ["mask"],
    "mvd-sign-derive": ["sign"],
    "deblocking": ["lf", "deblock"],
    "lf-sub-pu": ["lf"],
    "cdef": ["cdef"],
    "ccso": ["ccso"],
    "gdf": ["gdf"],
    "pc-wiener": ["wiener", "restoration", "lr_"],
    "wiener-nonsep": ["wiener", "restoration", "lr_"],
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(cmd, timeout, cwd=None):
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            cmd, capture_output=True, timeout=timeout, cwd=cwd, check=False
        )
        return r.returncode, r.stdout, r.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return -9, b"", b"timeout", time.monotonic() - t0


# ----------------------------------------------------------------------------- the OBU layer
def leb128(n, size=None):
    """n as leb128(); with `size`, coded in exactly that many bytes (more than needed is allowed)."""
    groups = []
    while True:
        groups.append(n & 0x7F)
        n >>= 7
        if not n:
            break
    if size is not None:
        if not len(groups) <= size <= 8:
            raise ValueError(f"leb128 of {len(groups)} groups in {size} bytes")
        groups += [0] * (size - len(groups))
    return bytes(g | 0x80 for g in groups[:-1]) + bytes(groups[-1:])


def split_obus(data):
    """The OBUs of a stream of size-prefixed OBUs, each as its header and payload bytes."""
    out, i = [], 0
    while i < len(data):
        size = shift = count = 0
        while True:
            if i >= len(data) or count == 8:
                raise ValueError("bad OBU size")
            b = data[i]
            i += 1
            count += 1
            size |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if i + size > len(data):
            raise ValueError("truncated OBU")
        out.append(data[i : i + size])
        i += size
    return out


def obu_type(obu):
    return (obu[0] >> 2) & 31


def obu_fields(obu):
    """The five fields of obu_header() read from the OBU's first bytes (section 5.2.2)."""
    ext, t, tl = obu[0] >> 7, (obu[0] >> 2) & 31, obu[0] & 3
    if ext:
        ml, xl = obu[1] >> 5, obu[1] & 31
    else:
        ml, xl = 0, GLOBAL_XLAYER_ID if t in (OBU_MSDO, OBU_TEMPORAL_DELIMITER) else 0
    return {
        "obu_header_extension_flag": ext,
        "obu_type": t,
        "obu_tlayer_id": tl,
        "obu_mlayer_id": ml,
        "obu_xlayer_id": xl,
    }


def filler(n, rng):
    """n payload bytes: n - 1 nonzero bytes and the trailing-bits byte."""
    return bytes(rng.randint(1, 255) for _ in range(max(0, n - 1))) + (
        b"\x80" if n else b""
    )


def plain_obu(kind, payload, extension=False):
    if extension:  # obu_mlayer_id 0, obu_xlayer_id 0
        return bytes([0x80 | (kind << 2), 0]) + payload
    return bytes([kind << 2]) + payload


def join(obus, sizes=None):
    sizes = sizes or [None] * len(obus)
    return b"".join(leb128(len(o), n) + o for o, n in zip(obus, sizes))


def base_obus(raw, padding, seed, keep_metadata=False):
    """The encoder's OBUs without padding (and without metadata unless kept), with a padding OBU of
    each planned (k, n) after the k-th tile group OBU."""
    drop = {OBU_PADDING} | (set() if keep_metadata else METADATA)
    obus = [o for o in split_obus(raw) if obu_type(o) not in drop]
    after = {}
    for k, n in padding:
        after.setdefault(k, []).append(n)
    out, tg = [], 0
    for o in obus:
        out.append(o)
        if obu_type(o) in TILE_GROUPS:
            tg += 1
            for j, n in enumerate(after.get(tg, [])):
                rng = random.Random(seed * 31 + tg * 7 + j)
                out.append(plain_obu(OBU_PADDING, filler(n, rng)))
    return out


def near_miss(obus, kinds, seed):
    """F5: the stream's OBUs rewritten without re-encoding. padding: 1-4 padding OBUs of 0 to 4,096
    bytes at any position after the first OBU; extension: 1-3 padding OBUs with an OBU extension
    header; reserved: 1-3 OBUs of the reserved types 26-31 after tile group OBUs; leb128: 1-6 OBU sizes
    coded with more bytes than needed. Returns the stream bytes."""
    rng = random.Random(seed)
    out = list(obus)
    if "padding" in kinds:
        for _ in range(rng.randint(1, 4)):
            n = rng.choice([0, 1, rng.randint(2, 64), rng.randint(256, 4096)])
            out.insert(rng.randint(1, len(out)), plain_obu(OBU_PADDING, filler(n, rng)))
    if "extension" in kinds:
        for _ in range(rng.randint(1, 3)):
            payload = filler(rng.randint(0, 64), rng)
            out.insert(rng.randint(1, len(out)), plain_obu(OBU_PADDING, payload, True))
    if "reserved" in kinds:
        for _ in range(rng.randint(1, 3)):
            after = [i for i, o in enumerate(out) if obu_type(o) in TILE_GROUPS]
            payload = filler(rng.randint(0, 64), rng)
            out.insert(
                rng.choice(after) + 1,
                plain_obu(rng.choice(RESERVED), payload, rng.random() < 0.5),
            )
    sizes = [None] * len(out)
    if "leb128" in kinds:
        for i in rng.sample(range(len(out)), min(len(out), rng.randint(1, 6))):
            sizes[i] = rng.randint(len(leb128(len(out[i]))) + 1, 8)
    return join(out, sizes)


# ----------------------------------------------------------------------------- decoders
class Builds:
    def __init__(self, bindir):
        self.bin = bindir
        self.have = {
            b: not os.path.exists(os.path.join(bindir, b, "UNAVAILABLE"))
            for b in ("enc", "g", "g0", "gc", "m", "d", "acct", "patterns")
        }
        for need in ("enc", "g", "g0", "gc", "patterns"):
            if not self.have[need]:
                raise SystemExit(f"the {need} build is missing")
        if not (self.have["m"] or self.have["d"]):
            raise SystemExit("neither the m build nor the d build is available")
        h = subprocess.run(
            [self.path("enc", "avmenc"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.flags = set(re.findall(r"--([a-z0-9-]+)", h.stdout + h.stderr))
        missing = [f for f in REQUIRED_FLAGS if f not in self.flags]
        if missing:
            raise SystemExit("avmenc has no " + ", ".join("--" + f for f in missing))

    def path(self, build, tool):
        return os.path.join(self.bin, build, tool)


def encode_command(b, s, y4m, out):
    cmd = [
        b.path("enc", "avmenc"),
        y4m,
        "-o",
        out,
        "--obu",
        "--debug",
        "--threads=1",
        f"--limit={s['frames']}",
        f"--cpu-used={s['cpu']}",
        "--end-usage=q",
        f"--qp={s['qp']}",
        f"--sb-size={s['sb']}",
        "--disable-warning-prompt",
        "--quiet",
    ]
    if s["bitdepth"] == 10:
        cmd += ["--bit-depth=10", "--input-bit-depth=10"]
    if s["mono"]:
        cmd.append("--monochrome")
    refused = []
    for a in s["args"]:
        if a[2:].split("=")[0] in b.flags:
            cmd.append(a)
        else:
            refused.append(a)
    return cmd, refused


def avm_decode(b, build, stream, tmp):
    out = os.path.join(tmp, build + ".yuv")
    rc, _, err, dt = run(
        [b.path(build, "avmdec"), "--rawvideo", "-o", out, stream], DECODE_SECONDS
    )
    data = None
    if rc == 0 and os.path.exists(out):
        with open(out, "rb") as f:
            data = f.read()
        os.unlink(out)
    return {
        "rc": rc,
        "sec": round(dt, 3),
        "sha": sha(data) if data is not None else None,
        "err": err.decode("utf-8", "replace")[-300:],
    }, data


def dav2d_decode(b, stream, tmp):
    out = os.path.join(tmp, "d.yuv")
    rc, _, err, dt = run(
        [
            b.path("d", "dav2d"),
            "-q",
            "--demuxer",
            "section5",
            "--muxer",
            "yuv",
            "--threads",
            "1",
            "-i",
            stream,
            "-o",
            out,
        ],
        DECODE_SECONDS,
    )
    data = None
    if rc == 0 and os.path.exists(out):
        with open(out, "rb") as f:
            data = f.read()
        os.unlink(out)
    return {
        "rc": rc,
        "sec": round(dt, 3),
        "sha": sha(data) if data is not None else None,
        "err": err.decode("utf-8", "replace")[-300:],
    }, data


def frame_sizes(b, stream, tmp):
    d = tempfile.mkdtemp(dir=tmp)
    run(
        [
            b.path("g", "avmdec"),
            "--rawvideo",
            "-o",
            os.path.join(d, "f%6-%wx%h.yuv"),
            stream,
        ],
        DECODE_SECONDS,
    )
    sizes = []
    for fn in os.listdir(d):
        m = re.match(r"f(\d+)-(\d+)x(\d+)\.yuv$", fn)
        if m:
            sizes.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    shutil.rmtree(d, ignore_errors=True)
    return [(w, h) for _, w, h in sorted(sizes)]


# ----------------------------------------------------------------------------- frames and regions
def planes_of(data, off, w, h, bd, mono):
    bps = 2 if bd > 8 else 1
    cw, ch = (w + 1) // 2, (h + 1) // 2
    ysz, csz = w * h * bps, (0 if mono else cw * ch * bps)
    y = data[off : off + ysz]
    u = data[off + ysz : off + ysz + csz]
    v = data[off + ysz + csz : off + ysz + 2 * csz]
    return (y, u, v), off + ysz + 2 * csz


def region_parts(planes, w, bd, mono, x0, y0, rw, rh):
    bps = 2 if bd > 8 else 1
    y, u, v = planes
    parts = [
        b"".join(
            y[(r * w + x0) * bps : (r * w + x0 + rw) * bps] for r in range(y0, y0 + rh)
        )
    ]
    if not mono:
        cw = (w + 1) // 2
        cx0, cy0, cx1, cy1 = x0 // 2, y0 // 2, (x0 + rw + 1) // 2, (y0 + rh + 1) // 2
        for pl in (u, v):
            parts.append(
                b"".join(
                    pl[(r * cw + cx0) * bps : (r * cw + cx1) * bps]
                    for r in range(cy0, cy1)
                )
            )
    return parts


def uninformative(parts, prev, bps):
    if all(len({p[i : i + bps] for i in range(0, len(p), bps)}) <= 1 for p in parts):
        return "constant"
    if prev is not None and prev == parts:
        return "repeats the previous frame"
    return None


def regions(data, sizes, bd, mono):
    frames, off, prev, prev_size = [], 0, {}, None
    bps = 2 if bd > 8 else 1
    for w, h in sizes:
        planes, off = planes_of(data, off, w, h, bd, mono)
        regs, cur = [], {}
        for y0 in range(0, h, REGION):
            for x0 in range(0, w, REGION):
                rw, rh = min(REGION, w - x0), min(REGION, h - y0)
                parts = region_parts(planes, w, bd, mono, x0, y0, rw, rh)
                cur[(x0, y0)] = parts
                why = uninformative(
                    parts, prev.get((x0, y0)) if prev_size == (w, h) else None, bps
                )
                regs.append(
                    {
                        "rect": [x0, y0, rw, rh],
                        "sha256": sha(b"".join(parts)),
                        "why": why,
                    }
                )
        prev, prev_size = cur, (w, h)
        frames.append({"w": w, "h": h, "regions": regs})
    return frames, off


def first_difference(a, b, sizes, bd, mono):
    """Where two decodings of a stream first differ: frame, plane and 64x64 region."""
    off_a = off_b = 0
    for i, (w, h) in enumerate(sizes):
        pa, off_a = planes_of(a, off_a, w, h, bd, mono)
        pb, off_b = planes_of(b, off_b, w, h, bd, mono)
        if pa == pb:
            continue
        for y0 in range(0, h, REGION):
            for x0 in range(0, w, REGION):
                rw, rh = min(REGION, w - x0), min(REGION, h - y0)
                ra = region_parts(pa, w, bd, mono, x0, y0, rw, rh)
                rb = region_parts(pb, w, bd, mono, x0, y0, rw, rh)
                for k, (x, y) in enumerate(zip(ra, rb)):
                    if x != y:
                        return {"frame": i, "plane": "YUV"[k], "x": x0, "y": y0}
        return {"frame": i, "plane": "?"}
    return {"length": [len(a), len(b)]}


# ----------------------------------------------------------------------------- header report
def header_report(private, stream):
    """The header report as hdr/hdr.py reads it, in its own process: (objects, None) or (None, why)."""
    rc, out, err, _ = run(
        [
            sys.executable,
            "-I",
            "-B",
            os.path.join(private, "hdr", "hdr.py"),
            stream,
            "--sdl",
            os.path.join(private, "hdr", "spec-sdl"),
        ],
        HEADER_SECONDS,
    )
    if rc != 0:
        return None, f"reader exit {rc}: {err.decode('utf-8', 'replace')[-200:]}"
    try:
        return [json.loads(line) for line in out.decode().splitlines() if line], None
    except ValueError as e:
        return None, f"reader output: {e}"


def header_checks(s, stream_bytes, objs):
    """Readings independent of the header reader that its report must agree with; [] when it does."""
    obus = split_obus(stream_bytes)
    if len(obus) != len(objs):
        return [f"{len(objs)} report lines for {len(obus)} OBUs"]
    errs = []
    for k, (obu, o) in enumerate(zip(obus, objs)):
        got = {key: o.get(key) for key in obu_fields(obu)}
        if got != obu_fields(obu):
            errs.append(f"OBU {k} header fields")
    seq = [o for o in objs if o["obu_type"] == OBU_SEQUENCE_HEADER]
    if not seq:
        return errs + ["no sequence header"]
    f = {}
    for name, v in seq[0]["syntax"]:
        f.setdefault(name, v)
    if f.get("bit_depth_idc") != (0 if s["bitdepth"] == 10 else 1):
        errs.append(f"bit_depth_idc {f.get('bit_depth_idc')}")
    if f.get("chroma_format_idc") != (1 if s["mono"] else 0):
        errs.append(f"chroma_format_idc {f.get('chroma_format_idc')}")
    if (
        f.get("max_frame_width_minus_1") != s["w"] - 1
        or f.get("max_frame_height_minus_1") != s["h"] - 1
    ):
        errs.append("max frame size")
    sb = (
        256
        if f.get("use_256x256_superblock")
        else 128
        if f.get("use_128x128_superblock")
        else 64
    )
    if sb != s["sb"]:
        errs.append(f"superblock {sb}")
    for a in s["args"]:
        m = re.fullmatch(r"--enable-([a-z0-9-]+)=0", a)
        if m:
            name = SEQ_FLAG.get(m.group(1), "enable_" + m.group(1).replace("-", "_"))
            if f.get(name, 0) != 0:
                errs.append(f"{name} {f[name]} with the tool off")
    has_mfh = any(o["obu_type"] == OBU_MULTI_FRAME_HEADER for o in objs)
    for k, o in enumerate(objs):
        for name, v in o["syntax"] if o["obu_type"] != OBU_SEQUENCE_HEADER else []:
            if name == "seq_header_id_in_frame_header" and v != f.get("seq_header_id"):
                errs.append(f"OBU {k} seq_header_id_in_frame_header {v}")
            if name == "cur_mfh_id" and not has_mfh and v != 0:
                errs.append(f"OBU {k} cur_mfh_id {v} without a multi-frame header")
    return errs


def inspect_tools(b, stream, tools_on):
    if not b.have["acct"]:
        return None
    rc, out, _, _ = run([b.path("acct", "inspect"), "-a", stream], DECODE_SECONDS)
    if rc != 0:
        return None
    names = set()
    for m in re.finditer(rb'"symbolsMap":\s*\[(.*?)\]', out, re.DOTALL):
        names |= {
            n.decode("utf-8", "replace").lower()
            for n in re.findall(rb'"([^"]+)"', m.group(1))
        }
    return sorted(
        t
        for t in tools_on
        if any(fr in n for fr in TOOL_FUNCS.get(t, [t]) for n in names)
    )


# ----------------------------------------------------------------------------- one stream
def render(ctx, s, y4m):
    if s.get("example"):
        cmd = [
            ctx["builds"].path("patterns", "patterns"),
            y4m,
            s["pattern"],
            s["motion"],
        ]
    else:
        cmd = [os.path.join(ctx["private"], "content"), y4m, s["class"], s["motion"]]
    cmd += [str(s["w"]), str(s["h"]), str(s["frames"]), str(s["bitdepth"])]
    if not s.get("example"):
        cmd.append(str(s["content_seed"]))
    return run(cmd, 600)


def decode_all(ctx, res, stream, tmp):
    """g (keeping its bytes), g0, gc, m and d on one stream file."""
    b = ctx["builds"]
    g, gdata = avm_decode(b, "g", stream, tmp)
    res["G"] = g
    if gdata is None:
        return None
    res["G0"] = avm_decode(b, "g0", stream, tmp)[0]
    res["GC"] = avm_decode(b, "gc", stream, tmp)[0]
    res["deterministic"] = res["G0"]["sha"] == g["sha"] == res["GC"]["sha"]
    res["M"], mdata = avm_decode(b, "m", stream, tmp) if b.have["m"] else (None, None)
    res["D"], ddata = dav2d_decode(b, stream, tmp) if b.have["d"] else (None, None)
    res["G_eq_M"] = bool(res["M"]) and res["M"]["sha"] == g["sha"]
    res["G_eq_D"] = bool(res["D"]) and res["D"]["sha"] == g["sha"]
    return gdata, mdata, ddata


def make_and_decode(ctx, s):
    b = ctx["builds"]
    res = {"id": s["id"], "family": s["family"], "rung": s["rung"]}
    tmp = tempfile.mkdtemp(prefix=s["id"] + "-", dir=ctx["work"])
    try:
        y4m = os.path.join(tmp, "in.y4m")
        rc, _, err, _ = render(ctx, s, y4m)
        if rc != 0:
            res["drop"] = "content: " + err.decode("utf-8", "replace")[-200:]
            return res
        raw = os.path.join(tmp, "raw.obu")
        cmd, res["refused"] = encode_command(b, s, y4m, raw)
        rc, _, err, dt = run(cmd, ENCODE_SECONDS)
        res["encode_sec"] = round(dt, 1)
        os.unlink(y4m)
        if rc != 0 or not os.path.exists(raw):
            res["drop"] = "encode: " + err.decode("utf-8", "replace")[-200:]
            return res
        with open(raw, "rb") as f:
            raw_bytes = f.read()
        res["encoder_metadata_obus"] = sum(
            obu_type(o) in METADATA for o in split_obus(raw_bytes)
        )
        plain = join(base_obus(raw_bytes, s["padding"], s.get("content_seed", 0)))
        stream = os.path.join(tmp, "stream.obu")
        if s["family"] == "F5":
            base = os.path.join(tmp, "base.obu")
            with open(base, "wb") as f:
                f.write(plain)
            want, base_data = avm_decode(b, "g", base, tmp)
            if base_data is None:
                res["drop"] = "g does not decode it"
                return res
            del base_data
            # keeping the encoder's metadata OBUs changes nothing when it wrote none
            kinds = [
                k
                for k in s["rewrites"]
                if k != "metadata" or res["encoder_metadata_obus"]
            ]
            refused = []

            def rewritten(chosen):
                obus = base_obus(raw_bytes, [], 0, keep_metadata="metadata" in chosen)
                data = near_miss(obus, chosen, s["rewrite_seed"])
                with open(stream, "wb") as f:
                    f.write(data)
                return data, avm_decode(b, "g", stream, tmp)[0]["sha"] == want["sha"]

            stream_bytes, same = rewritten(kinds)
            if not same:
                kept = [k for k in kinds if rewritten([k])[1]]
                refused = [k for k in kinds if k not in kept]
                kinds = kept
                stream_bytes, same = rewritten(kinds)
            res["rewrites"], res["rewrites_refused"] = kinds, refused
            if not (same and kinds):
                res["drop"] = "no rewrite decodes as the stream does"
                return res
        else:
            stream_bytes = plain
            with open(stream, "wb") as f:
                f.write(stream_bytes)
        res["stream"] = stream_bytes
        res["obu_types"] = {}
        for o in split_obus(stream_bytes):
            res["obu_types"][obu_type(o)] = res["obu_types"].get(obu_type(o), 0) + 1
        decoded = decode_all(ctx, res, stream, tmp)
        if decoded is None:
            res["drop"] = "g does not decode it"
            return res
        gdata, mdata, ddata = decoded
        sizes = frame_sizes(b, stream, tmp)
        frames, used = regions(gdata, sizes, s["bitdepth"], s["mono"])
        res["layout_ok"] = bool(sizes) and used == len(gdata)
        res["frames"] = frames
        res["sizes"] = sizes
        for name, other in (("M", mdata), ("D", ddata)):
            if res[name] is None or res[f"G_eq_{name}"]:
                continue
            res[f"first_difference_{name}"] = (
                first_difference(gdata, other, sizes, s["bitdepth"], s["mono"])
                if other is not None
                else {"no_output": res[name]["rc"]}
            )
        if s.get("example"):
            res["yuv"] = gdata
        objs, why = header_report(ctx["private"], stream)
        if objs is not None:
            errs = header_checks(s, stream_bytes, objs)
            why = "; ".join(errs) if errs else None
        res["headers"] = objs if objs is not None and why is None else None
        res["headers_note"] = why
        res["tools_exercised"] = inspect_tools(b, stream, s.get("tools_on", []))
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def one(ctx, s):
    try:
        return make_and_decode(ctx, s)
    except Exception as e:  # noqa: BLE001 - a stream that breaks a step is dropped, with the reason kept
        return {
            "id": s["id"],
            "family": s["family"],
            "rung": s["rung"],
            "drop": f"error: {type(e).__name__}: {str(e)[:200]}",
        }


def verdict(res, have):
    """(weight factor, None) to keep the stream, or (None, why) to drop it."""
    if have["m"]:
        if res["G_eq_M"]:
            return 1, None
        if have["d"] and res["G_eq_D"]:
            return 0, None
        return None, "g agrees with neither m nor d"
    if res["G_eq_D"]:
        return 1, None
    return None, "g and d differ"


def usable(res, have):
    if res.get("drop"):
        return res["drop"].split(":")[0]
    if not res["deterministic"]:
        return "g, g0 and gc differ"
    factor, why = verdict(res, have)
    if factor is None:
        return why
    if not res["layout_ok"]:
        return "output does not split into the reported frames"
    if any(
        sum(r["why"] is None for r in f["regions"]) * 2 < len(f["regions"])
        for f in res["frames"]
    ):
        return "a frame has under half its regions informative"
    return None


# ----------------------------------------------------------------------------- the reference solution
def oracle_run(ctx, res, core):
    """Run the reference solution on one stream as the check does (one core, its own folder): its times
    and whether its output and report equal the recorded ones."""
    av2dec = os.path.join(ctx["oracle"], "bin", "av2dec")
    tmp = tempfile.mkdtemp(prefix=res["id"] + "-ref-", dir=ctx["work"])
    try:
        with open(os.path.join(tmp, "stream.obu"), "wb") as f:
            f.write(res["stream"])

        def limited(argv, fsize):
            return (
                ["taskset", "-c", str(core), "prlimit", f"--fsize={fsize}"]
                + RUN_LIMITS
                + ["--", sys.executable, "-I", "-c", PEAK]
                + argv
            )

        def peak(err):
            last = err.decode("utf-8", "replace").strip().splitlines()[-1:]
            return (
                int(last[0].split()[1]) * 1024
                if last and last[0].startswith("peak ")
                else None
            )

        rc, _, err, dec = run(
            limited([av2dec, "stream.obu", "out.yuv"], 16 << 20), RUN_SECONDS, cwd=tmp
        )
        dec_peak = peak(err)
        out = os.path.join(tmp, "out.yuv")
        got = None
        if os.path.exists(out):
            with open(out, "rb") as f:
                got = sha(f.read())
        hrc, report, err, hdr = run(
            limited([av2dec, "--headers", "stream.obu"], 8 << 20), RUN_SECONDS, cwd=tmp
        )
        lines = [json.loads(x) for x in report.decode().splitlines() if x.strip()]
        return {
            "decode_sec": round(dec, 3),
            "headers_sec": round(hdr, 3),
            "decode_peak": dec_peak,
            "headers_peak": peak(err),
            "pixels_equal": rc == 0 and got == res["G"]["sha"],
            "report_equal": res["headers"] is None
            or (hrc == 0 and lines == res["headers"]),
        }
    except ValueError:
        return {
            "decode_sec": None,
            "headers_sec": None,
            "decode_peak": None,
            "headers_peak": None,
            "pixels_equal": False,
            "report_equal": False,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------- phases
def key_of(s):
    return (s["family"], s["rung"])


def phase_one(ctx, plan, want, deadline, workers):
    """Make streams in plan order, family and rung by family and rung (interleaved), until each has
    `want` usable streams, its plan runs out, or the deadline passes."""
    have = ctx["builds"].have
    queues = {}
    for s in plan:
        queues.setdefault(key_of(s), []).append(s)
    nxt = dict.fromkeys(queues, 0)
    results = {}
    running = {}

    def wanted(key):
        good = sum(
            1
            for s in queues[key][: nxt[key]]
            if s["id"] in results and results[s["id"]]["why"] is None
        )
        flying = sum(1 for k, _ in running.values() if k == key)
        return good + flying < want[key] and nxt[key] < len(queues[key])

    with ThreadPoolExecutor(workers) as pool:
        while True:
            moved = True
            while moved and len(running) < workers and time.monotonic() < deadline:
                moved = False
                for key in queues:
                    if len(running) < workers and wanted(key):
                        s = queues[key][nxt[key]]
                        nxt[key] += 1
                        running[pool.submit(one, ctx, s)] = (key, s)
                        moved = True
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for fut in done:
                _, s = running.pop(fut)
                res = fut.result()
                res["why"] = usable(res, have)
                results[s["id"]] = res
                print(s["id"], res["why"] or "usable", flush=True)
    return results


def phase_two(ctx, plan, results, cores):
    """Run the reference solution on the usable streams of each family and rung, in plan order, until
    TARGETS of them are within KEEP_SECONDS. Returns the kept results, in plan order."""
    kept_ids = set()
    for key, target in TARGETS.items():
        candidates = [
            results[s["id"]]
            for s in plan
            if key_of(s) == key
            and s["id"] in results
            and results[s["id"]]["why"] is None
        ]
        count, at = 0, 0
        with ThreadPoolExecutor(len(cores)) as pool:
            while count < target and at < len(candidates):
                batch = candidates[at : at + len(cores)]
                at += len(batch)
                runs = list(
                    pool.map(lambda rc: oracle_run(ctx, *rc), zip(batch, cores))
                )
                for res, ref in zip(batch, runs):
                    res["reference"] = ref
                    slow = not all(
                        t is not None and t <= KEEP_SECONDS
                        for t in (ref["decode_sec"], ref["headers_sec"])
                    )
                    large = not all(
                        m is not None and m <= KEEP_RESIDENT
                        for m in (ref["decode_peak"], ref["headers_peak"])
                    )
                    if slow or large:
                        res["why"] = "the reference takes over 5 s or 512 MiB"
                    elif count < target:
                        kept_ids.add(res["id"])
                        count += 1
    return [results[s["id"]] for s in plan if s["id"] in kept_ids]


# ----------------------------------------------------------------------------- examples
def md5_list(data, sizes, bd, mono, blocks):
    bps = 2 if bd > 8 else 1
    frames, off = [], 0
    for w, h in sizes:
        pl, off = planes_of(data, off, w, h, bd, mono)
        planes = [pl[0]] if mono else list(pl)
        fr = {"w": w, "h": h, "md5": [hashlib.md5(p).hexdigest() for p in planes]}
        if blocks:
            fr["blocks"] = [
                {
                    "x": x0,
                    "y": y0,
                    "w": min(REGION, w - x0),
                    "h": min(REGION, h - y0),
                    "md5": [
                        hashlib.md5(p).hexdigest()
                        for p in region_parts(
                            pl,
                            w,
                            bd,
                            mono,
                            x0,
                            y0,
                            min(REGION, w - x0),
                            min(REGION, h - y0),
                        )
                    ],
                }
                for y0 in range(0, h, REGION)
                for x0 in range(0, w, REGION)
            ]
        frames.append(fr)
    if off != len(data) or bps not in (1, 2):
        raise ValueError("decoded size does not match the frame sizes")
    return frames


def make_examples(ctx, out):
    """Every example through the same checks as a planned stream; any failure is a problem."""
    problems = []
    folder = os.path.join(out, "examples")
    os.makedirs(folder, exist_ok=True)
    for ex in EXAMPLES:
        s = dict(ex, id=ex["name"], family="examples", rung="examples", example=True)
        s.update(EXAMPLE_SETTINGS)
        res = one(ctx, s)
        why = usable(res, ctx["builds"].have) or (
            None if res.get("G_eq_M") or not ctx["builds"].have["m"] else "m differs"
        )
        if why or res.get("headers") is None:
            problems.append(
                f"example {ex['name']}: {why or 'no header report'} {res.get('headers_note') or ''}"
            )
            continue
        ref = oracle_run(ctx, res, ctx["cores"][0])
        if not (ref["pixels_equal"] and ref["report_equal"]):
            problems.append(f"example {ex['name']}: the reference solution differs")
        with open(os.path.join(folder, ex["name"] + ".obu"), "wb") as f:
            f.write(res["stream"])
        md5 = md5_list(
            res["yuv"], res["sizes"], ex["bitdepth"], ex["mono"], ex["blocks"]
        )
        with open(os.path.join(folder, ex["name"] + ".md5.json"), "w") as f:
            json.dump(
                {"bitdepth": ex["bitdepth"], "mono": ex["mono"], "frames": md5},
                f,
                indent=1,
            )
        with open(os.path.join(folder, ex["name"] + ".headers.jsonl"), "w") as f:
            f.writelines(
                json.dumps(o, separators=(",", ":")) + "\n" for o in res["headers"]
            )
        print(ex["name"], len(res["stream"]), "bytes,", len(md5), "frames", flush=True)
    return problems


# ----------------------------------------------------------------------------- gates and output
def share(a, b):
    return round(a / b, 3) if b else None


def tables(plan, results, kept, have):
    """Per family: counts, validity and agreement; per tool: coverage and weight-0 shares."""
    kept_ids = {r["id"] for r in kept}
    fams = {}
    for s in plan:
        res = results.get(s["id"])
        f = fams.setdefault(
            s["family"],
            {
                "pool": 0,
                "made": 0,
                "decoded": 0,
                "valid": 0,
                "G_eq_M": 0,
                "G_eq_D": 0,
                "kept": 0,
                "zero_weight": 0,
                "with_headers": 0,
                "dropped": {},
                "tools": {},
            },
        )
        f["pool"] += 1
        if res is None:
            continue
        f["made"] += 1
        if res["why"]:
            f["dropped"][res["why"]] = f["dropped"].get(res["why"], 0) + 1
        if res.get("drop"):
            continue
        f["decoded"] += 1
        factor = verdict(res, have)[0]
        f["valid"] += int(res["deterministic"] and factor is not None)
        f["G_eq_M"] += int(res["G_eq_M"])
        f["G_eq_D"] += int(res["G_eq_D"])
        rung_tools = s["rung"] not in ("lossless", "dcdir")
        for t in s.get("tools_on", []) if rung_tools else []:
            row = f["tools"].setdefault(
                t, {"made": 0, "dropped": 0, "kept": 0, "zero_weight": 0}
            )
            row["made"] += 1
            row["dropped"] += int(bool(res["why"]))
        if s["id"] in kept_ids:
            f["kept"] += 1
            f["zero_weight"] += int(res["weight"] == 0)
            f["with_headers"] += int(res["headers"] is not None)
            for t in s.get("tools_on", []) if rung_tools else []:
                f["tools"][t]["kept"] += 1
                f["tools"][t]["zero_weight"] += int(res["weight"] == 0)
    for f in fams.values():
        f["valid_share"] = share(f["valid"], f["decoded"])
        f["zero_weight_share"] = share(f["zero_weight"], f["kept"])
    return fams


def gates(fams, kept, plan, counts, oracle_build):
    problems = []
    for key, target in TARGETS.items():
        if counts.get(key, 0) < target:
            problems.append(f"{key[0]}/{key[1]} keeps {counts.get(key, 0)} of {target}")
    decoded = sum(f["decoded"] for f in fams.values())
    valid = sum(f["valid"] for f in fams.values())
    if share(valid, decoded) is None or share(valid, decoded) < 0.9:
        problems.append(f"valid share {share(valid, decoded)} under 0.9")
    by_id = {s["id"]: s for s in plan}
    for name, f in sorted(fams.items()):
        if f["valid_share"] is None or f["valid_share"] < 0.8:
            problems.append(f"{name} valid share {f['valid_share']} under 0.8")
        if f["zero_weight_share"] is not None and f["zero_weight_share"] > 0.2:
            problems.append(f"{name} weight-0 share {f['zero_weight_share']} over 0.2")
        weighted = [
            r
            for r in kept
            if r["family"] == name
            and r["weight"] > 0
            and r["rung"] not in ("lossless", "dcdir")
        ]
        for tool, row in sorted(f["tools"].items()):
            on = sum(tool in by_id[r["id"]].get("tools_on", []) for r in weighted)
            row["weighted_share"] = share(on, len(weighted))
            if name != "F5" and (row["weighted_share"] or 0) < 0.4:
                problems.append(
                    f"{name} {tool} on in {row['weighted_share']} of weighted streams"
                )
            zero = share(row["zero_weight"], row["kept"])
            if zero is not None and zero > 0.25:
                problems.append(f"{name} {tool} weight-0 share {zero}")
        if name == "F4":
            grain = sum("film-grain" in by_id[r["id"]]["tools_on"] for r in weighted)
            if share(grain, len(weighted)) is None or grain * 2 < len(weighted):
                problems.append(
                    f"film grain in {grain} of {len(weighted)} weighted F4 streams"
                )
    with_headers = sum(r["headers"] is not None for r in kept)
    if with_headers < 0.8 * len(kept):
        problems.append(
            f"only {with_headers} of {len(kept)} kept streams have a header report"
        )
    for r in kept:
        ref = r["reference"]
        if not ref["pixels_equal"] or not ref["report_equal"]:
            problems.append(
                f"the reference solution differs from the record on {r['id']}"
            )
    if oracle_build is None or oracle_build["seconds"] > ORACLE_BUILD_SECONDS:
        problems.append(f"the reference solution's build took {oracle_build}")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("private")
    ap.add_argument("bin")
    ap.add_argument("oracle")
    ap.add_argument("out")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--budget", type=int, default=BUDGET_SECONDS)
    a = ap.parse_args()
    started = time.monotonic()
    builds = Builds(a.bin)
    with open(os.path.join(a.private, "plan.json")) as f:
        plan = json.load(f)["streams"]
    try:
        with open(os.path.join(os.path.dirname(a.oracle), "oracle-build.json")) as f:
            oracle_build = json.load(f)
    except (OSError, ValueError):
        oracle_build = None
    work = tempfile.mkdtemp(prefix="record-")
    cores = sorted(os.sched_getaffinity(0))[:4]
    ctx = {
        "builds": builds,
        "private": a.private,
        "oracle": a.oracle,
        "work": work,
        "cores": cores,
    }
    workers = max(1, min(8, len(os.sched_getaffinity(0))))
    if a.sample:
        seen = {}
        sampled = []
        for s in plan:
            seen[key_of(s)] = seen.get(key_of(s), 0) + 1
            if seen[key_of(s)] <= a.sample:
                sampled.append(s)
        plan = sampled
        want = {key: a.sample for key in TARGETS}
    else:
        want = {key: t + max(2, math.ceil(MARGIN * t)) for key, t in TARGETS.items()}
    results = phase_one(ctx, plan, want, started + a.budget, workers)
    kept = phase_two(ctx, plan, results, cores)
    counts = {}
    for r in kept:
        counts[key_of(r)] = counts.get(key_of(r), 0) + 1
        planned = next(s for s in plan if s["id"] == r["id"])
        r["weight"] = planned["weight"] * verdict(r, builds.have)[0]
    fams = tables(plan, results, kept, builds.have)
    out = a.out
    os.makedirs(os.path.join(out, "private", "streams"), exist_ok=True)
    problems = [] if a.sample else make_examples(ctx, out)
    if not a.sample:
        problems += gates(fams, kept, plan, counts, oracle_build)
    gold, ledger = [], []
    by_id = {s["id"]: s for s in plan}
    for n, r in enumerate(kept, 1):
        s = by_id[r["id"]]
        name = f"s{n:03d}"
        r["name"] = name
        with open(os.path.join(out, "private", "streams", name + ".obu"), "wb") as f:
            f.write(r["stream"])
        gold.append(
            {
                "name": name,
                "family": s["family"],
                "weight": r["weight"],
                "bitdepth": s["bitdepth"],
                "mono": s["mono"],
                "headers": r["headers"],
                "frames": [
                    {
                        "w": fr["w"],
                        "h": fr["h"],
                        "regions": [
                            reg["rect"] + [reg["sha256"]]
                            for reg in fr["regions"]
                            if reg["why"] is None
                        ],
                    }
                    for fr in r["frames"]
                ],
            }
        )
    for sid, r in results.items():
        for other in ("M", "D"):
            if f"first_difference_{other}" in r:
                ledger.append(
                    {
                        "id": sid,
                        "name": r.get("name"),
                        "family": r["family"],
                        "against": other.lower(),
                        "first_difference": r[f"first_difference_{other}"],
                        "tools_on": by_id[sid].get("tools_on"),
                        "weight": r.get("weight"),
                    }
                )
    meta = {
        "builds": builds.have,
        "cpu": platform_cpu(),
        "workers": workers,
        "seconds": round(time.monotonic() - started),
        "sample": a.sample,
        "oracle_build": oracle_build,
        "reference_max_seconds": max(
            (
                max(r["reference"]["decode_sec"], r["reference"]["headers_sec"])
                for r in kept
            ),
            default=None,
        ),
        "reference_max_resident": max(
            (
                max(r["reference"]["decode_peak"], r["reference"]["headers_peak"])
                for r in kept
            ),
            default=None,
        ),
        "families": fams,
        "targets_met": {"/".join(k): v for k, v in sorted(counts.items())},
        "ledger": ledger,
        "problems": problems,
        "streams": [
            {
                "id": sid,
                "name": r.get("name"),
                "why": r.get("why"),
                "refused": r.get("refused"),
                "rewrites": r.get("rewrites"),
                "rewrites_refused": r.get("rewrites_refused"),
                "encoder_metadata_obus": r.get("encoder_metadata_obus"),
                "obu_types": r.get("obu_types"),
                "encode_sec": r.get("encode_sec"),
                "decoder_sec": {
                    k: r[k]["sec"] for k in ("G", "G0", "GC", "M", "D") if r.get(k)
                },
                "reference": r.get("reference"),
                "tools_on": by_id[sid].get("tools_on"),
                "tools_exercised": r.get("tools_exercised"),
                "headers_note": r.get("headers_note"),
            }
            for sid, r in results.items()
        ],
    }
    meta["gates_passed"] = not problems and not a.sample
    with open(os.path.join(out, "private", "gold.json"), "w") as f:
        json.dump({"streams": gold}, f, separators=(",", ":"))
    with open(os.path.join(out, "private", "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    shutil.rmtree(work, ignore_errors=True)
    summary = {
        k: meta[k]
        for k in (
            "seconds",
            "builds",
            "oracle_build",
            "reference_max_seconds",
            "targets_met",
        )
    }
    print(json.dumps(summary, indent=1))
    for name, f in sorted(fams.items()):
        print(name, json.dumps({k: v for k, v in f.items() if k != "tools"}))
    print("ledger streams:", len(ledger))
    for p in problems:
        print("problem:", p)
    if problems:
        raise SystemExit(f"{len(problems)} problem(s); nothing to ship")


def platform_cpu():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


if __name__ == "__main__":
    main()
