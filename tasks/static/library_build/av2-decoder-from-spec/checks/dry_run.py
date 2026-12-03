"""Dry run of the checking logic on small fixtures made here, from first principles, with no decoder.

usage: python3 -I checks/dry_run.py

The frames are sample grids from a formula; their expected region digests are computed here from the
grids (rows and columns of each plane), not with the code under check, which slices the serialised
bytes. It covers scoring.py (regions, frames, families, the header report), record.py's region
selection, verify.py's copy check and source copy, and the copy rules of fsmaint-sweep.
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import struct
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))

import record
import scoring
import verify

FAILS = []


def expect(name, got, want):
    ok = abs(got - want) < 1e-9 if isinstance(want, float) else got == want
    status = "ok" if ok else f"FAIL: got {got!r}, want {want!r}"
    print(f"{name:<58} {status}")
    if not ok:
        FAILS.append(name)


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
    # one luma sample at (65, 3) of frame 0: only region (64, 0) of frame 0 differs
    bad = flip(yuv, (3 * 130 + 65) * 2)
    expect("one luma sample wrong", scoring.pixel_score(s, bad)[0], (5 / 6 + 1 + 1) / 3)
    # one U sample at chroma (40, 20) of frame 1 = luma (80, 40): region (64, 0) of frame 1
    f0 = scoring.frame_bytes(130, 70, 10, False)
    bad = flip(yuv, f0 + 130 * 70 * 2 + (20 * 65 + 40) * 2)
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
    const = bytes(len(yuv))
    expect(
        "a constant output matches no formula region",
        scoring.pixel_score(s, const)[0],
        0.0,
    )
    return s, yuv, m, ym


def check_headers():
    objs = [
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
    gold = [s, s2, m2, z]
    bad = flip(yuv, (3 * 130 + 65) * 2)
    outs = [
        {"yuv": yuv},
        {"yuv": bad},
        {"yuv": ym, "report": "\n".join(lines[:2]).encode()},
        {"yuv": yuv},
    ]
    total, scores, _rows = scoring.score(gold, outs)
    f1 = (1 * 1.0 + 2 * ((5 / 6 + 2) / 3)) / 3
    expect("F1 weighted mean", scores["F1"], round(f1, 6))
    expect("F2 single stream", scores["F2"], 1.0)
    expect("F3 holds only a weight-0 stream", scores["F3"], 0.0)
    expect("F0 from the one stream with a report", scores["F0"], 0.5)
    want = 0.20 * f1 + 0.20 * 1.0 + 0.05 * 0.5
    expect("reward", round(total, 9), round(want, 9))
    expect("nothing at all scores 0", scoring.score(gold, [{}, {}, {}, {}])[0], 0.0)
    expect("weights sum to 1", round(sum(scoring.WEIGHTS.values()), 9), 1.0)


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


def load_sweep():
    loader = importlib.machinery.SourceFileLoader(
        "sweep", os.path.join(TASK, "environment", "collect", "fsmaint-sweep")
    )
    spec = importlib.util.spec_from_loader("sweep", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_tree(root):
    os.makedirs(os.path.join(root, "src", "deep"))
    os.makedirs(os.path.join(root, "bin"))
    os.makedirs(os.path.join(root, "target", "release"))
    files = {
        "src/a.c": b"int a;\n",
        "src/deep/t.h": b"#define T 1\n",
        "build.sh": b"#!/bin/bash\n",
        "bin/av2dec": b"\x7fELF....",
        "target/CACHEDIR.TAG": b"Signature",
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
    os.symlink("src/a.c", os.path.join(root, "link_in"))
    os.symlink("/etc/hosts", os.path.join(root, "link_out"))
    os.symlink("src", os.path.join(root, "dir_link"))
    os.symlink("missing", os.path.join(root, "dangling"))
    os.mkfifo(os.path.join(root, "pipe"))
    with open(os.path.join(root, "huge"), "wb") as f:
        f.truncate((64 << 20) + 1)
    try:  # some file systems refuse names that are not UTF-8
        with open(os.path.join(os.fsencode(root), b"name-\xff"), "wb") as f:
            f.write(b"x")
        return True
    except OSError:
        return False


def check_sweep():
    sweep = load_sweep()
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "decoder")
        odd_name = make_tree(root)
        sweep.TREE = os.fsencode(root)
        rec = sweep.Record()
        sweep.resolve_links(rec)
        sweep.apply_rules(rec)
        kept = sorted(r[0] for r in sweep.listing())
        expect(
            "sweep: files kept",
            kept,
            ["build.sh", "link_in", "notes.md", "src/a.c", "src/deep/t.h"],
        )
        with open(os.path.join(root, "link_in"), "rb") as f:
            expect(
                "sweep: a link inside the tree becomes a copy",
                (os.path.islink(os.path.join(root, "link_in")), f.read()),
                (False, b"int a;\n"),
            )
        expect(
            "sweep: execute bit kept",
            os.stat(os.path.join(root, "build.sh")).st_mode & 0o777,
            0o755,
        )
        rules = [
            "link out of the tree or not to a file",
            "link replaced by a copy",
            "pipe, socket, device or link",
            "build output folder",
            "file over 64 MiB",
            "build output file",
        ] + (["name not UTF-8"] if odd_name else [])
        expect("sweep: rules applied", sorted(rec.removed), sorted(rules))
        expect("sweep: build output files", rec.removed["build output file"], 3)


def check_copy_and_source():
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "decoder")
        os.makedirs(os.path.join(root, "src"))
        with open(os.path.join(root, "src", "a.c"), "wb") as f:
            f.write(b"int a;\n")
        with open(os.path.join(root, "obj.o"), "wb") as f:
            f.write(b"x")
        os.symlink("src/a.c", os.path.join(root, "late_link"))
        manifest = os.path.join(tmp, "manifest.json")
        digest = hashlib.sha256(b"int a;\n").hexdigest()
        with open(manifest, "w") as f:
            json.dump({"files": [["src/a.c", 7, digest]]}, f)
        verify.TREE, verify.MANIFEST = root, manifest
        expect("copy check: intact", len(verify.check_copy()["files"]), 1)
        with open(manifest, "w") as f:
            json.dump({"files": [["src/a.c", 7, digest], ["src/b.c", 1, digest]]}, f)
        try:
            verify.check_copy()
            expect("copy check: missing file raises", False, True)
        except verify.DamagedCopy:
            expect("copy check: missing file raises", True, True)
        with open(manifest, "w") as f:
            json.dump({"files": [["src/a.c", 7, "0" * 64]]}, f)
        try:
            verify.check_copy()
            expect("copy check: changed file raises", False, True)
        except verify.DamagedCopy:
            expect("copy check: changed file raises", True, True)
        dest = os.path.join(tmp, "build")
        os.makedirs(dest)
        left = verify.copy_source(dest)
        found = sorted(
            os.path.relpath(os.path.join(d, n), dest)
            for d, _, ns in os.walk(dest)
            for n in ns
        )
        expect(
            "source copy: outputs and links left out", (found, left), (["src/a.c"], 2)
        )


def main():
    s, yuv, m, ym = check_pixels()
    objs, lines = check_headers()
    check_families(s, yuv, m, ym, objs, lines)
    check_record_regions()
    check_sweep()
    check_copy_and_source()
    print(f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
