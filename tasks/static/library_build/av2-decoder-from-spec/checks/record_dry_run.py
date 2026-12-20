"""Dry run of the recording job (tests/record/record.py) end to end, with stand-in tools.

usage: python3 -I checks/record_dry_run.py

No codec is involved. A stand-in encoder writes a small size-prefixed OBU stream whose sequence header
carries the encoder settings as JSON; stand-in decoders (g, g0, gc, m, d, the reference solution) read
the sequence header and count the tile groups, ignore every other OBU, and write frames of a formula;
a stand-in header reader prints the report the cross-checks expect. Small targets replace the real
counts. Two runs: a clean plan, which must pass every gate and write the outputs; and a plan with a
stream whose gc build differs (dropped and replaced in plan order) and one whose m build differs (kept
at weight 0, in the ledger), which must fail the weight-0 gate.
"""

import importlib
import json
import os
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "record"))

# Loaded once the path above is set: tests/record/record.py.
record = importlib.import_module("record")

FAILS = []

ENCODER = r"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if "--help" in args:
    print(" ".join("--" + f for f in FLAGS))
    sys.exit(0)
y4m, out = args[0], args[args.index("-o") + 1]
head = open(y4m, "rb").readline().split()
w, h = int(head[1][1:]), int(head[2][1:])
opts = dict(a[2:].split("=", 1) for a in args if a.startswith("--") and "=" in a)
seq = {"w": w, "h": h, "bd": int(opts.get("bit-depth", 8)), "mono": "--monochrome" in args,
       "sb": int(opts["sb-size"]), "frames": int(opts["limit"])}
seq.update({k.replace("-", "_"): int(v) for k, v in opts.items() if k.startswith("enable-")})
def size(n):
    out = bytearray()
    while True:
        out.append((n & 127) | (128 if n >> 7 else 0))
        n >>= 7
        if not n:
            return bytes(out)
obus = [bytes([2 << 2]), bytes([1 << 2]) + json.dumps(seq).encode(), bytes([8 << 2, 1, 128]),
        bytes([25 << 2]) + bytes(3)]
for i in range(seq["frames"]):
    obus.append(bytes([(4 if i == 0 else 7) << 2]) + i.to_bytes(4, "big") + bytes(range(60)))
open(out, "wb").write(b"".join(size(len(o)) + o for o in obus))
"""

DECODER = r"""#!/usr/bin/env python3
import json, os, sys
ROLE = os.path.basename(os.path.dirname(os.path.abspath(__file__)))
def obus(data):
    i = 0
    while i < len(data):
        n = s = 0
        while True:
            b = data[i]; i += 1; n |= (b & 127) << s; s += 7
            if not b & 128:
                break
        yield data[i:i + n]; i += n
def decode(path):
    seq, frames = None, 0
    for o in obus(open(path, "rb").read()):
        t = (o[0] >> 2) & 31
        body = o[2:] if o[0] >> 7 else o[1:]
        if t == 1:
            seq = json.loads(body)
        elif t in (4, 5, 6, 7, 10, 21):
            frames += 1
    return seq, frames
