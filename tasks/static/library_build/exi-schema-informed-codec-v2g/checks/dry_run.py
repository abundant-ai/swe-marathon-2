"""Dry run of tests/verify.py and the root hook on small fixtures written by hand.

None of the fixtures comes from the reference solution: each expected output is spelled out below
as bits or JSON, so a scoring defect cannot hide behind the codec agreeing with itself. Besides
the scoring functions it covers the family thresholds, hostile outputs, the scan of the delivered
tree, the lane loop's handling of unscorable outputs, set-up faults and its deadline, the output
folder (nothing left under an output name counts), and the hook's walk of a small tree.

usage: python3 checks/dry_run.py
"""

import base64
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
import zlib

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))

import verify


def b64(b):
    return base64.b64encode(b).decode()


def bits_to_bytes(s):
    s = s.replace(" ", "")
    s += "0" * (-len(s) % 8)
    return bytes(int(s[i : i + 8], 2) for i in range(0, len(s), 8))


FAILS = []


def check(name, got, want):
    if abs(got - want) > 1e-9:
        FAILS.append(f"{name}: got {got!r}, want {want!r}")


def bit_cases():
    # A header of 8 bits (10 0 00000), then 50 events of 3 bits each: event i is the 3-bit value i % 8.
    header = "10000000"
    ev = [f"{i % 8:03b}" for i in range(50)]
    gold_bits = header + "".join(ev)
    gold = {
        "kind": "bits",
        "bytes": b64(bits_to_bytes(gold_bits)),
        "hdr_bits": 8,
        "bounds": [8 + 3 * (i + 1) for i in range(50)],
        "events": 50,
    }
    exact = bits_to_bytes(gold_bits)
    check("bits exact", verify.score_bits(exact, gold), 1.0)
    # flip the middle bit of event 20 (bits 8+60 .. 8+62): events 0..19 end before it
    flipped = list(gold_bits)
    pos = 8 + 3 * 20 + 1
    flipped[pos] = "1" if flipped[pos] == "0" else "0"
    check(
        "bits flip in event 20",
        verify.score_bits(bits_to_bytes("".join(flipped)), gold),
        20 / 50,
    )
    # a wrong header bit gives nothing
    wrong_header = "11" + gold_bits[2:]
    check("bits header", verify.score_bits(bits_to_bytes(wrong_header), gold), 0.0)
    # all event bits right but one extra byte: every event but one
    check("bits extra byte", verify.score_bits(exact + b"\x00", gold), 49 / 50)
    # truncated after event 9
    trunc = bits_to_bytes(header + "".join(ev[:10]))[:-1]
    got = verify.score_bits(trunc, gold)
    if not (0 < got <= 10 / 50):
        FAILS.append(f"bits truncated: {got!r}")
    check("bits empty", verify.score_bits(b"", gold), 0.0)
    # fewer than 40 events: exact or nothing
    small = dict(gold, events=30)
    check(
        "bits short case exact-only",
        verify.score_bits(bits_to_bytes("".join(flipped)), small),
        0.0,
    )
    check("bits short case exact", verify.score_bits(exact, small), 1.0)
    # 2,000 events or more: half of the partial credit
    big = dict(gold, events=2500)
    check(
        "bits real-size",
        verify.score_bits(bits_to_bytes("".join(flipped)), big),
        0.5 * 20 / 50,
    )
    check("bits real-size exact", verify.score_bits(exact, big), 1.0)


def channel_cases():
    head = bytes([0b10000000])
    segs = [b"\x01\x02\x03", b"abc", b"\x00" * 7, b"xyz"]
    gold = {
        "kind": "channels",
        "bytes": b64(head + b"".join(segs)),
        "hdr_bits": 8,
        "segments": [b64(s) for s in segs],
        "events": 60,
    }
    check("channels exact", verify.score_channels(head + b"".join(segs), gold), 1.0)
    check(
        "channels third wrong",
        verify.score_channels(
            head + segs[0] + segs[1] + b"\x00" * 6 + b"\x01" + segs[3], gold
        ),
        2 / 4,
    )
    check(
        "channels extra",
        verify.score_channels(head + b"".join(segs) + b"!", gold),
        3 / 4,
    )
    check("channels header", verify.score_channels(b"\x81" + b"".join(segs), gold), 0.0)


