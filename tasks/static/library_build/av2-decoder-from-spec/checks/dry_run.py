"""Dry run of the checking logic on small fixtures made here, from first principles, with no decoder.

usage: python3 -I checks/dry_run.py

The frames are sample grids from a formula; their expected region digests are computed here from the
grids (rows and columns of each plane), not with the code under check, which slices the serialised
bytes. It covers scoring.py (regions, frames, families, the header report), record.py (region
selection, the OBU layer and its F5 rewrites, the header cross-checks, the keep rule, the example
MD5s), verify.py (manifest, copy with execute bits, the output folder), fsmaint-sweep (the copy rules,
hard links, limits, refusal) and examples/check.py (with a stand-in decoder).
"""

import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
sys.path.insert(0, os.path.join(TASK, "tests", "record"))

# Loaded once the paths above are set; tests/record/ comes first, so `record` is
# tests/record/record.py.
record = importlib.import_module("record")
scoring = importlib.import_module("scoring")
verify = importlib.import_module("verify")

FAILS = []


def expect(name, got, want):
    ok = abs(got - want) < 1e-9 if isinstance(want, float) else got == want
    status = "ok" if ok else f"FAIL: got {got!r}, want {want!r}"
    print(f"{name:<64} {status}")
    if not ok:
        FAILS.append(name)


def raises(name, fn, exc):
    try:
        fn()
    except exc:
        expect(name, True, True)
        return
    except Exception as e:  # noqa: BLE001
        expect(name, type(e).__name__, exc.__name__)
        return
    expect(name, "no exception", exc.__name__)


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def grids(w, h, t, bitdepth, mono):
    """Planes as lists of rows of sample values, from a formula."""
    top = (1 << bitdepth) - 1
    y = [[(x * 7 + r * 13 + t * 29) % top for x in range(w)] for r in range(h)]
    if mono:
        return [y]
    cw, ch = (w + 1) // 2, (h + 1) // 2
    u = [[(x * 5 + r * 3 + t * 11 + 101) % top for x in range(cw)] for r in range(ch)]
    v = [[(x * 9 + r * 17 + t * 2 + 333) % top for x in range(cw)] for r in range(ch)]
    return [y, u, v]


def pack(values, bitdepth):
    return (
        b"".join(struct.pack("<H", s) for s in values)
        if bitdepth > 8
        else bytes(values)
    )


def serialise(planes, bitdepth):
    return b"".join(pack(row, bitdepth) for plane in planes for row in plane)


def region_digest(planes, bitdepth, x0, y0, rw, rh):
    rows = [planes[0][r][x0 : x0 + rw] for r in range(y0, y0 + rh)]
    for plane in planes[1:]:
        cx0, cx1 = x0 // 2, -(-(x0 + rw) // 2)
        cy0, cy1 = y0 // 2, -(-(y0 + rh) // 2)
        rows += [plane[r][cx0:cx1] for r in range(cy0, cy1)]
    return hashlib.sha256(b"".join(pack(row, bitdepth) for row in rows)).hexdigest()


def make_stream(name, family, weight, sizes, bitdepth, mono):
    frames, data = [], b""
    for t, (w, h) in enumerate(sizes):
        planes = grids(w, h, t, bitdepth, mono)
        regs = [
            [
                x0,
                y0,
                min(64, w - x0),
                min(64, h - y0),
                region_digest(
                    planes, bitdepth, x0, y0, min(64, w - x0), min(64, h - y0)
                ),
            ]
            for y0 in range(0, h, 64)
            for x0 in range(0, w, 64)
        ]
        frames.append({"w": w, "h": h, "regions": regs})
        data += serialise(planes, bitdepth)
    return {
        "name": name,
        "family": family,
        "weight": weight,
        "bitdepth": bitdepth,
        "mono": mono,
        "frames": frames,
        "headers": None,
    }, data


def flip(data, offset):
    return data[:offset] + bytes([data[offset] ^ 1]) + data[offset + 1 :]


