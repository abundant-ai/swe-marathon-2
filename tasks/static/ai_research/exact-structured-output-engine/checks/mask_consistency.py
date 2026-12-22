"""The reference's masks against a slow per-token computation.

The fast mask (token groups, shortcuts) must equal, bit for bit, the mask computed by stepping every token
byte by byte and asking full viability at each byte. A sample of a public vocabulary keeps it quick.

usage: python3 -I checks/mask_consistency.py PRIVATE_DIR VOCAB_FILE [SAMPLE]
"""

# ruff: noqa: ISC004 (schemas and documents are written as adjacent string pieces)

import os
import random
import sys
import tempfile

SCHEMAS = [
    (
        '{"type":"object","properties":{"id":{"type":"integer","minimum":0},"name":{"type":"string","maxLength":6},'
        '"tags":{"type":"array","items":{"enum":["a","b","c"]},"uniqueItems":true,"maxItems":3},'
        '"email":{"type":"string","format":"email"}},"required":["id","name"],"additionalProperties":false}',
        '{"id":12,"name":"p\\u00e9n","tags":["a","c"],"email":"a.b@c.d"}',
        "compact",
    ),
    (
        '{"type":"object","patternProperties":{"^x_":{"type":"number","multipleOf":0.25}},"not":{"required":["y"]},'
        '"properties":{"note":{"type":"string"}},"minProperties":2}',
        '{"x_1": 0.5, "note": "hi \\"there\\"", "x_22": 3}',
        "ws:1",
    ),
    (
        '{"type":"array","items":{"type":"object","properties":{"d":{"type":"string","format":"date"},"v":{"oneOf":'
        '[{"type":"integer"},{"type":"number","maximum":5}]}},"required":["d"]},"maxItems":2}',
        '[{"d":"2024-02-29","v":7},{"d":"1999-12-31","v":4.5}]',
        "compact",
    ),
    (
        '{"type":"object","properties":{"caf\\u00e9":{"enum":["\\ud83d\\ude00","na\\u00efve"]},"k":{"const":1}},'
        '"required":["k"],"propertyNames":{"maxLength":4}}',
        '{"café":"naïve","k":1.0}',
        "compact",
    ),
]


def main():
    private, vocab_path = sys.argv[1], sys.argv[2]
    sample = int(sys.argv[3]) if len(sys.argv) > 3 else 12000
    sys.path.insert(0, private)
    from ssm import engine

    with open(vocab_path, encoding="ascii") as f:
        lines = f.read().splitlines()
    head, body = lines[:4], lines[4:]
    r = random.Random(7)
    keep = set(range(256))
    singles = {}
    for i, ln in enumerate(body):
        _, k, hx = ln.split("\t")
        if k == "t" and len(hx) == 2:
            singles[hx] = i
    picked = sorted(
        set(r.sample(range(len(body)), min(sample, len(body)))) | set(singles.values())
    )
    eos_old = int(head[3].split()[1])
    out = [
        "ssm-vocab 1",
        "name sample",
        f"size {len(picked) + 1}",
        "eos 0",
        "0\ts\t{}".format(b"eos".hex()),
    ]
    n = 1
    for i in picked:
        if i == eos_old:
            continue
        _, k, hx = body[i].split("\t")
        out.append(f"{n}\t{k}\t{hx}")
        n += 1
    out[2] = f"size {n}"
    del keep
    fd, path = tempfile.mkstemp(suffix=".vocab")
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    v = engine.Vocab(path)
    os.unlink(path)
    index = {}
    for i, b in enumerate(v.bytes_of):
        if b is not None and b not in index:
            index[b] = i
    bad = 0
    steps = 0
    for sch, doc, mode in SCHEMAS:
        fastm = engine.Engine(v, sch, mode)
        slow = engine.Engine(v, sch, mode)
        d = doc.encode()
        toks = []
        i = 0
        while i < len(d):
            for L in range(min(12, len(d) - i), 0, -1):
                t = index.get(d[i : i + L])
                if t is not None:
                    toks.append(t)
                    i += L
                    break
        for t in toks + [None]:
            m1 = fastm.allowed_ids(fastm.state)
            m2 = 0
            for tid, bs in enumerate(v.bytes_of):
                if bs is None:
                    continue
                s2 = slow.state
                for b in bs:
                    s2 = slow.step(s2, b)
                    if s2 is None or not slow.viable(s2):
                        s2 = None
                        break
                if s2 is not None:
                    m2 |= 1 << tid
            if slow.accepting():
                m2 |= 1 << v.eos
            steps += 1
            if m1 != m2:
                diff = m1 ^ m2
                ids = [k for k in range(v.size) if diff >> k & 1][:8]
                print(
                    f"MISMATCH {sch[:50]} at step {steps}: "
                    f"{[(k, v.bytes_of[k], bool(m1 >> k & 1)) for k in ids]}"
                )
                bad += 1
            if t is None:
                break
            assert fastm.advance(t) and slow.advance(t), (sch[:40], v.bytes_of[t])
    print(f"{steps} steps compared on {v.size} tokens; {bad} mismatches")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