def deflate(data):
    c = zlib.compressobj(1, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


def stream_cases():
    head = b"$EXI" + bytes([0b10000000])
    streams = [b"structure-bytes", b"two small channels", b"one large channel" * 20]
    gold = {
        "kind": "streams",
        "bytes": b64(head + b"".join(deflate(s) for s in streams)),
        "hdr_bits": 40,
        "segments": [b64(s) for s in streams],
        "events": 300,
    }
    recompressed = head
    for s in streams:
        c = zlib.compressobj(9, zlib.DEFLATED, -15, 9, zlib.Z_FILTERED)
        recompressed += c.compress(s) + c.flush()
    check("streams other DEFLATE", verify.score_streams(recompressed, gold), 1.0)
    second_wrong = (
        head
        + deflate(streams[0])
        + deflate(b"two small channelz")
        + deflate(streams[2])
    )
    check("streams second wrong", verify.score_streams(second_wrong, gold), 1 / 3)
    check(
        "streams missing one",
        verify.score_streams(head + deflate(streams[0]) + deflate(streams[1]), gold),
        2 / 3,
    )
    check(
        "streams extra",
        verify.score_streams(
            head + b"".join(deflate(s) for s in streams) + deflate(b"x"), gold
        ),
        2 / 3,
    )
    check("streams garbage", verify.score_streams(head + b"\xff" * 64, gold), 0.0)
    bomb = head + deflate(b"\x00" * (10 << 20))
    check("streams bomb", verify.score_streams(bomb, gold), 0.0)


def decode_cases():
    want = (
        [{"e": "SD"}]
        + [{"e": "SE", "uri": "", "local": f"a{i}"} for i in range(48)]
        + [{"e": "ED"}]
    )
    gold = {"kind": "decode", "decoded": want, "events": 50}
    text = "\n".join(json.dumps(x) for x in want) + "\n"
    check("decode exact", verify.score_decode(text.encode(), gold), 1.0)
    reordered = "\n".join(json.dumps(dict(reversed(list(x.items())))) for x in want)
    check("decode key order", verify.score_decode(reordered.encode(), gold), 1.0)
    bad = list(want)
    bad[10] = {"e": "SE", "uri": "", "local": "zz"}
    check(
        "decode one wrong",
        verify.score_decode("\n".join(json.dumps(x) for x in bad).encode(), gold),
        10 / 50,
    )
    check(
        "decode extra",
        verify.score_decode((text + json.dumps({"e": "EE"}) + "\n").encode(), gold),
        49 / 50,
    )
    check("decode garbage", verify.score_decode(b"\xff\xfe", gold), 0.0)
    check("decode not json", verify.score_decode(b"SD\nSE\n", gold), 0.0)


def error_cases():
    gold = {"kind": "error", "error": "value", "event": 17, "events": 40}
    check(
        "error exact",
        verify.score_error(b'{"error": "value", "event": 17}\n', gold),
        1.0,
    )
    check(
        "error kind wrong",
        verify.score_error(b'{"error": "structure", "event": 17}', gold),
        0.5,
    )
    check(
        "error event wrong",
        verify.score_error(b'{"error": "value", "event": 18}', gold),
        0.0,
    )
    check(
        "error extra key",
        verify.score_error(b'{"error": "value", "event": 17, "x": 1}', gold),
        0.0,
    )
    check(
        "error two lines",
        verify.score_error(
            b'{"error": "value", "event": 17}\n{"error": "value", "event": 17}\n', gold
        ),
        0.0,
    )
    check(
        "error bool event",
        verify.score_error(b'{"error": "value", "event": true}', gold),
        0.0,
    )
    case = {
        "dir": "encode",
        "gold": {
            "kind": "bits",
            "bytes": b64(b"\x80"),
            "hdr_bits": 8,
            "bounds": [8, 8],
            "events": 2,
        },
    }
    check(
        "bytes expected, error given",
        verify.score(case, b'{"error": "value", "event": 1}'),
        0.0,
    )
    case_e = {"dir": "encode", "gold": gold}
    check("error expected, bytes given", verify.score(case_e, b"\x80\x00"), 0.0)


def threshold_cases():
    # 60 events, half right: partial credit under the default rule, nothing where the family
    # counts cases under 100 events only when exact
    header = "10000000"
    ev = [f"{i % 4:02b}" for i in range(60)]
    gold = {
        "kind": "bits",
        "bytes": b64(bits_to_bytes(header + "".join(ev))),
        "hdr_bits": 8,
        "bounds": [8 + 2 * (i + 1) for i in range(60)],
        "events": 60,
    }
    half = (
        header
        + "".join(ev[:30])
        + "".join("11" if e != "11" else "00" for e in ev[30:])
    )
    out = bits_to_bytes(half)
    check("threshold default", verify.score_bits(out, gold), 30 / 60)
    check("threshold 100", verify.score_bits(out, dict(gold, exact_below=100)), 0.0)
    for fam, want in (("F1", 30 / 60), ("F3", 0.0), ("F6", 30 / 60)):
        case = {"dir": "encode", "family": fam, "gold": gold}
        check(f"threshold family {fam}", verify.score(case, out), want)
    check(
        "no output",
        verify.score({"dir": "encode", "family": "F1", "gold": gold}, None),
        0.0,
    )


def hostile_output_cases():
    deep = b"[" * 200000
    gold_d = {"kind": "decode", "decoded": [{"e": "SD"}] * 50, "events": 50}
    check("decode deep nesting", verify.score_decode(deep, gold_d), 0.0)
    gold_e = {"kind": "error", "error": "value", "event": 3, "events": 40}
    check("error deep nesting", verify.score_error(deep, gold_e), 0.0)
    check("error not utf-8", verify.score_error(b"\xff" * 10, gold_e), 0.0)


def scan_cases():
    tokens = frozenset({b"0123456789ab"})
    clean = b"// cbv2g_ is the prefix of generated code\n# cbv2g_x\n * cbv2g_y\nint main(){}\n"
    if verify.scan_file(clean, tokens):
        FAILS.append("scan: comment lines flagged")
    code = b"int cbv2g_a;\nint cbv2g_b;\nvoid cbv2g_c(void);\n"
    if not verify.scan_file(code, tokens):
        FAILS.append("scan: generated identifiers on code lines not flagged")
    java = b"/* x */\npackage com.siemens.ct.exi.core;\nclass A {}\n"
    if not verify.scan_file(java, tokens):
        FAILS.append("scan: Java package not flagged")
    mention = b"see package com.siemens.ct.exi in the notes\n"
    if verify.scan_file(mention, tokens):
        FAILS.append("scan: prose mention flagged")
    if not verify.scan_file(b"\xca\xfe\xba\xbe\x00\x00", tokens):
        FAILS.append("scan: class magic not flagged")
    text_path = b"org/openexi/proc in a text file\n"
    if verify.scan_file(text_path, tokens):
        FAILS.append("scan: class path in text flagged")
    if not verify.scan_file(b"\x00binary org/openexi/proc/Foo", tokens):
        FAILS.append("scan: class path in a binary not flagged")
    if not verify.scan_file(b"urn:x:ffff0123456789abffff", tokens):
        FAILS.append("scan: token inside a longer hex run not flagged")
    if verify.scan_file(b"urn:x:0123456789aa", tokens):
        FAILS.append("scan: near-token flagged")
    real_app = verify.APP
    with tempfile.TemporaryDirectory() as tree:
        with open(os.path.join(tree, "main.py"), "w") as f:
            f.write("print(1)\n")
        try:
            verify.APP = tree
            found, _ = verify.scan_app(tokens, time.monotonic() + 60)
            if found:
                FAILS.append(f"scan: a clean tree flagged: {found!r}")
            try:
                verify.scan_app(tokens, time.monotonic() - 1)
                FAILS.append(
                    "scan: an expired infrastructure budget did not invalidate grading"
                )
            except verify.GradingError:
                pass
        finally:
            verify.APP = real_app


def grade_cases():
    """The lane loop: a run's malformed output scores 0 with a note; a set-up fault stops it."""

    class User:
        def __init__(self, uid):
            self.pw_uid = uid
            self.pw_gid = uid
            self.pw_name = f"u{uid}"

    gold_d = {"kind": "decode", "decoded": [{"e": "SD"}] * 50, "events": 50}
    cases = [
        {"id": f"c{i}", "family": "F0", "dir": "decode", "limit": 30, "gold": gold_d}
        for i in range(8)
    ]
    cases.append(
        {
            "id": "bad",
            "family": "F0",
            "dir": "encode",
            "limit": 30,
            "gold": {"kind": "bits"},
        }
    )
    real = verify.run_case
    try:
        verify.run_case = lambda c, u, lanes: (b"[" * 200000, "ok", 0.01)
        metrics = {"notes": []}
        res = verify.grade(cases, [User(1), User(2)], metrics, time.monotonic())
        if len(res) != 9 or any(v[0] != 0.0 for v in res.values()):
            FAILS.append(f"grade: hostile outputs not scored 0: {res!r}")
        if not any("bad" in n for n in metrics["notes"]):
            FAILS.append("grade: an unscorable output was not noted")

        def fault(c, u, lanes):
            raise verify.GradingError("staging failed")

        verify.run_case = fault
        try:
            verify.grade(cases, [User(1)], {"notes": []}, time.monotonic())
            FAILS.append("grade: a set-up fault did not stop the grading")
        except verify.GradingError:
            pass
        ran = []

        def counted(c, u, lanes):
            ran.append(c["id"])
            return None, "ok", 0.01

        verify.run_case = counted
        try:
            verify.grade(
                cases,
                [User(1)],
                {"notes": []},
                time.monotonic() - verify.VERIFIER_SECONDS,
            )
            FAILS.append(
                "grade: cases left unrun at the deadline did not stop the grading"
            )
        except verify.GradingError:
            pass
        if ran:
            FAILS.append("grade: cases started past the deadline")
    finally:
        verify.run_case = real


def output_cases():
    """Outputs left under the output names before the check (a file, a link) never count."""
    with tempfile.TemporaryDirectory() as tmp:
        logs = os.path.join(tmp, "verifier")
        os.makedirs(logs)
        victim = os.path.join(tmp, "victim.txt")
        with open(victim, "w") as f:
            f.write("untouched")
        with open(os.path.join(logs, "reward.json"), "w") as f:
            f.write('{"reward": 1.0}')
        os.symlink(victim, os.path.join(logs, "reward.txt"))
        with open(os.path.join(logs, "test-stdout.txt"), "w") as f:
            f.write("log")
        out = verify.Outputs(logs)
        if os.path.lexists(os.path.join(logs, "reward.json")):
            FAILS.append("outputs: a planted reward.json survived")
        out.write("metrics.json", "{}")
        out.write("reward.txt", "0.250000\n")
        with open(victim) as f:
            if f.read() != "untouched":
                FAILS.append("outputs: a planted link was followed")
        p = os.path.join(logs, "reward.txt")
        if os.path.islink(p):
            text = None
        else:
            with open(p) as f:
                text = f.read()
        if text != "0.250000\n":
            FAILS.append("outputs: reward.txt not written fresh")
        if not os.path.exists(os.path.join(logs, "test-stdout.txt")):
            FAILS.append("outputs: a file not among the outputs was removed")


def sweep_cases():
    """The root hook's walk on a small tree: links into the tree become relative, links out of
    it and pipes are removed, regular files have their modes recorded."""
    path = os.path.join(TASK, "environment", "sysmaint", "tree-sweep")
    loader = importlib.machinery.SourceFileLoader("tree_sweep", path)
    spec = importlib.util.spec_from_loader("tree_sweep", loader)
    hook = importlib.util.module_from_spec(spec)
    loader.exec_module(hook)
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.realpath(os.path.join(tmp, "app"))
        os.makedirs(os.path.join(tree, "codec"))
        run = os.path.join(tree, "codec", "run")
        with open(run, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(run, 0o755)
        os.symlink(run, os.path.join(tree, "exi"))
        os.symlink("/etc", os.path.join(tree, "etc-link"))
        os.symlink("../../outside", os.path.join(tree, "codec", "up"))
        os.symlink("../exi", os.path.join(tree, "codec", "back"))
        os.mkfifo(os.path.join(tree, "pipe"))
        hook.TREE = tree.encode()
        rec = {
            "modes": {},
            "done": {"special": 0, "link_outside": 0, "link_rewritten": 0, "name": 0},
            "bytes": 0,
        }
        hook.sweep(time.monotonic() + 60, rec)
        exi = os.path.join(tree, "exi")
        if not os.path.islink(exi) or os.readlink(exi) != "codec/run":
            FAILS.append("sweep: an absolute link into the tree was not made relative")
        if os.path.lexists(os.path.join(tree, "etc-link")):
            FAILS.append("sweep: an outward absolute link survived")
        if os.path.lexists(os.path.join(tree, "codec", "up")):
            FAILS.append("sweep: an outward relative link survived")
        if os.readlink(os.path.join(tree, "codec", "back")) != "../exi":
            FAILS.append("sweep: an inward relative link changed")
        if os.path.lexists(os.path.join(tree, "pipe")):
            FAILS.append("sweep: a pipe survived")
        if rec["modes"].get("codec/run") != 0o755:
            FAILS.append(f"sweep: modes not recorded: {rec['modes']!r}")
        if rec["done"] != {
            "special": 1,
            "link_outside": 2,
            "link_rewritten": 1,
            "name": 0,
        }:
            FAILS.append(f"sweep: counts {rec['done']!r}")


def main():
    bit_cases()
    channel_cases()
    stream_cases()
    decode_cases()
    error_cases()
    threshold_cases()
    hostile_output_cases()
    scan_cases()
    grade_cases()
    output_cases()
    sweep_cases()
    if FAILS:
        print("\n".join(FAILS))
        return 1
    print("dry run: all scoring fixtures behave as stated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