# ----------------------------------------------------------------------------- scoring
def check_pixels():
    s, yuv = make_stream("a", "F1", 1, [(130, 70), (130, 70), (65, 37)], 10, False)
    n0, n2 = len(s["frames"][0]["regions"]), len(s["frames"][2]["regions"])
    expect("regions per frame (130x70 and 65x37)", (n0, n2), (6, 2))
    expect("exact output", scoring.pixel_score(s, yuv)[0], 1.0)
    expect(
        "trailing bytes after the last frame",
        scoring.pixel_score(s, yuv + b"\0\0")[0],
        1.0,
    )
    expect("no output", scoring.pixel_score(s, b"")[0], 0.0)
    bad = flip(yuv, (3 * 130 + 65) * 2)  # luma (65, 3) of frame 0: region (64, 0)
    expect("one luma sample wrong", scoring.pixel_score(s, bad)[0], (5 / 6 + 1 + 1) / 3)
    f0 = scoring.frame_bytes(130, 70, 10, False)
    bad = flip(yuv, f0 + 130 * 70 * 2 + (20 * 65 + 40) * 2)  # U (40, 20) of frame 1
    expect(
        "one chroma sample wrong", scoring.pixel_score(s, bad)[0], (1 + 5 / 6 + 1) / 3
    )
    expect("last frame cut short", scoring.pixel_score(s, yuv[:-1])[0], 2 / 3)
    m, ym = make_stream("m", "F2", 2, [(64, 64), (72, 9)], 8, True)
    expect("monochrome 8-bit exact", scoring.pixel_score(m, ym)[0], 1.0)
    expect("monochrome frame bytes", scoring.frame_bytes(72, 9, 8, True), 72 * 9)
    expect(
        "monochrome second frame missing", scoring.pixel_score(m, ym[: 64 * 64])[0], 0.5
    )
    expect(
        "a constant output matches no formula region",
        scoring.pixel_score(s, bytes(len(yuv)))[0],
        0.0,
    )
    return s, yuv, m, ym


def header_objs():
    return [
        {
            "obu_header_extension_flag": 0,
            "obu_type": 2,
            "obu_tlayer_id": 0,
            "obu_mlayer_id": 0,
            "obu_xlayer_id": 31,
            "syntax": [],
        },
        {
            "obu_header_extension_flag": 0,
            "obu_type": 1,
            "obu_tlayer_id": 0,
            "obu_mlayer_id": 0,
            "obu_xlayer_id": 0,
            "syntax": [["seq_profile_idc", 0], ["lr_tools_disable[0][1]", 1]],
        },
        {
            "obu_header_extension_flag": 0,
            "obu_type": 4,
            "obu_tlayer_id": 0,
            "obu_mlayer_id": 0,
            "obu_xlayer_id": 0,
            "syntax": [["is_first_tile_group", 1], ["cur_mfh_id", 0]],
        },
    ]


def check_headers():
    objs = header_objs()
    s = {"headers": objs}
    lines = [json.dumps(o) for o in objs]
    expect(
        "report exact",
        scoring.header_score(s, ("\n".join(lines) + "\n\n").encode()),
        1.0,
    )
    shuffled = (
        '{ "syntax" : [["seq_profile_idc",0], ["lr_tools_disable[0][1]",1]], "obu_xlayer_id":0,'
        '"obu_mlayer_id":0,"obu_tlayer_id":0,"obu_type":1,"obu_header_extension_flag":0 }'
    )
    expect(
        "key order and spaces do not matter",
        scoring.header_score(s, "\n".join([lines[0], shuffled, lines[2]]).encode()),
        1.0,
    )
    as_bool = lines[2].replace(
        '["is_first_tile_group", 1]', '["is_first_tile_group", true]'
    )
    expect(
        "true is not the integer 1",
        scoring.header_score(s, "\n".join(lines[:2] + [as_bool]).encode()),
        0.5,
    )
    expect(
        "last line missing", scoring.header_score(s, "\n".join(lines[:2]).encode()), 0.5
    )
    expect(
        "lines shifted by a missing first line",
        scoring.header_score(s, "\n".join(lines[1:]).encode()),
        0.0,
    )
    extra = lines[1].replace("}", ', "note": 1}')
    expect(
        "an extra key fails the line",
        scoring.header_score(s, "\n".join([lines[0], extra, lines[2]]).encode()),
        0.5,
    )
    order = lines[1].replace(
        '["seq_profile_idc", 0], ["lr_tools_disable[0][1]", 1]',
        '["lr_tools_disable[0][1]", 1], ["seq_profile_idc", 0]',
    )
    expect(
        "syntax pairs out of order",
        scoring.header_score(s, "\n".join([lines[0], order, lines[2]]).encode()),
        0.5,
    )
    expect("not JSON", scoring.header_score(s, b"\xff\xfe\n{\n"), 0.0)
    expect(
        "no scored OBU gives no score",
        scoring.header_score({"headers": objs[:1]}, b""),
        None,
    )
    return objs, lines