def frame(seq, i):
    w, h, bd = seq["w"], seq["h"], seq["bd"]
    top = (1 << bd) - 1
    c = ((w + 1) // 2, (h + 1) // 2)
    planes = [(w, h)] if seq["mono"] else [(w, h), c, c]
    out = bytearray()
    for p, (pw, ph) in enumerate(planes):
        for y in range(ph):
            for x in range(pw):
                v = (x * 3 + y * 5 + i * 7 + p * 11) % top
                if ROLE == "m" and seq.get("enable_drift_test") and i == 1 and p == 0 and (x, y) == (0, 0):
                    v = (v + 1) % top
                if ROLE == "gc" and seq.get("enable_nondet_test") and p == 0 and (x, y) == (1, 1):
                    v = (v + 1) % top
                out += v.to_bytes(2, "little") if bd > 8 else bytes([v])
    return bytes(out)
args = sys.argv[1:]
if ROLE == "d":
    src, out = args[args.index("-i") + 1], args[args.index("-o") + 1]
else:
    out, src = args[args.index("-o") + 1], args[-1]
seq, n = decode(src)
if "%" in out:
    for i in range(n):
        name = out.replace("%6", "%06d" % i).replace("%w", str(seq["w"])).replace("%h", str(seq["h"]))
        open(name, "wb").write(frame(seq, i))
else:
    open(out, "wb").write(b"".join(frame(seq, i) for i in range(n)))
"""

READER = r"""#!/usr/bin/env python3
import json, sys
data = open(sys.argv[1], "rb").read()
i, seq = 0, None
while i < len(data):
    n = s = 0
    while True:
        b = data[i]; i += 1; n |= (b & 127) << s; s += 7
        if not b & 128:
            break
    o = data[i:i + n]; i += n
    ext, t = o[0] >> 7, (o[0] >> 2) & 31
    row = {"obu_header_extension_flag": ext, "obu_type": t, "obu_tlayer_id": o[0] & 3,
           "obu_mlayer_id": o[1] >> 5 if ext else 0,
           "obu_xlayer_id": (o[1] & 31) if ext else (31 if t in (2, 20) else 0), "syntax": []}
    if t == 1:
        seq = json.loads(o[1:])
        row["syntax"] = [["seq_header_id", 0], ["bit_depth_idc", 0 if seq["bd"] == 10 else 1],
                         ["chroma_format_idc", 1 if seq["mono"] else 0],
                         ["max_frame_width_minus_1", seq["w"] - 1], ["max_frame_height_minus_1", seq["h"] - 1],
                         ["use_256x256_superblock", int(seq["sb"] == 256)]]
        if seq["sb"] != 256:
            row["syntax"].append(["use_128x128_superblock", int(seq["sb"] == 128)])
        row["syntax"] += [[k, v] for k, v in seq.items() if k.startswith("enable_")]
    elif t in (4, 5, 6, 7, 10, 21):
        row["syntax"] = [["is_first_tile_group", 1], ["cur_mfh_id", 0], ["seq_header_id_in_frame_header", 0]]
    print(json.dumps(row, separators=(",", ":")))
"""

PICTURE = r"""#!/usr/bin/env python3
import sys
open(sys.argv[1], "wb").write(("YUV4MPEG2 W%s H%s F30:1 C420jpeg\n" % (sys.argv[4], sys.argv[5])).encode())
"""


def expect(name, got, want):
    ok = got == want
    print(f"{name:<64} {'ok' if ok else f'FAIL: got {got!r}, want {want!r}'}")
    if not ok:
        FAILS.append(name)


def tool(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, 0o755)


def kit(tmp):
    flags = sorted(
        set(record.REQUIRED_FLAGS)
        | {
            "lossless",
            "kf-max-dist",
            "lag-in-frames",
            "tile-width",
            "tile-height",
            "film-grain-test",
        }
        | {
            "enable-" + t
            for t in ("cdef", "mrls", "ibp", "tip", "drift-test", "nondet-test")
        }
    )
    bindir = os.path.join(tmp, "bin")
    tool(os.path.join(bindir, "enc", "avmenc"), ENCODER.replace("FLAGS", repr(flags)))
    for role in ("g", "g0", "gc", "m"):
        tool(os.path.join(bindir, role, "avmdec"), DECODER)
    tool(os.path.join(bindir, "d", "dav2d"), DECODER)
    tool(os.path.join(bindir, "patterns", "patterns"), PICTURE)
    os.makedirs(os.path.join(bindir, "acct"))
    open(os.path.join(bindir, "acct", "UNAVAILABLE"), "w").close()
    private = os.path.join(tmp, "private")
    tool(os.path.join(private, "content"), PICTURE)
    tool(os.path.join(private, "hdr", "hdr.py"), READER)
    oracle = os.path.join(tmp, "oracle", "decoder")
    tool(
        os.path.join(oracle, "decoderlib", "avmdec"),
        DECODER.replace(
            "ROLE = os.path.basename(os.path.dirname(os.path.abspath(__file__)))",
            'ROLE = "g"',
        ),
    )
    tool(
        os.path.join(oracle, "bin", "av2dec"),
        f'#!/bin/sh\nif [ "$1" = --headers ]; then exec {sys.executable} -I {private}/hdr/hdr.py "$2"; fi\n'
        f'exec {oracle}/decoderlib/avmdec --rawvideo -o "$2" "$1"\n',
    )
    with open(os.path.join(tmp, "oracle", "oracle-build.json"), "w") as f:
        json.dump({"seconds": 100.0, "cores": 4}, f)
    tool(os.path.join(tmp, "path", "taskset"), '#!/bin/sh\nshift 2\nexec "$@"\n')
    tool(
        os.path.join(tmp, "path", "prlimit"),
        '#!/bin/sh\nwhile [ "$1" != -- ]; do shift; done\nshift\nexec "$@"\n',
    )
    peak = "resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss"
    if (
        sys.platform == "darwin" and peak + ")" in record.PEAK
    ):  # bytes there, KiB on Linux
        record.PEAK = record.PEAK.replace(peak + ")", f"({peak} // 1024))")
    os.environ["PATH"] = (
        os.path.join(tmp, "path") + os.pathsep + os.environ.get("PATH", "")
    )
    return bindir, private, os.path.dirname(oracle) + "/decoder"


TOOLS = {
    "F1": ["mrls", "ibp"],
    "F2": ["skip-mode"],
    "F3": ["tip"],
    "F4": ["cdef", "film-grain"],
    "F5": ["mrls"],
}


def plan(extra=()):
    streams, n = [], 0
    for (fam, rung), target in record.TARGETS.items():
        for k in range(target + 3):
            tools = [] if rung in ("lossless", "dcdir") else TOOLS[fam]
            s = {
                "id": f"{fam}-{rung}-{n:03d}",
                "family": fam,
                "rung": rung,
                "class": "fbm",
                "motion": "pan",
                "w": 130 if k % 2 else 72,
                "h": 70,
                "frames": 1 if fam == "F1" else 3,
                "bitdepth": 10 if k % 2 else 8,
                "mono": k == 1,
                "sb": 128 if k % 2 else 64,
                "qp": 100,
                "cpu": 5,
                "content_seed": n,
                "padding": [[1, 4]] if k == 0 else [],
                "tools_on": tools,
                "args": ["--enable-cdef=0", "--enable-mrls=1"],
                "weight": 2 if fam in ("F3", "F4") else 1,
            }
            if fam == "F5":
                s.update(
                    rewrites=["leb128", "padding", "extension", "reserved", "metadata"],
                    rewrite_seed=n,
                )
            for where, arg in extra:
                if where == (fam, rung, k):
                    s["args"] = s["args"] + [arg]
            streams.append(s)
            n += 1
    return streams


def run_record(tmp, streams):
    bindir, private, oracle = kit(tmp)
    with open(os.path.join(private, "plan.json"), "w") as f:
        json.dump({"streams": streams}, f)
    out = os.path.join(tmp, "out")
    sys.argv = ["record.py", private, bindir, oracle, out]
    try:
        record.main()
        failed = None
    except SystemExit as e:
        failed = str(e)
    with open(os.path.join(out, "private", "meta.json")) as f:
        meta = json.load(f)
    with open(os.path.join(out, "private", "gold.json")) as f:
        gold = json.load(f)["streams"]
    return failed, meta, gold, out


def main():
    record.TARGETS = {
        ("F1", "lossless"): 1,
        ("F1", "dcdir"): 1,
        ("F1", "full"): 2,
        ("F2", "inter"): 2,
        ("F3", "inter"): 2,
        ("F4", "mixed"): 2,
        ("F5", "intra"): 2,
        ("F5", "inter"): 2,
    }
    if not hasattr(os, "sched_getaffinity"):
        os.sched_getaffinity = lambda pid: {0, 1, 2, 3}
    with tempfile.TemporaryDirectory() as tmp:
        failed, meta, gold, out = run_record(tmp, plan())
        expect("clean plan: no problem", (failed, meta["problems"]), (None, []))
        expect("clean plan: gates passed", meta["gates_passed"], True)
        expect("clean plan: kept counts", len(gold), sum(record.TARGETS.values()))
        names = sorted(os.listdir(os.path.join(out, "private", "streams")))
        expect(
            "clean plan: one stream file per kept stream",
            names,
            [s["name"] + ".obu" for s in gold],
        )
        expect(
            "clean plan: every kept stream has a header report",
            all(s["headers"] for s in gold),
            True,
        )
        f5 = [s for s in meta["streams"] if s["id"].startswith("F5") and s["name"]]
        expect(
            "clean plan: F5 rewrites applied, none refused",
            {tuple(s["rewrites"]) for s in f5},
            {("leb128", "padding", "extension", "reserved", "metadata")},
        )
        f5_types = set()
        for s in f5:
            f5_types |= {int(t) for t in s["obu_types"]}
        expect(
            "clean plan: F5 streams carry padding, metadata and reserved OBUs",
            {8, 25} <= f5_types and bool(f5_types & set(record.RESERVED)),
            True,
        )
        expect(
            "clean plan: weights as planned",
            sorted({s["weight"] for s in gold}),
            [1, 2],
        )
        ex = sorted(os.listdir(os.path.join(out, "examples")))
        expect("clean plan: 8 examples, 3 files each", len(ex), 24)
        with open(os.path.join(out, "examples", "ex1.md5.json")) as f:
            ex1 = json.load(f)
        with open(os.path.join(out, "examples", "ex3.md5.json")) as f:
            ex3 = json.load(f)
        expect(
            "clean plan: block MD5s for ex1 only of ex1/ex3",
            ("blocks" in ex1["frames"][0], "blocks" in ex3["frames"][0]),
            (True, False),
        )
        expect(
            "clean plan: reference times recorded",
            meta["reference_max_seconds"] is not None,
            True,
        )
        expect(
            "clean plan: reference memory recorded, under the keep limit",
            0 < (meta["reference_max_resident"] or 0) <= record.KEEP_RESIDENT,
            True,
        )
    with tempfile.TemporaryDirectory() as tmp:
        streams = plan(
            [
                (("F3", "inter", 0), "--enable-nondet-test=1"),
                (("F2", "inter", 1), "--enable-drift-test=1"),
            ]
        )
        failed, meta, gold, out = run_record(tmp, streams)
        rows = {s["id"]: s for s in meta["streams"]}
        nondet = next(s["id"] for s in streams if "--enable-nondet-test=1" in s["args"])
        drift = next(s["id"] for s in streams if "--enable-drift-test=1" in s["args"])
        expect(
            "faults: compiler difference dropped",
            rows[nondet]["why"],
            "g, g0 and gc differ",
        )
        expect(
            "faults: F3 still filled in plan order", meta["targets_met"]["F3/inter"], 2
        )
        weight = {s["name"]: s["weight"] for s in gold}
        expect("faults: drift kept at weight 0", weight.get(rows[drift]["name"]), 0)
        expect(
            "faults: drift in the ledger", [e["id"] for e in meta["ledger"]], [drift]
        )
        expect(
            "faults: ledger names the first difference",
            meta["ledger"][0]["first_difference"],
            {"frame": 1, "plane": "Y", "x": 0, "y": 0},
        )
        expect(
            "faults: weight-0 share gate fails the recording",
            bool(failed) and any("weight-0 share" in p for p in meta["problems"]),
            True,
        )
        expect("faults: nothing marked as passed", meta["gates_passed"], False)
    print(f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
