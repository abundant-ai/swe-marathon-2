"""Stage the private cases into tests/private/ from the private case store.

usage: python3 scripts/stage_private.py STORE [STORE ...]

Each STORE holds accepted.jsonl (cases whose expected outputs two independent EXI implementations
agree on) and the schema documents they use. Every case is checked once more against the reference
solution in solution/ before it is staged; a case whose expected output the reference does not
reproduce exactly is left out and reported. Cases are numbered in a seeded random order so that no
name shows its family.
"""

import base64
import json
import os
import random
import shutil
import sys
import zlib

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "solution"))

from exicodec.api import decode_bytes, encode_full
from exicodec.codec import EncodeError
from exicodec.events import xml_events
from exicodec.xsd import SchemaSet

COUNTS = {"F0": 80, "F1": 240, "F2": 300, "F3": 450, "F4": 300, "F5": 90, "F6": 60}
ISO_SOURCE = os.environ.get("EXI_ISO_DIR", "")
ISO_TARGET = "/opt/exi/iso15118-20"
OUT = os.path.join(TASK, "tests", "private")
ORDER_SEED = 15118
SMALL = (
    200,
    256 * 1024,
)  # type definitions and input bytes of the 30-second class (REQUEST.md)


def limit(rec):
    """Seconds allowed for one run, by the size class REQUEST.md states."""
    ss = schema_set(rec)
    types = len(ss.named_types) if ss is not None else 0
    return 30 if types <= SMALL[0] and len(rec["xml"].encode()) <= SMALL[1] else 120


_sets = {}


def schema_set(rec):
    s = rec["schema"]
    if s is None:
        return None
    if "iso" in s:
        path = os.path.join(ISO_SOURCE, s["iso"])
    else:
        path = os.path.join(s["dir"], s["root"])
    if path not in _sets:
        _sets[path] = SchemaSet([path])
    return _sets[path]


def inflate_all(data):
    out = []
    pos = 0
    while pos < len(data):
        d = zlib.decompressobj(-15)
        chunk = d.decompress(data[pos:])
        if not d.eof:
            return None
        out.append(chunk)
        pos = len(data) - len(d.unused_data)
    return out


def recheck(rec):
    """True when the reference reproduces the expected output exactly."""
    ss = schema_set(rec)
    g = rec["gold"]
    if rec["dir"] == "decode":
        data = base64.b64decode(g["input"])
        return decode_bytes(data, rec["options"], ss) == g["decoded"]
    events = xml_events(rec["xml"].encode(), rec["options"])
    if len(events) != g["events"]:
        return False
    try:
        a = encode_full(events, rec["options"], ss)
    except EncodeError as e:
        return g["kind"] == "error" and (e.kind, e.index) == (g["error"], g["event"])
    if g["kind"] == "error":
        return False
    gb = base64.b64decode(g["bytes"])
    if a["hdr_bits"] != g["hdr_bits"]:
        return False
    if g["kind"] == "bits":
        return a["bytes"] == gb and a["bounds"] == g["bounds"]
    if g["kind"] == "channels":
        return (
            a["bytes"] == gb
            and [base64.b64encode(s[1]).decode() for s in a["segments"]]
            == g["segments"]
        )
    if g["kind"] == "streams":
        hb = g["hdr_bits"] // 8
        want = [base64.b64decode(s) for s in g["segments"]]
        return (
            a["bytes"][:hb] == gb[:hb]
            and [s[1] for s in a["segments"]] == want
            and inflate_all(gb[hb:]) == want
        )
    return False


def main(stores):
    if not ISO_SOURCE:
        raise SystemExit(
            "set EXI_ISO_DIR to the folder holding the ISO 15118-20 schemas"
        )
    records = {f: [] for f in COUNTS}
    tokens = set()
    dropped = []
    for store in stores:
        with open(os.path.join(store, "accepted.jsonl"), encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                fam = rec["family"]
                if len(records[fam]) >= COUNTS[fam]:
                    continue
                try:
                    ok = recheck(rec)
                except Exception as e:  # noqa: BLE001 - any failure leaves the case out
                    ok = False
                    rec["recheck_error"] = repr(e)[:200]
                if not ok:
                    dropped.append(rec["id"])
                    continue
                records[fam].append(rec)
    short = {f: COUNTS[f] - len(v) for f, v in records.items() if len(v) < COUNTS[f]}
    if short:
        print("short:", short, "dropped on recheck:", len(dropped))
        raise SystemExit(1)
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "cases"))
    allrecs = [r for f in COUNTS for r in records[f]]
    order = list(range(len(allrecs)))
    random.Random(ORDER_SEED).shuffle(order)
    lines = []
    for n, k in enumerate(order):
        rec = allrecs[k]
        cid = f"c{n + 1:04d}"
        d = os.path.join(OUT, "cases", cid)
        os.makedirs(d)
        with open(os.path.join(d, "options.json"), "w", encoding="utf-8") as f:
            json.dump(rec["options"], f, sort_keys=True)
        s = rec["schema"]
        if s is not None:
            if "iso" in s:
                listed = "{}/{}\n".format(ISO_TARGET, s["iso"])
            else:
                for fn in s["files"]:
                    shutil.copy(os.path.join(s["dir"], fn), os.path.join(d, fn))
                listed = s["root"] + "\n"
                if s.get("token"):
                    tokens.add(s["token"])
            with open(os.path.join(d, "schemas.txt"), "w", encoding="utf-8") as f:
                f.write(listed)
        gold = dict(rec["gold"])
        if rec["dir"] == "decode":
            with open(os.path.join(d, "input.exi"), "wb") as f:
                f.write(base64.b64decode(gold.pop("input")))
            inp = "input.exi"
        else:
            with open(os.path.join(d, "input.xml"), "w", encoding="utf-8") as f:
                f.write(rec["xml"])
            inp = "input.xml"
        lines.append(
            json.dumps(
                {
                    "id": cid,
                    "family": rec["family"],
                    "dir": rec["dir"],
                    "schemas": s is not None,
                    "input": inp,
                    "limit": limit(rec),
                    "tags": rec["tags"],
                    "gold": gold,
                },
                sort_keys=True,
            )
        )
    with open(os.path.join(OUT, "cases.jsonl"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(OUT, "tokens.json"), "w", encoding="utf-8") as f:
        json.dump(sorted(tokens), f)
    print("staged", len(lines), "cases; dropped on recheck:", len(dropped))


if __name__ == "__main__":
    main(sys.argv[1:])
