"""Compare a decoder's output on the example streams with their recorded MD5s.

usage: python3 examples/check.py [-v] [AV2DEC]

For every examples/NAME.obu it runs `AV2DEC NAME.obu OUT` (20 seconds at most) and compares OUT with
NAME.md5.json: the size and the MD5 of each plane of every output frame, and the MD5 of each plane of
every 64x64 luma block with its co-located 32x32 chroma blocks (cut at the frame's right and bottom
edges). It lists the frames, planes and blocks that differ; -v lists every differing block.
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


def run_decoder(dec, name):
    """The decoder's output for one example, and a note on how the run ended."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.yuv")
        try:
            r = subprocess.run(
                [dec, os.path.join(HERE, name + ".obu"), out],
                capture_output=True,
                timeout=20,
                check=False,
            )
            note = "" if r.returncode == 0 else f"exit status {r.returncode}"
        except subprocess.TimeoutExpired:
            note = "stopped after 20 s"
        if not os.path.exists(out):
            return b"", note
        with open(out, "rb") as f:
            return f.read(), note


def check(dec, name, verbose):
    with open(os.path.join(HERE, name + ".md5.json")) as f:
        ref = json.load(f)
    bd, mono = ref["bitdepth"], ref["mono"]
    bps = 2 if bd > 8 else 1
    data, note = run_decoder(dec, name)
    frames_ok = blocks_ok = blocks = 0
    lines = []
    off = 0
    for i, fr in enumerate(ref["frames"]):
        w, h = fr["w"], fr["h"]
        pl, off = planes(data, off, w, h, bd, mono)
        blocks += len(fr["blocks"])
        if off > len(data):
            lines.append(f"  frame {i} ({w}x{h}): missing or short")
            continue
        got = [hashlib.md5(p).hexdigest() for p in pl]
        if got == fr["md5"]:
            frames_ok += 1
            blocks_ok += len(fr["blocks"])
            continue
        bad_planes = ",".join(
            "YUV"[k] for k in range(len(got)) if got[k] != fr["md5"][k]
        )
        bad = [b for b in fr["blocks"] if block_md5(pl, w, bps, b) != b["md5"]]
        blocks_ok += len(fr["blocks"]) - len(bad)
        first = f"first at ({bad[0]['x']},{bad[0]['y']})" if bad else ""
        lines.append(
            f"  frame {i} ({w}x{h}): planes {bad_planes} differ; "
            f"{len(bad)} of {len(fr['blocks'])} blocks differ {first}"
        )
        if verbose:
            lines += [f"    block ({b['x']},{b['y']}) {b['w']}x{b['h']}" for b in bad]
    if off < len(data):
        lines.append(f"  {len(data) - off} bytes after the last expected frame")
    ended = f" ({note})" if note else ""
    print(
        f"{name}: {frames_ok} of {len(ref['frames'])} frames, {blocks_ok} of {blocks} blocks match{ended}"
    )
    for line in lines:
        print(line)
    return frames_ok, len(ref["frames"]), blocks_ok, blocks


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
        tot = [a + b for a, b in zip(tot, check(dec, name, verbose))]
    print(f"all: {tot[0]} of {tot[1]} frames, {tot[2]} of {tot[3]} blocks match")


if __name__ == "__main__":
    main()
