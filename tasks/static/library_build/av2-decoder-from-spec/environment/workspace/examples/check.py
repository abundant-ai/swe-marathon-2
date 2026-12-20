"""Compare a decoder's output on the example streams with their recorded MD5s and header reports.

usage: python3 examples/check.py [-v] [AV2DEC]

For every examples/NAME.obu it runs `AV2DEC NAME.obu OUT` (20 seconds at most) and compares OUT with
NAME.md5.json: the size and the MD5 of each plane of every output frame and, where the file lists them,
the MD5 of each plane of every 64x64 luma block with its co-located 32x32 chroma blocks (cut at the
frame's right and bottom edges). It then runs `AV2DEC --headers NAME.obu` and compares its lines with
NAME.headers.jsonl (whitespace and key order within a line do not matter). It lists the frames, planes,
blocks and report lines that differ; -v lists every differing block and line.
AV2DEC defaults to decoder/bin/av2dec. Nothing is built here: run `bash decoder/build.sh` first.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def planes(data, off, w, h, bd, mono):
    bps = 2 if bd > 8 else 1
    cw, ch = (w + 1) // 2, (h + 1) // 2
    ysz, csz = w * h * bps, (0 if mono else cw * ch * bps)
    out = [data[off : off + ysz]]
    if not mono:
        out += [
            data[off + ysz : off + ysz + csz],
            data[off + ysz + csz : off + ysz + 2 * csz],
        ]
    return out, off + ysz + 2 * csz


def block_md5(pl, w, bps, b):
    x0, y0, bw, bh = b["x"], b["y"], b["w"], b["h"]
    rows = [
        pl[0][(r * w + x0) * bps : (r * w + x0 + bw) * bps] for r in range(y0, y0 + bh)
    ]
    res = [hashlib.md5(b"".join(rows)).hexdigest()]
    cw = (w + 1) // 2
    cx0, cy0, cx1, cy1 = x0 // 2, y0 // 2, (x0 + bw + 1) // 2, (y0 + bh + 1) // 2
    for p in pl[1:]:
        rows = [p[(r * cw + cx0) * bps : (r * cw + cx1) * bps] for r in range(cy0, cy1)]
        res.append(hashlib.md5(b"".join(rows)).hexdigest())
    return res


def run(argv, out_path=None):
    """(standard output, the file at out_path if given, a note on how the run ended)."""
    try:
        r = subprocess.run(argv, capture_output=True, timeout=20, check=False)
        stdout = r.stdout
        note = "" if r.returncode == 0 else f"exit status {r.returncode}"
    except subprocess.TimeoutExpired:
        stdout, note = b"", "stopped after 20 s"
    data = b""
    if out_path and os.path.exists(out_path):
        with open(out_path, "rb") as f:
            data = f.read()
    return stdout, data, note


def check_frames(dec, name, verbose):
    with open(os.path.join(HERE, name + ".md5.json")) as f:
        ref = json.load(f)
    bd, mono = ref["bitdepth"], ref["mono"]
    bps = 2 if bd > 8 else 1
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.yuv")
        _, data, note = run([dec, os.path.join(HERE, name + ".obu"), out], out)
    frames_ok = 0
    lines = []
    off = 0
    for i, fr in enumerate(ref["frames"]):
        w, h = fr["w"], fr["h"]
        pl, off = planes(data, off, w, h, bd, mono)
        if off > len(data):
            lines.append(f"  frame {i} ({w}x{h}): missing or short")
            continue
        got = [hashlib.md5(p).hexdigest() for p in pl]
        if got == fr["md5"]:
            frames_ok += 1
            continue
        bad_planes = ",".join(
            "YUV"[k] for k in range(len(got)) if got[k] != fr["md5"][k]
        )
        line = f"  frame {i} ({w}x{h}): planes {bad_planes} differ"
        if "blocks" in fr:
            bad = [b for b in fr["blocks"] if block_md5(pl, w, bps, b) != b["md5"]]
            first = f", first at ({bad[0]['x']},{bad[0]['y']})" if bad else ""
            line += f"; {len(bad)} of {len(fr['blocks'])} blocks differ{first}"
            if verbose:
                line += "".join(
                    f"\n    block ({b['x']},{b['y']}) {b['w']}x{b['h']}" for b in bad
                )
        lines.append(line)
    if off < len(data):
        lines.append(f"  {len(data) - off} bytes after the last expected frame")
    ended = f" ({note})" if note else ""
    print(f"{name}: {frames_ok} of {len(ref['frames'])} frames match{ended}")
    for line in lines:
        print(line)
    return frames_ok, len(ref["frames"])


def canon(x):
    """A JSON value with true and false kept apart from 1 and 0."""
    if isinstance(x, bool):
        return ("bool", x)
    if isinstance(x, dict):
        return {k: canon(v) for k, v in x.items()}
    if isinstance(x, list):
        return [canon(v) for v in x]
    return x


def same(line, want):
    try:
        return canon(json.loads(line)) == canon(want)
    except ValueError:
        return False


def check_report(dec, name, verbose):
    with open(os.path.join(HERE, name + ".headers.jsonl")) as f:
        want = [json.loads(line) for line in f if line.strip()]
    stdout, _, note = run([dec, "--headers", os.path.join(HERE, name + ".obu")])
    got = stdout.decode("utf-8", "replace").split("\n")
    while got and not got[-1].strip():
        got.pop()
    bad = [k for k, w in enumerate(want) if k >= len(got) or not same(got[k], w)]
    ended = f" ({note})" if note else ""
    extra = f", {len(got) - len(want)} lines too many" if len(got) > len(want) else ""
    print(
        f"  header report: {len(want) - len(bad)} of {len(want)} lines match{extra}{ended}"
    )
    for k in bad if verbose else bad[:1]:
        print(
            f"    line {k + 1}: expected {json.dumps(want[k], separators=(',', ':'))}"
        )
        print(
            f"    {' ' * len(str(k + 1))}       got {got[k] if k < len(got) else '(nothing)'}"
        )
    return len(want) - len(bad), len(want)


def main():
    verbose = "-v" in sys.argv
    args = [a for a in sys.argv[1:] if a != "-v"]
    dec = (
        os.path.abspath(args[0])
        if args
        else os.path.join(HERE, "..", "decoder", "bin", "av2dec")
    )
    if not os.path.exists(dec):
        sys.exit(f"no decoder at {dec}; run: bash decoder/build.sh")
    names = sorted(f[:-4] for f in os.listdir(HERE) if f.endswith(".obu"))
    tot = [0, 0, 0, 0]
    for name in names:
        frames = check_frames(dec, name, verbose)
        report = check_report(dec, name, verbose)
        tot = [a + b for a, b in zip(tot, frames + report)]
    print(f"all: {tot[0]} of {tot[1]} frames, {tot[2]} of {tot[3]} report lines match")


if __name__ == "__main__":
    main()
