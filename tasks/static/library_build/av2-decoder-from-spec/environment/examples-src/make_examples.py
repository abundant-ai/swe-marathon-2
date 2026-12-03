"""Make the example streams and the MD5s of their decoded frames.

usage: python3 -I make_examples.py AVMENC AVMDEC PATTERNS OUT_DIR

For each example: render the pattern (PATTERNS, from patterns.c), encode it with AVMENC, keep the stream's
OBUs except metadata and padding ones, add the padding OBUs listed below, decode the result with AVMDEC, and
write OUT_DIR/NAME.obu and OUT_DIR/NAME.md5.json. The JSON holds the bit depth, whether the stream is
monochrome, and for every output frame its size, the MD5 of each plane, and the MD5 of each plane of every
64x64 luma block (with its co-located 32x32 chroma blocks; blocks at the right and bottom edges are cut to
the frame).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

EXAMPLES = [
    {
        "name": "ex1",
        "pattern": "bars",
        "motion": "static",
        "w": 176,
        "h": 144,
        "frames": 1,
        "bitdepth": 8,
        "mono": False,
        "args": [
            "--kf-max-dist=0",
            "--lag-in-frames=0",
            "--tile-width=1",
            "--tile-height=1",
        ],
    },
    {
        "name": "ex2",
        "pattern": "zone",
        "motion": "static",
        "w": 128,
        "h": 96,
        "frames": 2,
        "bitdepth": 10,
        "mono": False,
        "args": [
            "--kf-max-dist=0",
            "--lag-in-frames=0",
            "--tile-width=2",
            "--tile-height=1",
        ],
    },
    {
        "name": "ex3",
        "pattern": "bars",
        "motion": "pan",
        "w": 192,
        "h": 128,
        "frames": 5,
        "bitdepth": 8,
        "mono": False,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=0",
            "--tile-width=1",
            "--tile-height=1",
        ],
        "padding": [[3, 17]],
    },
    {
        "name": "ex4",
        "pattern": "zone",
        "motion": "zoom",
        "w": 160,
        "h": 96,
        "frames": 4,
        "bitdepth": 10,
        "mono": False,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=3",
            "--tile-width=2",
            "--tile-height=2",
        ],
    },
    {
        "name": "ex5",
        "pattern": "bars",
        "motion": "slow",
        "w": 208,
        "h": 120,
        "frames": 6,
        "bitdepth": 8,
        "mono": False,
        "sb": 128,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=5",
            "--tile-width=1",
            "--tile-height=1",
        ],
    },
    {
        "name": "ex6",
        "pattern": "zone",
        "motion": "rot",
        "w": 144,
        "h": 112,
        "frames": 3,
        "bitdepth": 10,
        "mono": False,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=0",
            "--tile-width=1",
            "--tile-height=1",
        ],
        "padding": [[1, 0], [2, 40]],
    },
    {
        "name": "ex7",
        "pattern": "bars",
        "motion": "static",
        "w": 96,
        "h": 64,
        "frames": 3,
        "bitdepth": 10,
        "mono": False,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=2",
            "--film-grain-test=1",
            "--tile-width=1",
            "--tile-height=1",
        ],
    },
    {
        "name": "ex8",
        "pattern": "zone",
        "motion": "pan",
        "w": 128,
        "h": 128,
        "frames": 4,
        "bitdepth": 8,
        "mono": True,
        "args": [
            "--kf-max-dist=30",
            "--lag-in-frames=0",
            "--tile-width=2",
            "--tile-height=2",
        ],
    },
]
DROP = {8, 9, 25}  # metadata (short and group) and padding OBUs
TILE_GROUPS = {4, 5, 6, 7, 10, 21}
BLOCK = 64


def leb128(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def split_obus(data):
    """[(header and payload bytes)] of a stream of size-prefixed OBUs."""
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


def padding_obu(n):
    """A padding OBU whose payload is n bytes: n - 1 padding bytes and the trailing-bits byte."""
    body = bytes((37 * k + 11) % 255 + 1 for k in range(max(0, n - 1))) + (
        b"\x80" if n else b""
    )
    return bytes([25 << 2]) + body


def rewrite(raw, padding):
    """Drop metadata and padding OBUs, then put a padding OBU of each (k, n) after the k-th tile group."""
    obus = [o for o in split_obus(raw) if (o[0] >> 2) & 31 not in DROP]
    after = {}
    for k, n in padding:
        after.setdefault(k, []).append(n)
    out, tg = [], 0
    for o in obus:
        out.append(o)
        if (o[0] >> 2) & 31 in TILE_GROUPS:
            tg += 1
            for n in after.get(tg, []):
                out.append(padding_obu(n))
    return b"".join(leb128(len(o)) + o for o in out)


def frame_sizes(avmdec, stream, tmp):
    d = tempfile.mkdtemp(dir=tmp)
    subprocess.run(
        [avmdec, "--rawvideo", "-o", os.path.join(d, "f%6-%wx%h.yuv"), stream],
        check=True,
        capture_output=True,
    )
    sizes = []
    for fn in os.listdir(d):
        m = re.match(r"f(\d+)-(\d+)x(\d+)\.yuv$", fn)
        if m:
            sizes.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return [(w, h) for _, w, h in sorted(sizes)]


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


def block_md5(pl, w, bps, x0, y0, bw, bh):
    res = [
        hashlib.md5(
            b"".join(
                pl[0][(r * w + x0) * bps : (r * w + x0 + bw) * bps]
                for r in range(y0, y0 + bh)
            )
        ).hexdigest()
    ]
    cw = (w + 1) // 2
    cx0, cy0, cx1, cy1 = x0 // 2, y0 // 2, (x0 + bw + 1) // 2, (y0 + bh + 1) // 2
    for p in pl[1:]:
        res.append(
            hashlib.md5(
                b"".join(
                    p[(r * cw + cx0) * bps : (r * cw + cx1) * bps]
                    for r in range(cy0, cy1)
                )
            ).hexdigest()
        )
    return res


def describe(data, sizes, bd, mono):
    bps = 2 if bd > 8 else 1
    frames, off = [], 0
    for w, h in sizes:
        pl, off = planes(data, off, w, h, bd, mono)
        blocks = [
            {
                "x": x0,
                "y": y0,
                "w": min(BLOCK, w - x0),
                "h": min(BLOCK, h - y0),
                "md5": block_md5(
                    pl, w, bps, x0, y0, min(BLOCK, w - x0), min(BLOCK, h - y0)
                ),
            }
            for y0 in range(0, h, BLOCK)
            for x0 in range(0, w, BLOCK)
        ]
        frames.append(
            {
                "w": w,
                "h": h,
                "md5": [hashlib.md5(p).hexdigest() for p in pl],
                "blocks": blocks,
            }
        )
    if off != len(data):
        raise SystemExit(
            f"decoded size {len(data)} does not match the frame sizes ({off})"
        )
    return frames


def main():
    avmenc, avmdec, patterns, out = sys.argv[1:5]
    os.makedirs(out, exist_ok=True)
    tmp = tempfile.mkdtemp()
    for ex in EXAMPLES:
        y4m = os.path.join(tmp, ex["name"] + ".y4m")
        subprocess.run(
            [
                patterns,
                y4m,
                ex["pattern"],
                ex["motion"],
                str(ex["w"]),
                str(ex["h"]),
                str(ex["frames"]),
                str(ex["bitdepth"]),
            ],
            check=True,
        )
        raw = os.path.join(tmp, ex["name"] + ".raw.obu")
        cmd = [
            avmenc,
            y4m,
            "-o",
            raw,
            "--obu",
            "--debug",
            "--threads=1",
            f"--limit={ex['frames']}",
            "--cpu-used=5",
            "--end-usage=q",
            "--qp=120",
            f"--sb-size={ex.get('sb', 64)}",
            "--disable-warning-prompt",
            "--quiet",
        ]
        if ex["bitdepth"] == 10:
            cmd += ["--bit-depth=10", "--input-bit-depth=10"]
        if ex["mono"]:
            cmd.append("--monochrome")
        subprocess.run(cmd + ex["args"], check=True, capture_output=True)
        with open(raw, "rb") as f:
            stream = rewrite(f.read(), ex.get("padding", []))
        path = os.path.join(out, ex["name"] + ".obu")
        with open(path, "wb") as f:
            f.write(stream)
        yuv = os.path.join(tmp, ex["name"] + ".yuv")
        subprocess.run(
            [avmdec, "--rawvideo", "-o", yuv, path], check=True, capture_output=True
        )
        with open(yuv, "rb") as f:
            data = f.read()
        frames = describe(
            data, frame_sizes(avmdec, path, tmp), ex["bitdepth"], ex["mono"]
        )
        with open(os.path.join(out, ex["name"] + ".md5.json"), "w") as f:
            json.dump(
                {"bitdepth": ex["bitdepth"], "mono": ex["mono"], "frames": frames},
                f,
                indent=1,
            )
        print(ex["name"], len(stream), "bytes,", len(frames), "frames")


if __name__ == "__main__":
    main()
