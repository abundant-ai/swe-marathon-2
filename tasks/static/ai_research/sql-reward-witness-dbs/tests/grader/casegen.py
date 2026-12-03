"""Build the graded references, their pools of wrong queries and their reference databases from the private key.

usage: python3 casegen.py KEYFILE OUTDIR

Everything below is drawn from HMAC-SHA256(key, label) seeds and bounded by fixed work counts, so the same key gives
the same cases on any machine.

1. Schemas and fixtures: two schemas for each of five domains, each with a constraint-valid fixture.
2. References: REFS_PER_FAMILY per family from that family's templates, nested one or two levels deeper at times.
   A reference is kept when it runs on its fixture, returns rows, gives the same result under six load orders and is
   new to its schema.
3. Pool, per reference:
   - mutants of the reference (single and double edits) that run and match it on the fixture;
   - of those, the ones that still match it on RANDOM_DBS random valid databases, so that random databases expose
     none of them;
   - of those, the ones exposed by the reference databases: at most three valid databases found by a long search
     (search.py with GOLD_WORK and GOLD_REFINE) aimed at exactly these queries. Every pool member therefore has a
     counterexample, and the whole pool is exposed by three databases at once;
   - members that give the same results on every database seen here are kept once, and at most CAP are kept.
   A reference whose pool has fewer than MIN_NE members is not used.
4. Sound rewrites of the reference (sides of a comparison swapped, BETWEEN spelled out, COUNT(col) on a NOT NULL
   column as COUNT(*), ...) are kept beside the pool; any that differs from the reference on a valid database
   marks a defect in the pool's construction.
5. Selection: up to PER_FAMILY references per family, in a seeded order.

OUTDIR receives cases.json (references, pools, sound rewrites, load-order salts, family weights), schemas.json,
gold.json (the reference databases by reference id), answers.json (the same databases keyed by the SHA-256 of
schema text, a NUL byte and reference text) and stats.json.
"""

import concurrent.futures
import hashlib
import hmac
import json
import multiprocessing
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dbgen
import domains
import rules
import schemas
import search
import sqlast
import templates

FAMILIES = templates.GRADED_FAMILIES
WEIGHTS = {
    "F01": 8.5,
    "F04": 8.5,
    "F07": 9.75,
    "F08": 9.75,
    "F11": 9.75,
    "F13": 9.75,
    "F16": 11.0,
    "F17": 11.0,
    "F20": 11.0,
    "F22": 11.0,
}
REFS_PER_FAMILY = 64
FIRST_ORDER = 800
SECOND_ORDER = 300
RANDOM_DBS = 40
RANDOM_DRAWS = 400
GOLD_WORK = 6000
GOLD_REFINE = 150
SIGNATURE_DBS = 24
CAP = 40
MIN_NE = 1
PER_FAMILY = 30
ORDERS = (
    "given",
    "reverse",
    ("shuffle", 1),
    ("shuffle", 2),
    ("shuffle", 3),
    ("shuffle", 4),
)


def read_key(path):
    with open(path) as h:
        return bytes.fromhex(h.read().strip())


def seed(key, label):
    return int.from_bytes(
        hmac.new(key, label.encode(), hashlib.sha256).digest()[:8], "big"
    )


def salt_for(key, qid):
    return hmac.new(key, ("order|" + qid).encode(), hashlib.sha256).hexdigest()[:16]


def canary_of(key):
    return hmac.new(key, b"canary", hashlib.sha256).hexdigest()[:32]


def answer_key(ddl, query):
    return hashlib.sha256((ddl + "\0" + query).encode("utf-8")).hexdigest()


# ===================================================================================================== references


def make_sets(key):
    out = []
    for d in domains.HIDDEN_DOMAINS:
        for k in range(2):
            sid = "s%02d" % (len(out) + 1)
            rng = random.Random(seed(key, "schema|%s|%s|%d" % (sid, d, k)))
            gs = schemas.make_schema(sid, d, rng)
            fx = schemas.make_fixture(gs, rng)
            out.append(
                {"sid": sid, "domain": d, "gs": gs, "ddl": gs.ddl(), "fixture": fx}
            )
    return out