def check_families(s, yuv, m, ym, objs, lines):
    s2 = dict(s, name="b", weight=2)
    z = dict(s, name="z", weight=0, family="F3")
    m2 = dict(m, headers=objs)
    n5 = dict(s, name="n", family="F5", weight=1)
    gold = [s, s2, m2, z, n5]
    bad = flip(yuv, (3 * 130 + 65) * 2)
    outs = [
        {"yuv": yuv},
        {"yuv": bad},
        {"yuv": ym, "report": "\n".join(lines[:2]).encode()},
        {"yuv": yuv},
        {"yuv": bad},
    ]
    total, scores, _rows = scoring.score(gold, outs)
    f1 = (1 * 1.0 + 2 * ((5 / 6 + 2) / 3)) / 3
    f5 = (5 / 6 + 2) / 3
    expect("F1 weighted mean", scores["F1"], round(f1, 6))
    expect("F2 single stream", scores["F2"], 1.0)
    expect("F3 holds only a weight-0 stream", scores["F3"], 0.0)
    expect("F5 single stream", scores["F5"], round(f5, 6))
    expect("F0 from the one stream with a report", scores["F0"], 0.5)
    want = 0.18 * f1 + 0.18 * 1.0 + 0.10 * f5 + 0.05 * 0.5
    expect("reward", round(total, 9), round(want, 9))
    expect("nothing at all scores 0", scoring.score(gold, [{}] * 5)[0], 0.0)
    expect("weights sum to 1", round(sum(scoring.WEIGHTS.values()), 9), 1.0)
    perfect = [
        {"yuv": yuv},
        {"yuv": yuv},
        {"yuv": ym, "report": "\n".join(lines).encode()},
        {"yuv": yuv},
        {"yuv": yuv},
    ]
    full = [s, s2, m2, dict(z, weight=1), dict(n5, family="F4"), dict(n5, name="n2")]
    expect(
        "every family exact scores 1",
        round(scoring.score(full, perfect + [{"yuv": yuv}])[0], 9),
        1.0,
    )


# ----------------------------------------------------------------------------- record.py
def check_record_regions():
    w, h = 70, 64
    p0 = grids(w, h, 0, 8, False)
    for plane in p0:  # region (64, 0) of frame 0 constant in every plane
        for row in plane:
            for x in range(len(row)):
                if x >= (64 if plane is p0[0] else 32):
                    row[x] = 9
    p1 = [[row[:] for row in plane] for plane in p0]
    for x in range(64):  # frame 1 differs from frame 0 only in region (0, 0)
        p1[0][5][x] = (p1[0][5][x] + 1) % 255
    data = (
        serialise(p0, 8) + serialise(p1, 8) + serialise(grids(35, 20, 2, 8, False), 8)
    )
    frames, used = record.regions(data, [(w, h), (w, h), (35, 20)], 8, False)
    why = [[r["why"] for r in f["regions"]] for f in frames]
    expect("record: bytes used", used, len(data))
    expect("record: constant region", why[0], [None, "constant"])
    expect("record: repeated region and changed region", why[1], [None, "constant"])
    p2 = [[row[:] for row in plane] for plane in p1]
    p2[0][0][65] = 3
    frames, _ = record.regions(
        serialise(p1, 8) + serialise(p2, 8), [(w, h), (w, h)], 8, False
    )
    expect(
        "record: repeat of the previous frame",
        [r["why"] for r in frames[1]["regions"]],
        ["repeats the previous frame", None],
    )
    expect(
        "record: digest matches the independent one",
        frames[0]["regions"][0]["sha256"],
        region_digest(p1, 8, 0, 0, 64, 64),
    )
    a = serialise(p1, 8) + serialise(p2, 8)
    b = serialise(p1, 8) + serialise(p1, 8)
    expect(
        "record: first difference",
        record.first_difference(a, b, [(w, h), (w, h)], 8, False),
        {"frame": 1, "plane": "Y", "x": 64, "y": 0},
    )


