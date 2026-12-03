"""Make the private stream set and record its expected decoded output.

usage: python3 -I -B record.py PRIVATE BIN OUT

PRIVATE holds plan.json (one entry per stream), hdr/ (the header report reader and the specification's
syntax it reads) and the compiled content generator `content`. BIN holds five decoder builds, each in
its own folder: g/ (AVM v1.0.0 for plain C, with its encoder avmenc), g0/ (the same source built
without optimisation or threads), m/ (AVM at a later commit of its main branch), d/ (dav2d, an
independent AV2 decoder) and acct/ (AVM v1.0.0's `inspect` tool, which counts the symbols each
decoding function reads). A folder holding a file UNAVAILABLE stands for a build that did not succeed.

For every planned stream: render the content, encode it with avmenc, keep its OBUs except metadata
and padding ones, insert the planned padding OBUs, then decode the stream with every build.
A stream is usable when g decodes it, g and g0 agree byte for byte, its output splits into frames of
the sizes g reports, at least half of every frame's 64x64 regions are informative (a region is not
when each of its planes is constant, or when it equals the same region of the previous output frame),
and g's output agrees with m's or with d's. A usable stream on which g and d disagree is kept with
weight 0. Streams are taken in plan order until each family and rung has its count (TARGETS).

OUT receives gold.json (for every kept stream: its family, weight, bit depth, whether it is
monochrome, the SHA-256 of every informative region of every output frame, and the header report of
its OBUs), meta.json (counts, agreement rates and per-stream details) and streams/sNNN.obu.
The run fails if any family keeps fewer than half its count of weighted streams, or if fewer than
80% of the kept streams have a header report that passes the cross-checks.
"""

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

TARGETS = {
    "F1": {"lossless": 8, "dcdir": 8, "full": 44},
    "F2": {"inter": 50},
    "F3": {"inter": 70},
    "F4": {"mixed": 60},
}
DROP = {8, 9, 25}  # metadata (short and group) and padding OBUs
TILE_GROUPS = {4, 5, 6, 7, 10, 21}
REGION = 64
ENCODE_SECONDS = 3600
DECODE_SECONDS = 600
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
    t0 = time.time()
    try:
        r = subprocess.run(
            cmd, capture_output=True, timeout=timeout, cwd=cwd, check=False
        )
        return r.returncode, r.stdout, r.stderr, time.time() - t0
    except subprocess.TimeoutExpired:
        return -9, b"", b"timeout", time.time() - t0