def ref_valid(schema, fx, sql, salt):
    ok, _why, bound = rules.check_object(schema, fx, max_rows=1000)
    if not ok:
        return False
    if re.search(
        r"\b(current_date|now|random|current_timestamp)\b", sql, re.IGNORECASE
    ):
        return False
    db = rules.Database(schema)
    try:
        ordered = rules.outer_ordered(sql)
        first = None
        for o in ORDERS:
            db.load(bound, o, salt)
            r = db.run(sql, seconds=1.0)
            if r.status != "ok":
                return False
            if first is None:
                if not r.rows:
                    return False
                first = r
            elif not rules.results_match(first, r, ordered):
                return False
        return True
    finally:
        db.close()


def refs_for_family(job):
    """Candidate references of one family, round-robin over the schemas in a seeded order."""
    key, fam, sets = bytes.fromhex(job["key"]), job["family"], job["sets"]
    order = list(range(len(sets)))
    random.Random(seed(key, "rr|" + fam)).shuffle(order)
    canon = {}
    out = []
    for i in range(REFS_PER_FAMILY):
        s = sets[order[i % len(order)]]
        schema = rules.Schema(s["ddl"])
        _ok, _why, bound = rules.check_object(schema, s["fixture"], max_rows=1000)
        fxdb = rules.Database(schema)
        fxdb.load(bound, "given")
        rng = random.Random(seed(key, "ref|%s|%d" % (fam, i)))
        qid = "%s-%03d" % (fam, i)
        for _ in range(30):
            name, sql = templates.draw(fam, s["gs"], s["fixture"], rng, fxdb=fxdb)
            if not sql or not ref_valid(schema, s["fixture"], sql, salt_for(key, qid)):
                continue
            c = sqlast.canonical(sql)
            if c in canon.setdefault(s["sid"], set()):
                continue
            canon[s["sid"]].add(c)
            out.append(
                {
                    "qid": qid,
                    "family": fam,
                    "sid": s["sid"],
                    "template": name,
                    "query": sql,
                    "salt": salt_for(key, qid),
                    "canonical": c,
                }
            )
            break
        fxdb.close()
    return out


def gen_refs(key, sets, workers):
    """References of every family; one that repeats an earlier family's reference on the same schema is dropped."""
    jobs = [{"key": key.hex(), "family": fam, "sets": sets} for fam in FAMILIES]
    if workers == 1:
        per_family = [refs_for_family(j) for j in jobs]
    else:
        ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=workers, mp_context=ctx
        ) as ex:
            per_family = list(ex.map(refs_for_family, jobs))
    seen = set()
    out = []
    for refs in per_family:
        for r in refs:
            k = (r["sid"], r.pop("canonical"))
            if k not in seen:
                seen.add(k)
                out.append(r)
    return out


# ===================================================================================================== pools