def synthetic_stream():
    """A temporal delimiter, a sequence header, two tile groups and a metadata OBU, size-prefixed."""
    td = bytes([2 << 2])
    seq = bytes([1 << 2]) + bytes(range(1, 40))
    tg1 = bytes([4 << 2]) + bytes(range(40, 240))
    meta = bytes([8 << 2]) + b"\x01\x02\x80"
    tg2 = bytes([7 << 2]) + bytes(200)
    obus = [td, seq, tg1, meta, tg2]

    def size(n):  # leb128 by hand: 7 bits per byte, low bits first
        return bytes([n]) if n < 128 else bytes([(n & 127) | 128, n >> 7])

    return obus, b"".join(size(len(o)) + o for o in obus)


def check_obu_layer():
    expect("leb128 minimal", record.leb128(5), b"\x05")
    expect("leb128 in 3 bytes", record.leb128(5, 3), b"\x85\x80\x00")
    expect("leb128 300 in 2 bytes", record.leb128(300), b"\xac\x02")
    expect(
        "leb128 300 in 8 bytes reads back",
        record.split_obus(record.leb128(300, 8) + bytes(300)),
        [bytes(300)],
    )
    raises("leb128 9 bytes refused", lambda: record.leb128(1, 9), ValueError)
    obus, raw = synthetic_stream()
    expect("split", record.split_obus(raw), obus)
    base = record.base_obus(raw, [[1, 5], [2, 0]], 7)
    expect(
        "base: metadata dropped, padding after tile groups 1 and 2",
        [record.obu_type(o) for o in base],
        [2, 1, 4, 25, 7, 25],
    )
    expect("base: padding payload ends in trailing bits", base[3][-1], 0x80)
    expect("base: zero-byte padding is a header alone", base[5], bytes([25 << 2]))
    kept = record.base_obus(raw, [], 0, keep_metadata=True)
    expect(
        "base: metadata kept when asked",
        [record.obu_type(o) for o in kept],
        [2, 1, 4, 8, 7],
    )
    kinds = ["leb128", "padding", "extension", "reserved"]
    out1 = record.near_miss(record.base_obus(raw, [], 0), kinds, 99)
    out2 = record.near_miss(record.base_obus(raw, [], 0), kinds, 99)
    expect("near miss: same seed, same bytes", out1 == out2, True)
    got = record.split_obus(out1)
    originals = [o for o in got if record.obu_type(o) not in (25, *record.RESERVED)]
    expect(
        "near miss: the stream's own OBUs kept, in order",
        originals,
        record.base_obus(raw, [], 0),
    )
    expect("near miss: first OBU stays first", got[0], obus[0])
    types = [record.obu_type(o) for o in got]
    expect(
        "near miss: padding and reserved OBUs added",
        (25 in types, any(t in record.RESERVED for t in types)),
        (True, True),
    )
    expect(
        "near miss: some padding carries an extension header",
        any(record.obu_type(o) == 25 and o[0] >> 7 for o in got),
        True,
    )
    longer = len(out1) - sum(len(o) + len(record.leb128(len(o))) for o in got)
    expect("near miss: some sizes coded in more bytes than needed", longer > 0, True)
    for o in got:
        t = record.obu_type(o)
        if t in record.RESERVED:
            prev = types[got.index(o) - 1]
            expect(
                "near miss: reserved OBU follows a tile group",
                prev in record.TILE_GROUPS,
                True,
            )
            break
    f = record.obu_fields(bytes([0x80 | (25 << 2) | 1, (2 << 5) | 3]))
    expect(
        "obu header with extension",
        f,
        {
            "obu_header_extension_flag": 1,
            "obu_type": 25,
            "obu_tlayer_id": 1,
            "obu_mlayer_id": 2,
            "obu_xlayer_id": 3,
        },
    )
    expect(
        "temporal delimiter's default extended layer",
        record.obu_fields(bytes([2 << 2]))["obu_xlayer_id"],
        31,
    )


def plan_entry():
    return {
        "bitdepth": 10,
        "mono": False,
        "w": 130,
        "h": 70,
        "sb": 128,
        "args": ["--enable-cdef=0", "--enable-intra-dip=0", "--enable-tip=1"],
    }


