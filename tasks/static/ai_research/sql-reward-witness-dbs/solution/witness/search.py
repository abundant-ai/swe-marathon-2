"""Witness search: mutate the reference, keep the mutants whose result matches it on the fixture, then look for at
most two small valid databases on which as many of them as possible give a different result.

search() can also be given the wrong queries to aim at and a larger work count, for a slower and more thorough search.
Every step draws from a random generator seeded by the inputs, and every loop has a fixed work count, so the same
inputs always give the same bytes.
"""

import hashlib
import json
import os
import random

import dbgen
import rules
import sqlast

ORDERS = rules.ALL_ORDERS[:6]
FIRST_ORDER = 500
SECOND_ORDER = 80
REFINE_ROUNDS = 60
WORK = 1200
EASY_DBS = 10
EASY_RUNS = 800


def _seed(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8") if isinstance(p, str) else p)
        h.update(b"\0")
    return int.from_bytes(h.digest()[:8], "big")


def own_mutants(query, schema, fixture):
    """First-order mutants, then second-order ones grown from the first-order mutants the fixture does not expose."""
    first = [
        s
        for _, s in sqlast.mutants(
            query, which=("g", "a"), limit=FIRST_ORDER, schema=schema
        )
    ]
    alive = survivors_on_fixture(schema, query, fixture, first)
    keep = {first[i] for i in alive}
    rng = random.Random(_seed(query, "own-order2"))
    second = (
        [
            s
            for n, s in sqlast.mutants(
                query,
                which=("g", "a"),
                limit=FIRST_ORDER,
                order2=SECOND_ORDER,
                rng=rng,
                schema=schema,
                order2_from=keep,
            )
            if n.startswith("2:")
        ]
        if keep
        else []
    )
    return first + second


def survivors_on_fixture(schema, query, fixture, muts):
    """Indexes of mutants whose result matches the reference's on current.json."""
    ok, _why, bound = rules.check_object(schema, fixture, max_rows=1000)
    if not ok:
        return list(range(len(muts)))
    db = rules.Database(schema)
    try:
        ok, _ = db.load(bound, "given")
        if not ok:
            return list(range(len(muts)))
        ref = db.run(query)
        if ref.status != "ok":
            return list(range(len(muts)))
        ordered = rules.outer_ordered(query)
        out = []
        for i, m in enumerate(muts):
            r = db.run(m, seconds=0.5)
            if rules.results_match(ref, r, ordered):
                out.append(i)
        return out
    finally:
        db.close()


def search(
    schema,
    query,
    fixture,
    targets=None,
    work=WORK,
    refine_rounds=REFINE_ROUNDS,
    orders=ORDERS,
):
    """Returns the chosen database objects (at most MAX_DBS), each valid under every load order in orders. Without
    targets, the search aims at its own mutants."""
    rng = random.Random(_seed(schema.ddl, query, json.dumps(fixture, sort_keys=True)))
    if targets is None:
        muts = own_mutants(query, schema, fixture)
        alive = survivors_on_fixture(schema, query, fixture, muts)
    else:
        muts = list(targets)
        alive = list(range(len(muts)))
    space = dbgen.Space(schema, query, fixture)
    gen = dbgen.Gen(space, rng)
    ev = dbgen.Evaluator(schema, query, muts, orders)
    try:
        # Mutants that a few random valid databases already expose are not where the effort is needed; the search
        # aims at the ones those databases leave alive.
        hard = set(alive) if targets is None else set()
        tries = runs = 0
        while hard and tries < 3 * EASY_DBS and runs < EASY_RUNS:
            tries += 1
            runs += len(hard)
            valid, ks, _ = ev.kills(gen.random_db(), sorted(hard), rng=rng)
            if valid:
                hard -= ks
                if tries >= EASY_DBS:
                    break
        alive = sorted(hard) if hard else alive
        per_cand = 4.0 + 0.16 * max(1, len(alive)) + 0.5 * len(schema.order)
        n_cand = int(max(20, (work * 0.72 - 250) / per_cand))
        cands = []  # (kill set, obj)
        seen = set()
        best_union = set()
        for _ in range(n_cand):
            r = rng.random()
            if r < 0.35:
                obj = gen.from_fixture(edits=rng.randint(1, 6))
            elif cands and r < 0.55:
                if rng.random() < 0.5:
                    base = max(
                        cands, key=lambda x: (len(x[0] - best_union), len(x[0]))
                    )[1]
                else:
                    base = rng.choice(cands)[1]
                obj = json.loads(json.dumps(base))
                for _ in range(rng.randint(1, 3)):
                    gen.edit(obj)
            else:
                obj = gen.random_db()
            key = json.dumps(obj, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            valid, ks, _ = ev.kills(obj, alive, rng=rng)
            if not valid:
                continue
            cands.append((frozenset(ks), obj))
            best_union |= ks
            if len(cands) > 400:
                cands.sort(key=lambda x: -len(x[0]))
                cands = cands[:250]
        chosen, kills = _greedy(cands, alive, ev, schema)
        return _refine(chosen, kills, cands, alive, ev, gen, rng, refine_rounds)
    finally:
        ev.close()


def _greedy(cands, alive, ev, schema):
    chosen, kills = [], []
    covered = set()
    pool = sorted(cands, key=lambda x: -len(x[0]))
    tried = 0
    while len(chosen) < rules.MAX_DBS and pool and tried < 8:
        pool.sort(key=lambda x: (-len(x[0] - covered), -len(x[0])))
        ks, obj = pool.pop(0)
        if chosen and not (ks - covered):
            break
        tried += 1
        valid, apart = ev.full_check(obj, list(ks))
        if not valid:
            continue
        chosen.append(obj)
        kills.append(apart)
        covered |= apart
    if not chosen:
        empty = {t: [] for t in schema.order}
        valid, apart = ev.full_check(empty, list(alive))
        if valid:
            chosen, kills = [empty], [apart]
    return chosen, kills


def _refine(chosen, kills, cands, alive, ev, gen, rng, rounds):
    """Edits on the chosen databases aimed at the mutants still alive; an edit is kept when total coverage grows."""
    covered = set().union(*kills) if kills else set()
    left = set(alive) - covered
    for _ in range(rounds):
        if not left:
            break
        if len(chosen) < rules.MAX_DBS:
            best = max(cands, key=lambda x: len(x[0] & left), default=None)
            if best and best[0] & left:
                valid, apart = ev.full_check(best[1], list(best[0]))
                if valid:
                    chosen.append(best[1])
                    kills.append(apart)
                    covered |= apart
                    left -= apart
                    continue
        if not chosen:
            break
        i = rng.randrange(len(chosen))
        obj = json.loads(json.dumps(chosen[i]))
        for _ in range(rng.randint(1, 3)):
            gen.edit(obj)
        valid, ks, _ = ev.kills(obj, list(alive), rng=rng)
        if not valid:
            continue
        others = (
            set().union(*(kills[j] for j in range(len(kills)) if j != i))
            if len(kills) > 1
            else set()
        )
        if len((others | ks) & set(alive)) > len(covered):
            ok, apart = ev.full_check(obj, list(ks))
            if ok and len(others | apart) > len(covered):
                chosen[i] = obj
                kills[i] = apart
                covered = others | apart
                left = set(alive) - covered
    return chosen


def write(outdir, objs):
    for i, obj in enumerate(objs[: rules.MAX_DBS]):
        with open(
            os.path.join(outdir, "db%d.json" % (i + 1)), "w", encoding="utf-8"
        ) as h:
            h.write(json.dumps(obj, indent=1, sort_keys=True) + "\n")


def main(argv):
    sp, qp, cp, outdir = argv[1:5]
    with open(sp, encoding="utf-8") as h:
        ddl = h.read()
    with open(qp, encoding="utf-8") as h:
        query = h.read()
    with open(cp, encoding="utf-8") as h:
        fixture = json.load(h)
    schema = rules.Schema(ddl)
    chosen = search(schema, query, fixture)
    if not chosen:
        chosen = [{t: [] for t in schema.order}]
    write(outdir, chosen)