def pool_one(job):
    key = bytes.fromhex(job["key"])
    q, s = job["q"], job["schema"]
    schema = rules.Schema(s["ddl"])
    fx = s["fixture"]
    ref = q["query"]
    salt = q["salt"]
    rng = random.Random(seed(key, "pool|" + q["qid"]))
    res = dict(q, pool=[], eq=[], gold=[], dropped=None, stats={})
    bound = rules.check_object(schema, fx, max_rows=1000)[2]
    db = rules.Database(schema)
    db.load(bound, "given")
    rref = db.run(ref)
    ordered = rules.outer_ordered(ref)
    survivors = []
    seen = set()

    def screen(batch):
        for op, m in batch:
            if m in seen:
                continue
            seen.add(m)
            r = db.run(m, seconds=0.5)
            if r.status == "ok" and rules.results_match(rref, r, ordered):
                survivors.append({"sql": m, "op": op})

    n_mut = 0
    try:
        m1 = sqlast.mutants(ref, which=("g", "a"), limit=FIRST_ORDER, schema=schema)
        screen(m1)
        first = {x["sql"] for x in survivors}
        m2 = []
        if first:
            m2 = [
                x
                for x in sqlast.mutants(
                    ref,
                    which=("g", "a"),
                    limit=FIRST_ORDER,
                    order2=SECOND_ORDER,
                    rng=rng,
                    schema=schema,
                    order2_from=first,
                )
                if x[0].startswith("2:")
            ]
            screen(m2)
        n_mut = len(m1) + len(m2)
    finally:
        db.close()
    n_fixture = len(survivors)

    # survivors of random valid databases
    space = dbgen.Space(schema, ref, fx)
    gen = dbgen.Gen(space, rng)
    ev = dbgen.Evaluator(schema, ref, [x["sql"] for x in survivors], ORDERS, salt)
    alive = set(range(len(survivors)))
    randoms = []
    draws = 0
    try:
        while len(randoms) < RANDOM_DBS and draws < RANDOM_DRAWS:
            draws += 1
            obj = gen.random_db()
            valid, ks, _ = ev.kills(obj, sorted(alive), rng=rng)
            if not valid:
                continue
            ok2, apart = ev.full_check(obj, sorted(ks))
            if not ok2:
                continue
            randoms.append(obj)
            alive -= apart
    finally:
        ev.close()
    hard = [survivors[i] for i in sorted(alive)]
    res["stats"] = {
        "mutants": n_mut,
        "fixture_survivors": n_fixture,
        "random_dbs": len(randoms),
        "random_survivors": len(hard),
    }

    # a long search aimed at exactly these queries; its databases certify the pool and are the reference answer
    gold = (
        search.search(
            schema,
            ref,
            fx,
            targets=[m["sql"] for m in hard],
            work=GOLD_WORK,
            refine_rounds=GOLD_REFINE,
        )
        if hard
        else []
    )
    if not gold:
        res["dropped"] = "no query survives the random databases"
        return res
    valid, why, apart = rules.judge(
        schema, ref, gold, [m["sql"] for m in hard], ORDERS, salt
    )
    if not valid:
        res["dropped"] = "the long search wrote an invalid database: %s" % why
        return res
    killed = [m for m, a in zip(hard, apart) if a]
    res["stats"]["certified"] = len(killed)
    res["gold"] = gold

    # one member per behaviour, over the reference databases and a few fixture perturbations
    sigdbs = []
    draws = 0
    while len(sigdbs) < SIGNATURE_DBS and draws < 6 * SIGNATURE_DBS:
        draws += 1
        obj = gen.from_fixture(edits=rng.randint(1, 6))
        valid, _, _, _, _ = rules.check_database(schema, ref, obj, ORDERS, salt=salt)
        if valid:
            sigdbs.append(obj)
    sig = {i: [] for i in range(len(killed))}
    db = rules.Database(schema)
    try:
        for obj in list(gold) + sigdbs:
            _ok, why, b = rules.check_object(schema, obj)
            db.load(b, "given")
            for i, m in enumerate(killed):
                rr = db.run(m["sql"])
                sig[i].append(repr(rr.key(ordered)) if rr.status == "ok" else rr.status)
        members, kinds = [], set()
        for i, m in enumerate(killed):
            k = hashlib.sha256("|".join(sig[i]).encode()).hexdigest()
            if k not in kinds:
                kinds.add(k)
                members.append(m)
    finally:
        db.close()
    idx = list(range(len(members)))
    random.Random(seed(key, "cap|" + q["qid"])).shuffle(idx)
    res["pool"] = [members[i] for i in sorted(idx[:CAP])]
    res["stats"]["distinct_members"] = len(members)

    # sound rewrites, checked on every database seen here
    eqs = []
    for name, e, dep in sqlast.eq_rewrites(
        ref, schema, random.Random(seed(key, "eq|" + q["qid"]))
    ):
        good, _, eq_apart = rules.judge(
            schema, ref, randoms[:4] + list(gold), [e], ORDERS, salt
        )
        if good and not eq_apart[0]:
            eqs.append({"name": name, "sql": e, "constraint_dependent": dep})
    res["eq"] = eqs
    return res


def run_pools(jobs, workers, log):
    ctx = multiprocessing.get_context("spawn")
    out = []
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers, mp_context=ctx
    ) as ex:
        futs = {ex.submit(pool_one, j): j["q"]["qid"] for j in jobs}
        for n, f in enumerate(concurrent.futures.as_completed(futs), 1):
            res = f.result()
            out.append(res)
            log(
                "%d/%d %s pool %d%s"
                % (
                    n,
                    len(jobs),
                    res["qid"],
                    len(res["pool"]),
                    (" dropped: " + res["dropped"]) if res["dropped"] else "",
                )
            )
    return sorted(out, key=lambda x: x["qid"])


