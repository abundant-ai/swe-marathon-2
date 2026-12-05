"""A generic witness program, the line the case build is held to.

It mutates the reference with the generic edits only (comparison, logic, constant, join type, aggregate, DISTINCT,
set operation, quantifier, ORDER BY and LIMIT, window, NULL and arithmetic changes; nothing keyed to a kind of query),
keeps the edits that match the reference on the fixture, draws constraint-repaired random databases seeded with the
query's constants, CHECK bounds, NULLs, duplicates and empty tables, and picks at most two greedily against its own
surviving edits. Its work counts are fixed, so its output repeats byte for byte; guard_s and hard_s are emergency
stops on the process's CPU that a normal run does not reach.

The folders beside this file run it at three budgets (generic_2s, generic_5s and generic_12s). They import the shared
modules from solution/witness/, so they run only from this repository, through
    PY scripts/local_dev.py score CASES checks/baselines/generic_5s
(generic_12s with --cpu 12).
"""

import hashlib
import json
import os
import random
import sys
import time

TASK = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(TASK, "solution", "witness"))

import dbgen
import rules
import search
import sqlast


def _seed(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\0")
    return int.from_bytes(h.digest()[:8], "big")


def run(argv, budget_ms, guard_s, hard_s):
    sp, qp, cp, outdir = argv[1:5]
    with open(sp, encoding="utf-8") as h:
        ddl = h.read()
    with open(qp, encoding="utf-8") as h:
        query = h.read()
    with open(cp, encoding="utf-8") as h:
        fixture = json.load(h)
    schema = rules.Schema(ddl)
    muts = [s for _, s in sqlast.mutants(query, which=("g",), limit=500)]
    alive = search.survivors_on_fixture(schema, query, fixture, muts)
    rng = random.Random(
        _seed(ddl, query, json.dumps(fixture, sort_keys=True), "generic")
    )
    gen = dbgen.Gen(dbgen.Space(schema, query, fixture), rng)
    ev = dbgen.Evaluator(schema, query, muts, search.ORDERS)
    try:
        per_cand = 4.0 + 0.16 * max(1, len(alive)) + 0.5 * len(schema.order)
        n_cand = int(max(20, (budget_ms * 0.72 - 250) / per_cand))
        cands, seen = [], set()
        for _ in range(n_cand):
            if time.process_time() > guard_s:
                break
            obj = gen.random_db()
            key = json.dumps(obj, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            valid, ks, _ = ev.kills(obj, alive, rng=rng)
            if not valid:
                continue
            cands.append((frozenset(ks), obj))
            if len(cands) > 400:
                cands.sort(key=lambda x: -len(x[0]))
                cands = cands[:250]
        chosen = []
        if time.process_time() < hard_s:
            chosen, _ = search._greedy(cands, alive, ev, schema)
    finally:
        ev.close()
    search.write(outdir, chosen or [{t: [] for t in schema.order}])