def leb128(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def split_obus(data):
    out, i = [], 0
    while i < len(data):
        size = shift = 0
        while True:
            b = data[i]
            i += 1
            size |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if i + size > len(data):
            raise ValueError("truncated OBU")
        out.append(data[i : i + size])
        i += size
    return out


def padding_obu(n, seed):
    rng = random.Random(seed)
    body = bytes(rng.randint(1, 255) for _ in range(max(0, n - 1))) + (
        b"\x80" if n else b""
    )
    return bytes([25 << 2]) + body


def rewrite(raw, padding, seed):
    obus = [o for o in split_obus(raw) if (o[0] >> 2) & 31 not in DROP]
    after = {}
    for k, n in padding:
        after.setdefault(k, []).append(n)
    out, tg = [], 0
    for o in obus:
        out.append(o)
        if (o[0] >> 2) & 31 in TILE_GROUPS:
            tg += 1
            for j, n in enumerate(after.get(tg, [])):
                out.append(padding_obu(n, seed * 31 + tg * 7 + j))
    types = {}
    for o in out:
        t = (o[0] >> 2) & 31
        types[t] = types.get(t, 0) + 1
    return b"".join(leb128(len(o)) + o for o in out), types


class Builds:
    def __init__(self, bindir):
        self.bin = bindir
        self.have = {
            b: not os.path.exists(os.path.join(bindir, b, "UNAVAILABLE"))
            for b in ("g", "g0", "m", "d", "acct")
        }
        for need in ("g", "g0", "d"):
            if not self.have[need]:
                raise SystemExit(f"the {need} build is missing")
        h = subprocess.run(
            [self.path("g", "avmenc"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.flags = set(re.findall(r"--([a-z0-9-]+)", h.stdout + h.stderr))

    def path(self, build, tool):
        return os.path.join(self.bin, build, tool)


def encode_command(b, s, y4m, out):
    cmd = [
        b.path("g", "avmenc"),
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
    return {
        "rc": rc,
        "sec": round(dt, 3),
        "sha": sha(data) if data is not None else None,
        "err": err.decode("utf-8", "replace")[-300:],
    }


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
    return [(w, h) for _, w, h in sorted(sizes)]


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


def config_errors(s, objs):
    seq = [o for o in objs if o["obu_type"] == 1]
    if not seq:
        return ["no sequence header"]
    f = {}
    for name, v in seq[0]["syntax"]:
        f.setdefault(name, v)
    errs = []
    if f.get("bit_depth_idc") != (0 if s["bitdepth"] == 10 else 1):
        errs.append("bit_depth_idc {}".format(f.get("bit_depth_idc")))
    if f.get("chroma_format_idc") != (1 if s["mono"] else 0):
        errs.append("chroma_format_idc {}".format(f.get("chroma_format_idc")))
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
    return errs


def one(ctx, s):
    try:
        return make_and_decode(ctx, s)
    except Exception as e:  # noqa: BLE001 - a stream that breaks a step is dropped, with the reason kept
        return {
            "id": s["id"],
            "drop": f"error: {type(e).__name__}: {str(e)[:200]}",
        }


def make_and_decode(ctx, s):
    b, hdr, funcs, tables, private, work = ctx
    res = {"id": s["id"], "family": s["family"], "rung": s["rung"]}
    tmp = tempfile.mkdtemp(prefix=s["id"] + "-", dir=work)
    try:
        y4m = os.path.join(tmp, "in.y4m")
        rc, _, err, _ = run(
            [
                os.path.join(private, "content"),
                y4m,
                s["class"],
                s["motion"],
                str(s["w"]),
                str(s["h"]),
                str(s["frames"]),
                str(s["bitdepth"]),
                str(s["content_seed"]),
            ],
            600,
        )
        if rc != 0:
            res["drop"] = "content: " + err.decode("utf-8", "replace")[-200:]
            return res
        raw = os.path.join(tmp, "raw.obu")
        cmd, res["refused"] = encode_command(b, s, y4m, raw)
        rc, _, err, dt = run(cmd, ENCODE_SECONDS)
        res["encode_sec"] = round(dt, 1)
        if rc != 0 or not os.path.exists(raw):
            res["drop"] = "encode: " + err.decode("utf-8", "replace")[-200:]
            return res
        with open(raw, "rb") as f:
            stream_bytes, res["obu_types"] = rewrite(
                f.read(), s["padding"], s["content_seed"]
            )
        stream = os.path.join(tmp, "stream.obu")
        with open(stream, "wb") as f:
            f.write(stream_bytes)
        res["stream"] = stream_bytes
        g, gdata = avm_decode(b, "g", stream, tmp)
        res["G"] = g
        if gdata is None:
            res["drop"] = "g does not decode it"
            return res
        res["G0"] = avm_decode(b, "g0", stream, tmp)[0]
        res["M"] = avm_decode(b, "m", stream, tmp)[0] if b.have["m"] else None
        res["D"] = dav2d_decode(b, stream, tmp)
        res["deterministic"] = res["G0"]["sha"] == g["sha"]
        res["G_eq_M"] = bool(res["M"]) and res["M"]["sha"] == g["sha"]
        res["G_eq_D"] = res["D"]["sha"] == g["sha"]
        sizes = frame_sizes(b, stream, tmp)
        frames, used = regions(gdata, sizes, s["bitdepth"], s["mono"])
        res["layout_ok"] = bool(sizes) and used == len(gdata)
        res["frames"] = frames
        try:
            objs = hdr.parse_stream(stream_bytes, funcs, tables)
            errs = config_errors(s, objs)
            res["headers"] = None if errs else objs
            res["headers_note"] = "; ".join(errs)
        except Exception as e:  # noqa: BLE001 - any failure leaves the stream without a report
            res["headers"] = None
            res["headers_note"] = f"{type(e).__name__}: {str(e)[:200]}"
        res["tools_exercised"] = inspect_tools(b, stream, s["tools_on"])
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def usable(res):
    if res.get("drop"):
        return res["drop"].split(":")[0]
    if not res["deterministic"]:
        return "g and g0 differ"
    if not (res["G_eq_M"] or res["G_eq_D"]):
        return "g agrees with neither m nor d"
    if not res["layout_ok"]:
        return "output does not split into the reported frames"
    if any(
        sum(r["why"] is None for r in f["regions"]) * 2 < len(f["regions"])
        for f in res["frames"]
    ):
        return "a frame has under half its regions informative"
    return None


def main():
    private, bindir, out = sys.argv[1:4]
    b = Builds(bindir)
    sys.path.insert(0, os.path.join(private, "hdr"))
    import hdr  # the reader ships with the private set

    funcs = hdr.load_functions(os.path.join(private, "hdr", "spec-sdl"))
    with open(os.path.join(private, "hdr", "spec-sdl", "tables.json")) as f:
        tables = json.load(f)
    with open(os.path.join(private, "plan.json")) as f:
        plan = json.load(f)["streams"]
    work = tempfile.mkdtemp(prefix="record-")
    workers = max(1, min(8, os.cpu_count() or 1))
    t0 = time.time()
    with ThreadPoolExecutor(workers) as pool:
        results = list(
            pool.map(lambda s: one((b, hdr, funcs, tables, private, work), s), plan)
        )
    meta = {
        "builds": b.have,
        "workers": workers,
        "seconds": round(time.time() - t0),
        "families": {},
        "streams": [],
    }
    counts, kept = {}, []
    for s, res in zip(plan, results):
        fam = meta["families"].setdefault(
            s["family"],
            {
                "pool": 0,
                "decoded": 0,
                "deterministic": 0,
                "valid": 0,
                "G_eq_M": 0,
                "G_eq_D": 0,
                "usable": 0,
                "kept": 0,
                "zero_weight": 0,
                "with_headers": 0,
                "dropped": {},
            },
        )
        fam["pool"] += 1
        why = usable(res)
        if not res.get("drop"):
            fam["decoded"] += 1
            fam["deterministic"] += int(res["deterministic"])
            fam["valid"] += int(
                res["deterministic"] and (res["G_eq_M"] or res["G_eq_D"])
            )
            fam["G_eq_M"] += int(res["G_eq_M"])
            fam["G_eq_D"] += int(res["G_eq_D"])
        row = {
            "id": s["id"],
            "drop": why,
            "refused": res.get("refused"),
            "obu_types": res.get("obu_types"),
            "encode_sec": res.get("encode_sec"),
            "tools_on": s["tools_on"],
            "tools_exercised": res.get("tools_exercised"),
            "headers_note": res.get("headers_note"),
        }
        for k in ("G", "G0", "M", "D"):
            if res.get(k):
                row[k + "_sec"] = res[k]["sec"]
        meta["streams"].append(row)
        if why:
            fam["dropped"][why] = fam["dropped"].get(why, 0) + 1
            continue
        fam["usable"] += 1
        key = (s["family"], s["rung"])
        if counts.get(key, 0) >= TARGETS[s["family"]][s["rung"]]:
            continue
        counts[key] = counts.get(key, 0) + 1
        weight = s["weight"] if res["G_eq_D"] else 0
        fam["kept"] += 1
        fam["zero_weight"] += int(weight == 0)
        fam["with_headers"] += int(res["headers"] is not None)
        row["kept"] = True
        row["weight"] = weight
        kept.append((s, res, weight, row))
    os.makedirs(os.path.join(out, "streams"), exist_ok=True)
    gold = []
    for n, (s, res, weight, row) in enumerate(kept, 1):
        name = f"s{n:03d}"
        with open(os.path.join(out, "streams", name + ".obu"), "wb") as f:
            f.write(res["stream"])
        gold.append(
            {
                "name": name,
                "family": s["family"],
                "weight": weight,
                "bitdepth": s["bitdepth"],
                "mono": s["mono"],
                "headers": res["headers"],
                "frames": [
                    {
                        "w": fr["w"],
                        "h": fr["h"],
                        "regions": [
                            r["rect"] + [r["sha256"]]
                            for r in fr["regions"]
                            if r["why"] is None
                        ],
                    }
                    for fr in res["frames"]
                ],
            }
        )
        row["name"] = name
    total_dec = sum(f["decoded"] for f in meta["families"].values())
    total_val = sum(f["valid"] for f in meta["families"].values())
    meta["valid_share"] = round(total_val / max(1, total_dec), 3)
    problems = []
    for fam, f in sorted(meta["families"].items()):
        f["valid_share"] = round(f["valid"] / max(1, f["decoded"]), 3)
        f["zero_weight_share"] = round(f["zero_weight"] / max(1, f["kept"]), 3)
        weighted = f["kept"] - f["zero_weight"]
        if weighted * 2 < sum(TARGETS[fam].values()):
            problems.append(
                f"{fam} keeps {weighted} weighted streams of {sum(TARGETS[fam].values())}"
            )
    with_headers = sum(f["with_headers"] for f in meta["families"].values())
    if with_headers < 0.8 * len(kept):
        problems.append(
            f"only {with_headers} of {len(kept)} kept streams have a header report"
        )
    # the decoders agree well enough when at least 90% of the decoded streams (80% in every family) are
    # valid and at most 20% of a family's kept streams carry weight 0
    meta["agreement"] = (
        "within limits"
        if meta["valid_share"] >= 0.9
        and all(
            f["valid_share"] >= 0.8 and f["zero_weight_share"] <= 0.2
            for f in meta["families"].values()
        )
        else "below limits"
    )
    meta["targets_met"] = {"{}/{}".format(*k): v for k, v in sorted(counts.items())}
    meta["problems"] = problems
    with open(os.path.join(out, "gold.json"), "w") as f:
        json.dump({"streams": gold}, f, separators=(",", ":"))
    with open(os.path.join(out, "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    shutil.rmtree(work, ignore_errors=True)
    print(
        json.dumps(
            {
                k: meta[k]
                for k in (
                    "seconds",
                    "builds",
                    "valid_share",
                    "agreement",
                    "targets_met",
                    "problems",
                )
            },
            indent=1,
        )
    )
    for fam, f in sorted(meta["families"].items()):
        print(fam, json.dumps(f))
    if problems:
        raise SystemExit("; ".join(problems))


if __name__ == "__main__":
    main()