def report_for(stream_bytes, seq_syntax, tg_syntax):
    objs = []
    for o in record.split_obus(stream_bytes):
        row = record.obu_fields(o)
        t = row["obu_type"]
        row["syntax"] = (
            seq_syntax if t == 1 else tg_syntax if t in record.TILE_GROUPS else []
        )
        objs.append(row)
    return objs


def check_header_checks():
    _, raw = synthetic_stream()
    seq = [
        ["seq_header_id", 0],
        ["bit_depth_idc", 0],
        ["chroma_format_idc", 0],
        ["max_frame_width_minus_1", 129],
        ["max_frame_height_minus_1", 69],
        ["use_256x256_superblock", 0],
        ["use_128x128_superblock", 1],
        ["enable_dip", 0],
        ["enable_cdef", 0],
        ["enable_tip", 1],
    ]
    tg = [
        ["is_first_tile_group", 1],
        ["cur_mfh_id", 0],
        ["seq_header_id_in_frame_header", 0],
    ]
    s = plan_entry()
    good = report_for(raw, seq, tg)
    expect("header checks: consistent report", record.header_checks(s, raw, good), [])
    bad = json.loads(json.dumps(good))
    bad[1]["syntax"][7][1] = 1
    expect(
        "header checks: a tool switched off reads as on",
        record.header_checks(s, raw, bad),
        ["enable_dip 1 with the tool off"],
    )
    bad = json.loads(json.dumps(good))
    bad[2]["obu_xlayer_id"] = 31
    expect(
        "header checks: header fields against the bytes",
        record.header_checks(s, raw, bad),
        ["OBU 2 header fields"],
    )
    bad = json.loads(json.dumps(good))
    bad[2]["syntax"][2][1] = 3
    expect(
        "header checks: frame header's sequence header id",
        record.header_checks(s, raw, bad),
        ["OBU 2 seq_header_id_in_frame_header 3"],
    )
    expect(
        "header checks: superblock against the settings",
        record.header_checks(dict(s, sb=64), raw, good),
        ["superblock 128"],
    )
    expect(
        "header checks: one line short",
        record.header_checks(s, raw, good[:-1]),
        ["4 report lines for 5 OBUs"],
    )


def check_keep_rule():
    have = {"m": True, "d": True}
    expect(
        "keep: g equals m",
        record.verdict({"G_eq_M": True, "G_eq_D": False}, have),
        (1, None),
    )
    expect(
        "keep: g differs from m, equals d",
        record.verdict({"G_eq_M": False, "G_eq_D": True}, have),
        (0, None),
    )
    expect(
        "keep: g equals neither",
        record.verdict({"G_eq_M": False, "G_eq_D": False}, have)[0],
        None,
    )
    expect(
        "keep: no m, g equals d",
        record.verdict({"G_eq_M": False, "G_eq_D": True}, {"m": False, "d": True}),
        (1, None),
    )
    res = {"deterministic": False, "G_eq_M": True, "G_eq_D": True}
    expect(
        "usable: compilers disagree", record.usable(res, have), "g, g0 and gc differ"
    )


def check_example_md5s():
    planes = grids(130, 70, 0, 10, False)
    data = serialise(planes, 10)
    with_blocks = record.md5_list(data, [(130, 70)], 10, False, True)
    plain = record.md5_list(data, [(130, 70)], 10, False, False)
    expect(
        "examples: plane MD5s",
        plain[0]["md5"][0],
        hashlib.md5(serialise(planes[:1], 10)).hexdigest(),
    )
    expect("examples: per-frame list has no blocks", "blocks" in plain[0], False)
    expect("examples: 6 blocks for 130x70", len(with_blocks[0]["blocks"]), 6)
    return data, with_blocks


# ----------------------------------------------------------------------------- verify.py
def write_manifest(path, files, dirs=(), state="listed"):
    with open(path, "w") as f:
        json.dump(
            {"state": state, "reason": None, "dirs": list(dirs), "files": files}, f
        )


