"""The reward: six families, fixed weights, fixed denominators.

F1 intra, F2 core inter, F3 the newer inter tools, F4 filters and output, and F5 stream structure (intra
and core inter streams whose OBU layer carries padding OBUs anywhere, OBU extension headers, OBUs of the
reserved types, metadata OBUs and sizes coded in more bytes than needed) score decoded samples. A
stream's score is the mean, over its expected output frames, of the share of the frame's informative
64x64 regions (luma with its co-located chroma) whose bytes all equal the expected ones. A missing or
short frame matches nothing. A family's score is the weighted mean of its streams' scores (weights 1 or
2; streams of weight 0 do not count).

F0 scores the header report: a stream's score is the share of its OBUs with a non-empty `syntax` list
whose report line equals the expected object exactly (the five header fields as integers, and the
syntax pairs in order); F0 is the mean over the streams that have an expected report.

reward = sum of WEIGHTS[family] * family score.
"""

import hashlib
import json

WEIGHTS = {"F0": 0.05, "F1": 0.18, "F2": 0.18, "F3": 0.27, "F4": 0.22, "F5": 0.10}
HEADER_KEYS = (
    "obu_header_extension_flag",
    "obu_type",
    "obu_tlayer_id",
    "obu_mlayer_id",
    "obu_xlayer_id",
)


def frame_bytes(w, h, bitdepth, mono):
    bps = 2 if bitdepth > 8 else 1
    luma = w * h * bps
    return luma if mono else luma + 2 * ((w + 1) // 2) * ((h + 1) // 2) * bps


def region_bytes(frame, w, h, bitdepth, mono, x0, y0, rw, rh):
    bps = 2 if bitdepth > 8 else 1
    parts = [
        b"".join(
            frame[(r * w + x0) * bps : (r * w + x0 + rw) * bps]
            for r in range(y0, y0 + rh)
        )
    ]
    if not mono:
        cw, ch = (w + 1) // 2, (h + 1) // 2
        cx0, cy0, cx1, cy1 = x0 // 2, y0 // 2, (x0 + rw + 1) // 2, (y0 + rh + 1) // 2
        for k in (0, 1):
            base = w * h * bps + k * cw * ch * bps
            parts.append(
                b"".join(
                    frame[base + (r * cw + cx0) * bps : base + (r * cw + cx1) * bps]
                    for r in range(cy0, cy1)
                )
            )
    return b"".join(parts)


def pixel_score(stream, yuv):
    """Mean over the expected frames of the matched share of informative regions, and the matched counts."""
    off, shares, matched = 0, [], []
    for fr in stream["frames"]:
        w, h = fr["w"], fr["h"]
        size = frame_bytes(w, h, stream["bitdepth"], stream["mono"])
        frame = yuv[off : off + size]
        off += size
        hit = 0
        if len(frame) == size:
            for x0, y0, rw, rh, digest in fr["regions"]:
                data = region_bytes(
                    frame, w, h, stream["bitdepth"], stream["mono"], x0, y0, rw, rh
                )
                hit += hashlib.sha256(data).hexdigest() == digest
        shares.append(hit / len(fr["regions"]))
        matched.append(hit)
    return sum(shares) / len(shares), matched


def same_object(line, want):
    try:
        got = json.loads(line)
    except ValueError:
        return False
    if not isinstance(got, dict) or set(got) != set(HEADER_KEYS) | {"syntax"}:
        return False
    for k in HEADER_KEYS:
        if type(got[k]) is not int or got[k] != want[k]:
            return False
    syn = got["syntax"]
    if not isinstance(syn, list) or len(syn) != len(want["syntax"]):
        return False
    for pair, (name, value) in zip(syn, want["syntax"]):
        if not isinstance(pair, list) or len(pair) != 2 or pair[0] != name:
            return False
        if type(pair[1]) is not int or pair[1] != value:
            return False
    return True


def header_score(stream, report):
    """Share of the OBUs with a non-empty syntax list whose line matches; None if there are none."""
    lines = report.decode("utf-8", "replace").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    scored = [j for j, o in enumerate(stream["headers"]) if o["syntax"]]
    if not scored:
        return None
    hit = sum(
        1
        for j in scored
        if j < len(lines) and same_object(lines[j], stream["headers"][j])
    )
    return hit / len(scored)


def empty():
    return {f: 0.0 for f in WEIGHTS}


def score(gold, outputs):
    """(reward, family scores, per-stream summary) for the streams of gold.json and the runs' outputs."""
    sums = {f: [0.0, 0.0] for f in WEIGHTS}
    per_stream = []
    for stream, out in zip(gold, outputs):
        row = {
            "name": stream["name"],
            "family": stream["family"],
            "weight": stream["weight"],
        }
        if stream["weight"] > 0:
            s, matched = pixel_score(stream, out.get("yuv", b""))
            sums[stream["family"]][0] += stream["weight"] * s
            sums[stream["family"]][1] += stream["weight"]
            row["pixels"] = round(s, 6)
            row["regions_matched"] = matched
            row["decode"] = out.get("decode")
        if stream["headers"] is not None:
            h = header_score(stream, out.get("report", b""))
            if h is not None:
                sums["F0"][0] += h
                sums["F0"][1] += 1
                row["headers"] = round(h, 6)
                row["report"] = out.get("headers")
        per_stream.append(row)
    scores = {f: (num / den if den else 0.0) for f, (num, den) in sums.items()}
    total = sum(WEIGHTS[f] * scores[f] for f in WEIGHTS)
    return total, {f: round(v, 6) for f, v in scores.items()}, per_stream
