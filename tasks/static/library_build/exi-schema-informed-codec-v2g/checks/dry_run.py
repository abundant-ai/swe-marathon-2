"""Dry run of the scoring functions in tests/verify.py on small fixtures written by hand.

None of the fixtures comes from the reference solution: each expected output is spelled out below
as bits or JSON, so a scoring defect cannot hide behind the codec agreeing with itself.

usage: python3 checks/dry_run.py
"""

import base64
import json
import os
import sys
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


def main():
    bit_cases()
    channel_cases()
    stream_cases()
    decode_cases()
    error_cases()
    if FAILS:
        print("\n".join(FAILS))
        return 1
    print("dry run: all scoring fixtures behave as stated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