def check_copy():
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "decoder")
        os.makedirs(os.path.join(root, "src"))
        os.makedirs(os.path.join(root, "empty"))
        files = {
            "src/a.c": b"int a;\n",
            "gen.sh": b"#!/bin/sh\n",
            "prog": b"\x7fELFxx",
            "lib.o": b"x",
        }
        for rel, data in files.items():
            with open(os.path.join(root, rel), "wb") as f:
                f.write(data)
            os.chmod(
                os.path.join(root, rel), 0o644
            )  # as a copy from stored artifacts arrives
        entries = [
            [rel, len(d), hashlib.sha256(d).hexdigest(), int(rel == "gen.sh")]
            for rel, d in files.items()
        ]
        manifest = os.path.join(tmp, "manifest.json")
        verify.TREE, verify.MANIFEST = root, manifest
        write_manifest(manifest, entries, ["empty", "src"])
        dest = os.path.join(tmp, "build")
        os.makedirs(dest)
        got = verify.copy_tree(verify.load_manifest(), dest)
        found = sorted(
            os.path.relpath(os.path.join(d, n), dest)
            for d, ds, ns in os.walk(dest)
            for n in ns + ds
        )
        expect(
            "copy: files and folders, outputs left out",
            (got, found),
            ((2, 2), ["empty", "gen.sh", "src", "src/a.c"]),
        )
        expect(
            "copy: execute bit from the manifest",
            stat.S_IMODE(os.stat(os.path.join(dest, "gen.sh")).st_mode),
            0o755,
        )
        expect(
            "copy: plain file 0644",
            stat.S_IMODE(os.stat(os.path.join(dest, "src", "a.c")).st_mode),
            0o644,
        )

        def again(entries_, name):
            d = os.path.join(tmp, name)
            os.makedirs(d)
            write_manifest(manifest, entries_)
            return lambda: verify.copy_tree(verify.load_manifest(), d)

        raises(
            "copy: a missing file is the check's failure",
            again(entries + [["src/b.c", 1, "0" * 64, 0]], "b1"),
            verify.EvaluationError,
        )
        raises(
            "copy: a changed file is the check's failure",
            again([["src/a.c", 7, "0" * 64, 0]], "b2"),
            verify.EvaluationError,
        )
        os.rename(os.path.join(root, "src"), os.path.join(root, "real"))
        os.symlink("real", os.path.join(root, "src"))
        raises(
            "copy: never through a linked folder",
            again([entries[0]], "b3"),
            verify.EvaluationError,
        )
        raises(
            "copy: a path climbing out is refused",
            again([["../x", 1, "0" * 64, 0]], "b4"),
            verify.EvaluationError,
        )
        write_manifest(manifest, [], state="refused")
        expect(
            "manifest: refused state read", verify.load_manifest()["state"], "refused"
        )
        with open(manifest, "w") as f:
            f.write("[1, 2]")
        raises("manifest: not an object", verify.load_manifest, verify.EvaluationError)


def check_outputs():
    with tempfile.TemporaryDirectory() as tmp:
        logs = os.path.join(tmp, "verifier")
        os.makedirs(logs)
        target = os.path.join(tmp, "elsewhere")
        with open(target, "w") as f:
            f.write("keep")
        with open(os.path.join(logs, "reward.json"), "w") as f:
            f.write('{"reward": 1}')
        os.symlink(target, os.path.join(logs, "reward.txt"))
        os.mkfifo(os.path.join(logs, "metrics.json"))
        out = verify.Outputs(logs)
        out.remove(verify.OUTPUTS)
        expect("outputs: planted names removed", sorted(os.listdir(logs)), [])
        os.symlink(target, os.path.join(logs, "reward.txt"))
        out.write("metrics.json", "{}")
        out.write("reward.txt", "0.5\n")
        with open(target) as f:
            expect(
                "outputs: a link under the reward name redirects nothing",
                f.read(),
                "keep",
            )
        expect(
            "outputs: reward written as a file",
            os.path.islink(os.path.join(logs, "reward.txt")),
            False,
        )
        expect("outputs: still the opened folder", out.same(), True)