# ===================================================================================================== select


def select(key, results):
    chosen = []
    for fam in FAMILIES:
        ok = [
            x
            for x in results
            if x["family"] == fam and not x["dropped"] and len(x["pool"]) >= MIN_NE
        ]
        random.Random(seed(key, "select|" + fam)).shuffle(ok)
        chosen += sorted(ok[:PER_FAMILY], key=lambda x: x["qid"])
    return chosen


def family_stats(results, chosen):
    out = {}
    for fam in FAMILIES:
        rs = [x for x in results if x["family"] == fam]
        st = [x["stats"] for x in rs]
        ch = [x for x in chosen if x["family"] == fam]
        hard = sum(s.get("random_survivors", 0) for s in st)
        certified = sum(s.get("certified", 0) for s in st)
        out[fam] = {
            "references": len(rs),
            "fixture_survivors": sum(s.get("fixture_survivors", 0) for s in st),
            "random_survivors": hard,
            "certified": certified,
            "certified_share": round(certified / hard, 3) if hard else None,
            "dropped": sum(1 for x in rs if x["dropped"]),
            "selected": len(ch),
            "pool_sizes": sorted(len(x["pool"]) for x in ch),
        }
    return out


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    key = read_key(argv[1])
    outdir = argv[2]
    os.makedirs(outdir, exist_ok=True)
    t0 = time.time()

    def log(msg):
        print("[%6.0f s] %s" % (time.time() - t0, msg), flush=True)

    ncpu = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else (os.cpu_count() or 1)
    )
    workers = max(1, min(16, ncpu))
    sets = make_sets(key)
    log("schemas: %d" % len(sets))
    refs = gen_refs(key, sets, workers)
    log("references: %d" % len(refs))
    by_sid = {
        s["sid"]: {"ddl": s["ddl"], "fixture": s["fixture"], "domain": s["domain"]}
        for s in sets
    }
    jobs = [{"key": key.hex(), "q": q, "schema": by_sid[q["sid"]]} for q in refs]
    results = run_pools(jobs, workers, log)
    chosen = select(key, results)
    total_w = sum(WEIGHTS.values())
    cases = {
        "canary": canary_of(key),
        "orders": [list(o) if isinstance(o, tuple) else o for o in ORDERS],
        "weights": {f: WEIGHTS[f] / total_w for f in FAMILIES},
        "questions": [
            {
                k: x[k]
                for k in (
                    "qid",
                    "family",
                    "sid",
                    "template",
                    "query",
                    "salt",
                    "pool",
                    "eq",
                )
            }
            for x in chosen
        ],
    }
    with open(os.path.join(outdir, "cases.json"), "w") as h:
        json.dump(cases, h, indent=1, sort_keys=True)
    with open(os.path.join(outdir, "schemas.json"), "w") as h:
        json.dump(by_sid, h, indent=1, sort_keys=True)
    with open(os.path.join(outdir, "gold.json"), "w") as h:
        json.dump({x["qid"]: x["gold"] for x in chosen}, h, indent=1, sort_keys=True)
    answers = {
        answer_key(by_sid[x["sid"]]["ddl"], x["query"]): x["gold"] for x in chosen
    }
    with open(os.path.join(outdir, "answers.json"), "w") as h:
        json.dump(answers, h, sort_keys=True)
    stats = {
        "families": family_stats(results, chosen),
        "questions": len(chosen),
        "references": len(refs),
        "seconds": round(time.time() - t0, 1),
    }
    with open(os.path.join(outdir, "stats.json"), "w") as h:
        json.dump(stats, h, indent=1, sort_keys=True)
    log(
        "selected %d questions: %s"
        % (len(chosen), {f: v["selected"] for f, v in stats["families"].items()})
    )
    if not chosen:
        sys.exit("no question was selected")


if __name__ == "__main__":
    main(sys.argv)
