"""Write environment/app/customers/*.json and environment/app/traces/*.json with the reference engine.

usage: python3 -I scripts/make_visible.py PUBLIC_VOCAB_DIR
       python3 -I scripts/make_visible.py --thin     (apply the id-list rule to the existing traces)

Every customer schema gets two canonical traces (a whole valid response, split greedily into tokens) on a
public vocabulary; ten more get a trace in a ws:k mode, ten a boundary trace, ten a rollback trace. A trace
records every mask's SHA-256 and popcount; every fourth mask (the first included) also lists the allowed
ids (or the refused ones) when there are at most 2,000 of them. The seed here is fixed and public;
nothing of the graded sessions is used.
"""

import json
import os
import random
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests", "private"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

OUT = os.path.join(TASK, "environment", "app")
LIST_MAX = 2000
LIST_EVERY = 4


def thin(steps):
    """Keep the id lists on every LIST_EVERY-th mask only."""
    n = 0
    for st in steps:
        if "mask" in st:
            if n % LIST_EVERY:
                st["mask"].pop("ids", None)
                st["mask"].pop("refused", None)
            n += 1
    return steps


def thin_existing():
    d = os.path.join(OUT, "traces")
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        with open(p) as f:
            t = json.load(f)
        thin(t["steps"])
        with open(p, "w") as f:
            json.dump(t, f, separators=(",", ":"))


def pretty(v, ind=0):
    import gen

    pad = "  " * (ind + 1)
    if isinstance(v, dict) and v:
        items = [
            pad + json.dumps(k, ensure_ascii=False) + ": " + pretty(x, ind + 1)
            for k, x in v.items()
        ]
        return "{\n" + ",\n".join(items) + "\n" + "  " * ind + "}"
    if isinstance(v, list) and v and any(isinstance(x, (dict, list)) for x in v):
        return (
            "[\n"
            + ",\n".join(pad + pretty(x, ind + 1) for x in v)
            + "\n"
            + "  " * ind
            + "]"
        )
    return gen.dumps(v)


def mask_entry(m, v):
    import record

    d, pc = record.digest(m, v.nbytes)
    e = {"sha256": d, "allowed": pc}
    if pc <= LIST_MAX:
        e["ids"] = record.set_bits(m, v.nbytes)
    elif v.size - pc <= LIST_MAX:
        full = (1 << v.size) - 1
        e["refused"] = record.set_bits(full & ~m, v.nbytes)
    return e


def trace(eng, v, rec, kind, canon, r):
    import record

    eng.reset()
    steps = []

    def m():
        mk = eng.allowed_ids(eng.state)
        steps.append({"mask": mask_entry(mk, v), "accepting": eng.accepting()})
        return mk

    mk = m()
    if kind == "canonical":
        for t in canon[:60]:
            assert eng.advance(t)
            steps.append({"advance": t})
            mk = m()
        return steps
    n = (
        min(len(canon), r.randint(8, 20))
        if kind == "rollback"
        else r.randint(0, len(canon) // 2)
    )
    for t in canon[:n]:
        assert eng.advance(t)
        steps.append({"advance": t})
        mk = m()
    if kind == "rollback" and n:
        k = r.randint(1, min(8, n))
        assert eng.rollback(k)
        steps.append({"rollback": k})
        mk = m()
    for _ in range(16):
        ids = record.set_bits(mk, v.nbytes)
        pool = ids
        if r.random() < 0.8:
            b = record.set_bits(mk & rec.boundary, v.nbytes)
            if b:
                pool = b
        if not pool:
            break
        t = r.choice(pool)
        if t == v.eos:
            break
        assert eng.advance(t)
        steps.append({"advance": t})
        mk = m()
    return steps


def main():
    if sys.argv[1:] == ["--thin"]:
        thin_existing()
        return
    import record
    from customers import CUSTOMERS
    from ssm import engine as ref

    pub = sys.argv[1]
    names = ["qwen3", "o200k", "tekken"]
    vocabs = {n: ref.Vocab(os.path.join(pub, n + ".vocab")) for n in names}
    recs = {n: record.Recorder(v, record.boundary_bits(v)) for n, v in vocabs.items()}
    os.makedirs(os.path.join(OUT, "customers"), exist_ok=True)
    os.makedirs(os.path.join(OUT, "traces"), exist_ok=True)
    r = random.Random(20261203)
    extra = {}
    keys = sorted(CUSTOMERS)
    okc = []
    for name in keys:
        text = pretty(CUSTOMERS[name])
        with open(
            os.path.join(OUT, "customers", name + ".json"), "w", encoding="utf-8"
        ) as f:
            f.write(text + "\n")
        try:
            e = ref.Engine(vocabs["qwen3"], text, "compact")
            outcome = "ok" if e.sat else "unsat"
            if e.sat:
                okc.append(name)
        except ref.schema.Unsupported:
            outcome = "unsupported"
        if outcome != "ok":
            with open(os.path.join(OUT, "traces", name + "-1.json"), "w") as f:
                json.dump(
                    {
                        "schema": name + ".json",
                        "vocab": "qwen3",
                        "mode": "compact",
                        "compile": outcome,
                        "steps": [],
                    },
                    f,
                    separators=(",", ":"),
                )
    for i, name in enumerate(okc):
        extra[name] = ["ws", "boundary", "rollback"][i % 3] if i < 30 else None
    count = 0
    for i, name in enumerate(okc):
        with open(
            os.path.join(OUT, "customers", name + ".json"), encoding="utf-8"
        ) as f:
            text = f.read()
        plan = [
            ("canonical", "compact", names[i % 3]),
            ("canonical", "compact", names[(i + 1) % 3]),
        ]
        kind = extra.get(name)
        if kind == "ws":
            plan.append(("canonical", f"ws:{1 + i % 4}", names[(i + 2) % 3]))
        elif kind:
            plan.append((kind, "compact", names[(i + 2) % 3]))
        for j, (k, mode, vn) in enumerate(plan, 1):
            v = vocabs[vn]
            eng = ref.Engine(v, text, mode)
            sampler = record.Sampler(
                eng,
                random.Random(r.random()),
                record.schema_names(text),
                record.schema_strings(text),
            )
            doc = None
            while doc is None:
                doc = sampler.sample()
            canon = record.greedy_tokens(doc, recs[vn].index, recs[vn].maxlen)
            steps = thin(trace(eng, v, recs[vn], k, canon, random.Random(r.random())))
            with open(os.path.join(OUT, "traces", f"{name}-{j}.json"), "w") as f:
                json.dump(
                    {
                        "schema": name + ".json",
                        "vocab": vn,
                        "mode": mode,
                        "compile": "ok",
                        "kind": k,
                        "steps": steps,
                    },
                    f,
                    separators=(",", ":"),
                )
            count += 1
    print(f"customers {len(keys)}, traces {count + len(keys) - len(okc)}")


if __name__ == "__main__":
    main()