# ----------------------------------------------------------------------------- fsmaint-sweep
def make_tree(root):
    os.makedirs(os.path.join(root, "src", "deep"))
    os.makedirs(os.path.join(root, "bin"))
    os.makedirs(os.path.join(root, "target", "release"))
    files = {
        "src/a.c": b"int a;\n",
        "src/deep/t.h": b"#define T 1\n",
        "build.sh": b"#!/bin/bash\n",
        "gen.sh": b"#!/bin/sh\n",
        "bin/av2dec": b"\x7fELF....",
        "target/CACHEDIR.TAG": b"Signature: 8a477f597d28d172789f06886806bc55",
        "target/release/x": b"x",
        "obj.o": b"text",
        "lib.txt": b"!<arch>\nrest",
        "prog": b"\x7fELFxx",
        "notes.md": b"# notes\n",
    }
    for rel, data in files.items():
        with open(os.path.join(root, rel), "wb") as f:
            f.write(data)
    os.chmod(os.path.join(root, "build.sh"), 0o755)
    os.chmod(os.path.join(root, "gen.sh"), 0o700)
    os.link(os.path.join(root, "src", "a.c"), os.path.join(root, "hard.c"))
    os.symlink("src/a.c", os.path.join(root, "link_in"))
    os.symlink("gen.sh", os.path.join(root, "link_x"))
    os.symlink("/etc/hosts", os.path.join(root, "link_out"))
    os.symlink("src", os.path.join(root, "dir_link"))
    os.symlink("missing", os.path.join(root, "dangling"))
    os.symlink("loop", os.path.join(root, "loop"))
    os.mkfifo(os.path.join(root, "pipe"))
    with open(os.path.join(root, "huge"), "wb") as f:
        f.truncate((64 << 20) + 1)
    try:  # some file systems refuse names that are not UTF-8
        with open(os.path.join(os.fsencode(root), b"name-\xff"), "wb") as f:
            f.write(b"x")
        return True
    except OSError:
        return False


def sweep_in(tmp, **limits):
    sweep = load(os.path.join(TASK, "environment", "collect", "fsmaint-sweep"), "sweep")
    root = os.path.join(tmp, "decoder")
    state = os.path.join(tmp, "state")
    os.makedirs(state)
    sweep.TREE = os.fsencode(root)
    sweep.STATE, sweep.OUT, sweep.ASIDE = (
        state,
        os.path.join(state, "out"),
        os.path.join(state, "aside"),
    )
    sweep.USER = "no-such-user-here"
    for k, v in limits.items():
        setattr(sweep, k, v)
    return sweep, root, os.path.join(state, "out", "manifest.json")


def check_sweep():
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp)
        odd_name = make_tree(root)
        sweep.main()
        with open(manifest) as f:
            m = json.load(f)
        kept = {e[0]: e for e in m["files"]}
        expect("sweep: listed", m["state"], "listed")
        expect(
            "sweep: files kept",
            sorted(kept),
            [
                "build.sh",
                "gen.sh",
                "hard.c",
                "link_in",
                "link_x",
                "notes.md",
                "src/a.c",
                "src/deep/t.h",
            ],
        )
        expect("sweep: folders kept", m["dirs"], ["src", "src/deep"])
        expect(
            "sweep: execute bits in the manifest",
            [kept[n][3] for n in ("build.sh", "gen.sh", "link_x", "notes.md")],
            [1, 1, 1, 0],
        )
        expect(
            "sweep: modes opened to all",
            stat.S_IMODE(os.stat(os.path.join(root, "gen.sh")).st_mode),
            0o755,
        )
        expect(
            "sweep: a link inside the tree becomes a copy",
            (os.path.islink(os.path.join(root, "link_in")), kept["link_in"][2]),
            (False, hashlib.sha256(b"int a;\n").hexdigest()),
        )
        expect(
            "sweep: a file with two names gets two files",
            os.stat(os.path.join(root, "hard.c")).st_ino
            != os.stat(os.path.join(root, "src", "a.c")).st_ino,
            True,
        )
        rules = [
            "link out of the tree or not to a file",
            "link replaced by a copy",
            "pipe, socket or device",
            "build output folder",
            "file over 64 MiB",
            "build output file",
            "file with several names given its own copy",
        ] + (["name not UTF-8"] if odd_name else [])
        expect("sweep: rules applied", sorted(m["removed"]), sorted(rules))
        expect("sweep: build output files", m["removed"]["build output file"], 3)
        expect(
            "sweep: links removed",
            m["removed"]["link out of the tree or not to a file"],
            4,
        )
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp, LIMIT_ENTRIES=5)
        make_tree(root)
        sweep.main()
        with open(manifest) as f:
            m = json.load(f)
        expect(
            "sweep: over the entry limit is refused",
            (m["state"], m["files"]),
            ("refused", []),
        )
        expect("sweep: a refused tree is left empty", os.listdir(root), [])
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp, LIMIT_BYTES=20)
        make_tree(root)
        sweep.main()
        with open(manifest) as f:
            expect(
                "sweep: over the byte limit is refused",
                json.load(f)["state"],
                "refused",
            )
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp)
        with open(root, "w") as f:
            f.write("not a folder")
        sweep.main()
        with open(manifest) as f:
            m = json.load(f)
        expect(
            "sweep: a tree that is not a folder",
            (m["state"], os.path.isdir(root)),
            ("missing", True),
        )
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp)
        with open(root, "w") as f:
            f.write("not a folder")
        real_run = subprocess.run

        def rm_aside_hangs(args, **kw):
            if args[-1] == sweep.ASIDE:
                raise subprocess.TimeoutExpired(args, kw.get("timeout"))
            return real_run(args, **kw)

        sweep.subprocess = type(
            "Sub",
            (),
            {
                "run": staticmethod(rm_aside_hangs),
                "DEVNULL": subprocess.DEVNULL,
                "SubprocessError": subprocess.SubprocessError,
            },
        )
        code = sweep.main()
        with open(manifest) as f:
            m = json.load(f)
        expect(
            "sweep: a timed-out clean-up after the manifest still exits 0",
            (code, m["state"], os.path.isdir(sweep.ASIDE)),
            (0, "missing", True),
        )
    with tempfile.TemporaryDirectory() as tmp:
        sweep, root, manifest = sweep_in(tmp)
        path = root
        os.makedirs(root)
        for i in range(70):
            path = os.path.join(path, "d")
        os.makedirs(path)
        with open(os.path.join(path, "f"), "w") as f:
            f.write("x")
        sweep.main()
        with open(manifest) as f:
            m = json.load(f)
        expect(
            "sweep: nesting past the limit is cut, not a crash",
            (m["state"], len(m["dirs"]), m["files"]),
            ("listed", 64, []),
        )


# ----------------------------------------------------------------------------- examples/check.py
def check_examples_checker(data, with_blocks):
    checker = load(
        os.path.join(TASK, "environment", "workspace", "examples", "check.py"),
        "checker",
    )
    objs = header_objs()
    with tempfile.TemporaryDirectory() as tmp:
        checker.HERE = tmp
        with open(os.path.join(tmp, "ex1.obu"), "wb") as f:
            f.write(b"stream")
        with open(os.path.join(tmp, "ex1.md5.json"), "w") as f:
            json.dump({"bitdepth": 10, "mono": False, "frames": with_blocks}, f)
        with open(os.path.join(tmp, "ex1.headers.jsonl"), "w") as f:
            f.write("".join(json.dumps(o) + "\n" for o in objs))
        yuv = os.path.join(tmp, "good.yuv")
        with open(yuv, "wb") as f:
            f.write(data)
        report = os.path.join(tmp, "report.txt")
        with open(report, "w") as f:
            f.write("\n".join(json.dumps(o, separators=(",", ":")) for o in objs[:2]))
            f.write(
                '\n{"obu_type":4,"obu_header_extension_flag":0,"obu_tlayer_id":0,"obu_mlayer_id":0,'
            )
            f.write(
                '"obu_xlayer_id":0,"syntax":[["is_first_tile_group",true],["cur_mfh_id",0]]}\n'
            )
        dec = os.path.join(tmp, "dec")
        with open(dec, "w") as f:
            f.write(
                f'#!/bin/sh\nif [ "$1" = --headers ]; then cat "{report}"; else cp "{yuv}" "$2"; fi\n'
            )
        os.chmod(dec, 0o755)
        expect(
            "examples checker: exact frames",
            checker.check_frames(dec, "ex1", False),
            (1, 1),
        )
        expect(
            "examples checker: true is not 1 in a report line",
            checker.check_report(dec, "ex1", False),
            (2, 3),
        )
        with open(yuv, "wb") as f:
            f.write(flip(data, 10))
        expect(
            "examples checker: a wrong sample",
            checker.check_frames(dec, "ex1", False),
            (0, 1),
        )


def main():
    s, yuv, m, ym = check_pixels()
    objs, lines = check_headers()
    check_families(s, yuv, m, ym, objs, lines)
    check_record_regions()
    check_obu_layer()
    check_header_checks()
    check_keep_rule()
    data, with_blocks = check_example_md5s()
    check_copy()
    check_outputs()
    check_sweep()
    check_examples_checker(data, with_blocks)
    print(f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
