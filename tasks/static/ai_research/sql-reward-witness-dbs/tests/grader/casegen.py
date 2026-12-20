"""Build the graded references, their pools of wrong queries and their reference databases from the private key.

usage: python3 casegen.py KEYFILE OUTDIR

The cases are built once, before packaging, and the files are shipped as data: the checking image copies them and the
reference solution reads the reference databases from them, so both sides use the same bytes.

Everything below is drawn from HMAC-SHA256(key, label) seeds and bounded by fixed work counts, and the builder runs
with PYTHONHASHSEED=0 (it restarts itself with it when needed), so the same key gives the same cases on any machine
whose CPU is fast enough that no query reaches the time allowances below.

1. Schemas and fixtures: two schemas for each of five domains, each with a constraint-valid fixture.
2. References: REFS_PER_FAMILY per family from that family's templates, nested one or two levels deeper at times.
   Each reference gets six load orders: the given order, the reverse and four of the 64 shuffles in rules.py, drawn
   from the key. A reference is kept when it runs on its fixture, returns rows, gives the same result under its six
   load orders and eight more, and is new to its schema.
3. Pool, per reference:
   - mutants of the reference that run and match it on the fixture: FIRST_ORDER single edits, SECOND_ORDER double
     edits grown from the single edits that match, and THIRD_ORDER triple edits grown from the double edits that
     match; then the hand-written near misses of nearmiss.py (whole-construct rewrites an analyst would write for
     the same question), up to NEAR_LIMIT, each kept as a near miss only when no edit above is the same query;
   - of those, the ones that still match it on RANDOM_DBS random valid databases, RANDOM_DBS / 3 of each of the
     three styles in dbgen.py (values from the column lists, perturbed fixtures, tiny value domains), so that random
     databases of any of these styles expose none of them;
   - most of those never differ from the reference at all, so a seeded sample of EXAMINED of them is examined and a
     seeded sample of TARGETS within it is aimed at, near misses first (up to half of each): at most MAX_DBS valid
     databases are found first by a long search (search.py with GOLD_WORK and GOLD_REFINE) aimed at the targets,
     then extended by a deterministic walk over single edits (neighbours.py, NEIGHBOUR_WORK edits) aimed at the
     targets the search left;
   - of the examined queries, the ones those reference databases expose (targets or not). Every pool member
     therefore has a counterexample, and the whole pool is exposed by the reference databases at once; each member
     records whether the search, the walk or neither aimed at it;
   - members that give the same results on the reference databases, on SIGNATURE_NEIGHBOURS single-edit
     neighbours of them and on SIGNATURE_DBS fixture perturbations are kept once (an edit before a near miss, so a
     near miss counts only for a behaviour no edit member has), and at most CAP are kept, near misses first up to
     half of them, with no more edit members than keep the near misses at MIN_NEAR_SHARE of the pool.
   A reference whose pool has fewer than MIN_NE members (or, when MIN_NEAR_SHARE is above 0, no near-miss member) is
   not used; the build stops work on a reference as soon as fewer than MIN_NE candidates remain (or no near miss is
   left).
4. Sound rewrites of the reference (sides of a comparison swapped, BETWEEN spelled out, COUNT(col) on a NOT NULL
   column as COUNT(*), ...) are kept beside the pool; any that differs from the reference on a valid database marks a
   defect in the pool's construction.
5. Selection: up to PER_FAMILY references per family, in a seeded order.

OUTDIR receives cases.json (references, load orders, pools, sound rewrites, family weights), schemas.json, gold.json
(the reference databases by reference id), answers.json (the same databases keyed by the SHA-256 of schema text, a
NUL byte and reference text), stats.json (per-family yields) and build.json (the key's SHA-256, the SHA-256 of every
builder source, the parameters and the versions used).
"""

import concurrent.futures
import hashlib
import hmac
import json
import multiprocessing
import os
import platform
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dbgen
import domains
import nearmiss
import neighbours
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
REFS_PER_FAMILY = 250
FIRST_ORDER = 1200
SECOND_ORDER = 800
THIRD_ORDER = 400
RANDOM_DBS = 120
RANDOM_DRAWS = 4 * RANDOM_DBS
GOLD_WORK = 8000
GOLD_REFINE = 200
NEIGHBOUR_WORK = 1000
TARGETS = 64
EXAMINED = 320
SIGNATURE_DBS = 24
SIGNATURE_NEIGHBOURS = 48
CAP = 40
MIN_NE = 4
NEAR_LIMIT = 400
# A floor on the near-miss share of every pool (0 = none). The near misses that survive the random databases are
# mostly equivalent to the reference under the schema's constraints, so a floor above 0 leaves few references.
MIN_NEAR_SHARE = 0.0
PER_FAMILY = 30
SCREEN_SECONDS = 0.5
REF_SECONDS = 1.0
STYLES = ("random", "fixture", "small")


def read_key(path):
    with open(path) as h:
        return bytes.fromhex(h.read().strip())


def seed(key, label):
    return int.from_bytes(
        hmac.new(key, label.encode(), hashlib.sha256).digest()[:8], "big"
    )


def orders_for(key, qid):
    """The given order, the reverse and four of the 64 shuffles, drawn from the key for this reference."""
    ks = random.Random(seed(key, "orders|" + qid)).sample(
        range(1, rules.SHUFFLES + 1), 4
    )
    return ("given", "reverse") + tuple(("shuffle", k) for k in sorted(ks))


def canary_of(key):
    return hmac.new(key, b"canary", hashlib.sha256).hexdigest()[:32]


def answer_key(ddl, query):
    return hashlib.sha256((ddl + "\0" + query).encode("utf-8")).hexdigest()


def _jsonable(orders):
    return [list(o) if isinstance(o, tuple) else o for o in orders]


def _tuples(orders):
    return tuple(tuple(o) if isinstance(o, list) else o for o in orders)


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


def ref_valid(schema, fx, sql, orders):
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
        for o in list(orders) + [x for x in rules.ALL_ORDERS[:10] if x not in orders]:
            db.load(bound, o)
            r = db.run(sql, seconds=REF_SECONDS)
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
    _use(job["params"])
    key, fam, sets = bytes.fromhex(job["key"]), job["family"], job["sets"]
    n_refs = job["refs"]
    order = list(range(len(sets)))
    random.Random(seed(key, "rr|" + fam)).shuffle(order)
    canon = {}
    out = []
    for i in range(n_refs):
        s = sets[order[i % len(order)]]
        schema = rules.Schema(s["ddl"])
        _ok, _why, bound = rules.check_object(schema, s["fixture"], max_rows=1000)
        fxdb = rules.Database(schema)
        fxdb.load(bound, "given")
        rng = random.Random(seed(key, "ref|%s|%d" % (fam, i)))
        qid = "%s-%03d" % (fam, i)
        orders = orders_for(key, qid)
        for _ in range(30):
            name, sql = templates.draw(fam, s["gs"], s["fixture"], rng, fxdb=fxdb)
            if not sql or not ref_valid(schema, s["fixture"], sql, orders):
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
                    "orders": _jsonable(orders),
                    "canonical": c,
                }
            )
            break
        fxdb.close()
    return out


def gen_refs(key, sets, families, n_refs, workers):
    """References of every family; one that repeats an earlier family's reference on the same schema is dropped."""
    jobs = [
        {
            "key": key.hex(),
            "family": fam,
            "sets": sets,
            "refs": n_refs,
            "params": params(),
        }
        for fam in families
    ]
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


def _screen(db, rref, ordered, batch, seen, survivors, src="edit"):
    for op, m in batch:
        if m in seen:
            continue
        seen.add(m)
        r = db.run(m, seconds=SCREEN_SECONDS)
        if r.status == "ok" and rules.results_match(rref, r, ordered):
            survivors.append({"sql": m, "op": op, "src": src})


def _fixture_survivors(key, q, schema, fx):
    """Single, double and triple edits of the reference whose result matches it on the fixture."""
    ref = q["query"]
    rng = random.Random(seed(key, "pool|" + q["qid"]))
    bound = rules.check_object(schema, fx, max_rows=1000)[2]
    db = rules.Database(schema)
    db.load(bound, "given")
    rref = db.run(ref)
    ordered = rules.outer_ordered(ref)
    survivors, seen = [], set()
    counts = {}
    try:
        m1 = sqlast.mutants(ref, which=("g", "a"), limit=FIRST_ORDER, schema=schema)
        _screen(db, rref, ordered, m1, seen, survivors)
        counts["first"] = len(m1)
        first = {x["sql"] for x in survivors}
        m2 = [
            x
            for x in sqlast.mutants(
                ref,
                which=("g", "a"),
                limit=FIRST_ORDER,
                order2=SECOND_ORDER,
                rng=rng,
                schema=schema,
                order2_from=first or None,
            )
            if x[0].startswith("2:")
        ]
        n_before = len(survivors)
        _screen(db, rref, ordered, m2, seen, survivors)
        counts["second"] = len(m2)
        second = [x["sql"] for x in survivors[n_before:]]
        m3 = (
            sqlast.grow(
                ref,
                second,
                THIRD_ORDER,
                random.Random(seed(key, "order3|" + q["qid"])),
                schema=schema,
                seen={sqlast.canonical(m) for _, m in m1 + m2},
            )
            if second
            else []
        )
        _screen(db, rref, ordered, m3, seen, survivors)
        counts["third"] = len(m3)
        nm = [
            x
            for x in nearmiss.near_misses(ref, schema, limit=NEAR_LIMIT)
            if x[1] not in seen
        ]
        _screen(db, rref, ordered, nm, seen, survivors, src="near")
        counts["near"] = len(nm)
    finally:
        db.close()
    return survivors, counts


def _random_filter(key, q, schema, fx, survivors, stats):
    """Indexes of survivors that match the reference on RANDOM_DBS random valid databases of the three styles, or
    None as soon as fewer than MIN_NE remain. Also returns the databases."""
    ref, orders = q["query"], _tuples(q["orders"])
    space = dbgen.Space(schema, ref, fx)
    ev = dbgen.Evaluator(schema, ref, [x["sql"] for x in survivors], orders)
    alive = set(range(len(survivors)))
    dbs = []
    per_style = RANDOM_DBS // len(STYLES)
    try:
        for style in STYLES:
            gen = dbgen.Gen(space, random.Random(seed(key, style + "|" + q["qid"])))
            made = draws = 0
            before = len(alive)
            while made < per_style and draws < RANDOM_DRAWS // len(STYLES):
                draws += 1
                if style == "random":
                    obj = gen.random_db()
                elif style == "fixture":
                    obj = gen.from_fixture(edits=gen.rng.randint(1, 6))
                else:
                    obj = gen.small_domain_db()
                valid, ks, _ = ev.kills(obj, sorted(alive), rng=gen.rng)
                if not valid:
                    continue
                ok2, apart = ev.full_check(obj, sorted(ks))
                if not ok2:
                    continue
                made += 1
                dbs.append(obj)
                alive -= apart
                if len(alive) < MIN_NE:
                    stats["exposed_by_" + style] = before - len(alive)
                    return None, dbs
            stats["exposed_by_" + style] = before - len(alive)
            stats["dbs_" + style] = made
    finally:
        ev.close()
    return sorted(alive), dbs


def pool_one(job):
    _use(job["params"])
    key = bytes.fromhex(job["key"])
    q, s = job["q"], job["schema"]
    schema = rules.Schema(s["ddl"])
    fx = s["fixture"]
    ref = q["query"]
    orders = _tuples(q["orders"])
    res = dict(q, pool=[], eq=[], gold=[], dropped=None, stats={})
    t0 = time.process_time()
    try:
        survivors, counts = _fixture_survivors(key, q, schema, fx)
        nm_stats = {
            "candidates": counts["near"],
            "fixture": sum(1 for x in survivors if x["src"] == "near"),
        }
        res["stats"] = {
            "mutants": counts,
            "fixture_survivors": len(survivors),
            "random_survivors": 0,
            "near": nm_stats,
        }
        if len(survivors) < MIN_NE:
            res["dropped"] = "fewer than %d queries match on the fixture" % MIN_NE
            return res
        if MIN_NEAR_SHARE > 0 and not nm_stats["fixture"]:
            res["dropped"] = "no near miss matches on the fixture"
            return res
        alive, randoms = _random_filter(key, q, schema, fx, survivors, res["stats"])
        if alive is None:
            res["dropped"] = (
                "fewer than %d queries survive the random databases" % MIN_NE
            )
            return res
        res["stats"]["random_survivors"] = len(alive)
        near_alive = [i for i in alive if survivors[i]["src"] == "near"]
        nm_stats["random"] = len(near_alive)
        if MIN_NEAR_SHARE > 0 and not near_alive:
            res["dropped"] = "no near miss survives the random databases"
            return res
        # Most survivors of this many random databases are rewrites that never differ from the reference, so the two
        # methods below aim at a seeded sample of TARGETS of them, and the final databases are judged on a larger
        # seeded sample of EXAMINED (which holds the targets), so members they expose on the way count too. The near
        # misses come first, up to half of each sample.
        shuffled = [i for i in alive if survivors[i]["src"] != "near"]
        random.Random(seed(key, "targets|" + q["qid"])).shuffle(shuffled)
        random.Random(seed(key, "near-targets|" + q["qid"])).shuffle(near_alive)
        near_ex = near_alive[: EXAMINED // 2]
        examined = sorted(near_ex + shuffled[: EXAMINED - len(near_ex)])
        hard = [survivors[i] for i in examined]
        near_t = near_ex[: TARGETS // 2]
        chosen = set(near_t + shuffled[: TARGETS - len(near_t)])
        tidx = [j for j, i in enumerate(examined) if i in chosen]
        nm_stats["examined"] = len(near_ex)
        nm_stats["targeted"] = len(near_t)
        res["stats"]["examined"] = len(hard)
        res["stats"]["targeted"] = len(tidx)

        # the long search, aimed at the targets
        gold = search.search(
            schema,
            ref,
            fx,
            targets=[hard[j]["sql"] for j in tidx],
            work=GOLD_WORK,
            refine_rounds=GOLD_REFINE,
            orders=orders,
        )
        space = dbgen.Space(schema, ref, fx)
        ev = dbgen.Evaluator(schema, ref, [m["sql"] for m in hard], orders)
        try:
            cover = []
            for obj in gold:
                ok, apart = ev.full_check(obj, tidx)
                if not ok:
                    res["dropped"] = "the long search wrote an invalid database"
                    return res
                cover.append(apart)
            by_search = set().union(*cover) if cover else set()
            # the deterministic single-edit walk, aimed at the targets the search left
            gen = dbgen.Gen(space, random.Random(seed(key, "walk|" + q["qid"])))
            if not gold:
                gold = [{t: [] for t in schema.order}]
                ok, apart = ev.full_check(gold[0], tidx)
                if not ok:
                    res["dropped"] = "no valid database to start from"
                    return res
                cover = [apart]
            gold, cover, tried = neighbours.extend(
                gen, ev, gold, cover, tidx, NEIGHBOUR_WORK
            )
        finally:
            ev.close()
        by_walk = set().union(*cover) - by_search
        valid, why, apart = rules.judge(
            schema, ref, gold, [m["sql"] for m in hard], orders
        )
        if not valid:
            res["dropped"] = "a reference database is invalid: %s" % why
            return res
        exposed = {j for j in range(len(hard)) if apart[j]}
        res["stats"]["by_search"] = len(by_search)
        res["stats"]["by_walk"] = len(by_walk)
        res["stats"]["incidental"] = len(exposed - set(tidx))
        res["stats"]["walk_edits"] = tried
        res["stats"]["undecided"] = len(hard) - len(exposed)
        if len(exposed) < MIN_NE:
            res["dropped"] = (
                "fewer than %d queries exposed by the reference databases" % MIN_NE
            )
            return res
        killed = [
            dict(
                m,
                by="search"
                if j in by_search
                else ("walk" if j in by_walk else "incidental"),
            )
            for j, m in enumerate(hard)
            if apart[j]
        ]
        res["gold"] = gold
        nm_stats["exposed"] = sum(1 for m in killed if m["src"] == "near")

        # one member per behaviour, over the reference databases, single-edit neighbours of them (where queries that
        # fail on the same reference database for different reasons part ways) and a few fixture perturbations
        sgen = dbgen.Gen(space, random.Random(seed(key, "sig|" + q["qid"])))
        sigdbs = []
        near = [(obj, e) for obj in gold for e in neighbours.edits(sgen, obj)]
        sgen.rng.shuffle(near)
        for obj, e in near[: 4 * SIGNATURE_NEIGHBOURS]:
            if len(sigdbs) >= SIGNATURE_NEIGHBOURS:
                break
            new = neighbours.apply(sgen, obj, e)
            if new is None:
                continue
            valid, _why, _r, vdb, _b = rules.check_database(
                schema, ref, new, orders[:1]
            )
            if valid:
                vdb.close()
                sigdbs.append(new)
        draws = made = 0
        while made < SIGNATURE_DBS and draws < 6 * SIGNATURE_DBS:
            draws += 1
            obj = sgen.from_fixture(edits=sgen.rng.randint(1, 6))
            valid, _why, _r, vdb, _b = rules.check_database(schema, ref, obj, orders)
            if valid:
                vdb.close()
                sigdbs.append(obj)
                made += 1
        ordered = rules.outer_ordered(ref)
        sig = {i: [] for i in range(len(killed))}
        db = rules.Database(schema)
        try:
            for obj in list(gold) + sigdbs:
                _ok, _why, b = rules.check_object(schema, obj)
                db.load(b, "given")
                for i, m in enumerate(killed):
                    rr = db.run(m["sql"])
                    sig[i].append(
                        repr(rr.key(ordered)) if rr.status == "ok" else rr.status
                    )
        finally:
            db.close()
        # edits before near misses, so a near miss is kept only for a behaviour no edit member has
        members, kinds = [], set()
        for i in sorted(range(len(killed)), key=lambda i: killed[i]["src"] == "near"):
            k = hashlib.sha256("|".join(sig[i]).encode()).hexdigest()
            if k not in kinds:
                kinds.add(k)
                members.append(killed[i])
        rng = random.Random(seed(key, "cap|" + q["qid"]))
        near_m = [i for i, m in enumerate(members) if m["src"] == "near"]
        edit_m = [i for i, m in enumerate(members) if m["src"] != "near"]
        rng.shuffle(near_m)
        rng.shuffle(edit_m)
        take = near_m[: max(CAP // 2, CAP - len(edit_m))]
        # at most as many edit members as keep the near misses at MIN_NEAR_SHARE of the pool
        room = CAP - len(take)
        if MIN_NEAR_SHARE > 0:
            room = min(room, int(len(take) * (1 - MIN_NEAR_SHARE) / MIN_NEAR_SHARE))
        res["pool"] = [members[i] for i in sorted(take + edit_m[:room])]
        res["stats"]["distinct_members"] = len(members)
        nm_stats["distinct"] = len(near_m)
        nm_stats["pool"] = len(take)
        res["stats"]["edit_members_left_out"] = max(0, len(edit_m) - room)
        if MIN_NEAR_SHARE > 0 and not take:
            res["dropped"] = "no near miss with a behaviour of its own"
            return res
        if len(res["pool"]) < MIN_NE:
            res["dropped"] = "fewer than %d distinct behaviours" % MIN_NE
            return res

        # sound rewrites, checked on every database seen here
        eqs = []
        for name, e, dep in sqlast.eq_rewrites(
            ref, schema, random.Random(seed(key, "eq|" + q["qid"]))
        ):
            good, _, eq_apart = rules.judge(
                schema, ref, randoms[:4] + list(gold), [e], orders
            )
            if good and not eq_apart[0]:
                eqs.append({"name": name, "sql": e, "constraint_dependent": dep})
        res["eq"] = eqs
        return res
    finally:
        res["stats"]["cpu"] = round(time.process_time() - t0, 1)


def run_pools(jobs, workers, log):
    out = []
    if workers == 1:
        for n, j in enumerate(jobs, 1):
            res = pool_one(j)
            out.append(res)
            log(_line(n, len(jobs), res))
        return sorted(out, key=lambda x: x["qid"])
    ctx = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers, mp_context=ctx
    ) as ex:
        futs = {ex.submit(pool_one, j): j["q"]["qid"] for j in jobs}
        for n, f in enumerate(concurrent.futures.as_completed(futs), 1):
            res = f.result()
            out.append(res)
            log(_line(n, len(jobs), res))
    return sorted(out, key=lambda x: x["qid"])


def _line(n, total, res):
    return "%d/%d %s pool %d%s" % (
        n,
        total,
        res["qid"],
        len(res["pool"]),
        (" dropped: " + res["dropped"]) if res["dropped"] else "",
    )


# ===================================================================================================== select


def select(key, results, families):
    chosen = []
    for fam in families:
        ok = [
            x
            for x in results
            if x["family"] == fam and not x["dropped"] and len(x["pool"]) >= MIN_NE
        ]
        random.Random(seed(key, "select|" + fam)).shuffle(ok)
        chosen += sorted(ok[:PER_FAMILY], key=lambda x: x["qid"])
    return chosen


def family_stats(results, chosen, families):
    out = {}
    for fam in families:
        rs = [x for x in results if x["family"] == fam]
        st = [x["stats"] for x in rs]
        ch = [x for x in chosen if x["family"] == fam]
        hard = sum(s.get("random_survivors", 0) for s in st)
        examined = sum(s.get("examined", 0) for s in st)
        und = sum(s.get("undecided", 0) for s in st)
        reasons = {}
        for x in rs:
            if x["dropped"]:
                reasons[x["dropped"]] = reasons.get(x["dropped"], 0) + 1
        out[fam] = {
            "candidates": len(rs),
            "fixture_survivors": sum(s.get("fixture_survivors", 0) for s in st),
            "random_survivors": hard,
            "examined": examined,
            "targeted": sum(s.get("targeted", 0) for s in st),
            "by_search": sum(s.get("by_search", 0) for s in st),
            "by_walk": sum(s.get("by_walk", 0) for s in st),
            "incidental": sum(s.get("incidental", 0) for s in st),
            "undecided": und,
            "undecided_share": round(und / examined, 3) if examined else None,
            "dropped": reasons,
            "selected": len(ch),
            "pool_sizes": sorted(len(x["pool"]) for x in ch),
            "distinct_counts": sorted(
                s["distinct_members"] for s in st if "distinct_members" in s
            ),
            "pool_by": {
                k: sum(1 for x in ch for m in x["pool"] if m.get("by") == k)
                for k in ("search", "walk", "incidental")
            },
            "near": {
                k: sum(s.get("near", {}).get(k, 0) for s in st)
                for k in (
                    "candidates",
                    "fixture",
                    "random",
                    "examined",
                    "targeted",
                    "exposed",
                    "distinct",
                )
            },
            "pool_near": sorted(
                sum(1 for m in x["pool"] if m["src"] == "near") for x in ch
            ),
            "near_share": round(
                sum(1 for x in ch for m in x["pool"] if m["src"] == "near")
                / max(1, sum(len(x["pool"]) for x in ch)),
                3,
            ),
            "cpu": round(sum(s.get("cpu", 0) for s in st), 1),
        }
    return out


def reference_stats(x):
    """One reference's counts at each step, so a build's yield can be read against other pool minimums."""
    st = x["stats"]
    examined = st.get("examined")
    return {
        "qid": x["qid"],
        "family": x["family"],
        "dropped": x["dropped"],
        "fixture_survivors": st.get("fixture_survivors", 0),
        "random_survivors": st.get("random_survivors", 0),
        "examined": examined,
        "exposed": None
        if examined is None or "undecided" not in st
        else examined - st["undecided"],
        "distinct_members": st.get("distinct_members"),
        "pool": len(x["pool"]),
        "cpu": st.get("cpu"),
    }


def _file_sha(path):
    with open(path, "rb") as h:
        return hashlib.sha256(h.read()).hexdigest()


def sources_digest():
    out = {}
    for name in sorted(os.listdir(HERE)):
        if name.endswith(".py"):
            with open(os.path.join(HERE, name), "rb") as h:
                out[name] = hashlib.sha256(h.read()).hexdigest()
    return out


TUNABLE = (
    "REFS_PER_FAMILY",
    "FIRST_ORDER",
    "SECOND_ORDER",
    "THIRD_ORDER",
    "RANDOM_DBS",
    "RANDOM_DRAWS",
    "GOLD_WORK",
    "GOLD_REFINE",
    "NEIGHBOUR_WORK",
    "TARGETS",
    "EXAMINED",
    "SIGNATURE_DBS",
    "SIGNATURE_NEIGHBOURS",
    "CAP",
    "MIN_NE",
    "NEAR_LIMIT",
    "MIN_NEAR_SHARE",
    "PER_FAMILY",
    "SCREEN_SECONDS",
    "REF_SECONDS",
)


def params():
    return {k: globals()[k] for k in TUNABLE}


def _use(p):
    """Apply the parameters a job carries, so every worker process builds with the parameters of the build."""
    for k in TUNABLE:
        globals()[k] = p[k]


def build(key, outdir, families=None, n_refs=None, workers=None, log=print):
    """Build every case file into outdir. families and n_refs narrow the build (development only)."""
    families = list(families or FAMILIES)
    n_refs = n_refs or REFS_PER_FAMILY
    if workers is None:
        ncpu = (
            len(os.sched_getaffinity(0))
            if hasattr(os, "sched_getaffinity")
            else (os.cpu_count() or 1)
        )
        workers = max(1, min(16, ncpu))
    os.makedirs(outdir, exist_ok=True)
    t0 = time.time()
    sets = make_sets(key)
    log("schemas: %d" % len(sets))
    refs = gen_refs(key, sets, families, n_refs, workers)
    log("references: %d" % len(refs))
    by_sid = {
        s["sid"]: {"ddl": s["ddl"], "fixture": s["fixture"], "domain": s["domain"]}
        for s in sets
    }
    jobs = [
        {"key": key.hex(), "q": q, "schema": by_sid[q["sid"]], "params": params()}
        for q in refs
    ]
    results = run_pools(jobs, workers, log)
    chosen = select(key, results, families)
    total_w = sum(WEIGHTS[f] for f in families)
    cases = {
        "canary": canary_of(key),
        "weights": {f: WEIGHTS[f] / total_w for f in families},
        "questions": [
            {
                k: x[k]
                for k in (
                    "qid",
                    "family",
                    "sid",
                    "template",
                    "query",
                    "orders",
                    "pool",
                    "eq",
                )
            }
            for x in chosen
        ],
    }
    files = {
        "cases.json": cases,
        "schemas.json": by_sid,
        "gold.json": {x["qid"]: x["gold"] for x in chosen},
        "answers.json": {
            answer_key(by_sid[x["sid"]]["ddl"], x["query"]): x["gold"] for x in chosen
        },
        "stats.json": {
            "families": family_stats(results, chosen, families),
            "per_reference": [reference_stats(x) for x in results],
            "questions": len(chosen),
            "references": len(refs),
            "seconds": round(time.time() - t0, 1),
        },
    }
    for name, obj in files.items():
        with open(os.path.join(outdir, name), "w") as h:
            json.dump(
                obj, h, indent=None if name == "answers.json" else 1, sort_keys=True
            )
            h.write("\n")
    import duckdb

    record = {
        "key_sha256": hashlib.sha256(key.hex().encode()).hexdigest(),
        "sources": sources_digest(),
        "params": params() | {"MAX_ROWS": rules.MAX_ROWS, "MAX_DBS": rules.MAX_DBS},
        "families": families,
        "references_per_family": n_refs,
        "python": platform.python_version(),
        "duckdb": duckdb.__version__,
        "platform": platform.platform(),
        "workers": workers,
        "outputs": {
            name: _file_sha(os.path.join(outdir, name))
            for name in files
            if name != "stats.json"
        },
    }
    with open(os.path.join(outdir, "build.json"), "w") as h:
        json.dump(record, h, indent=1, sort_keys=True)
        h.write("\n")
    log(
        "selected %d references: %s"
        % (
            len(chosen),
            {f: v["selected"] for f, v in files["stats.json"]["families"].items()},
        )
    )
    return chosen


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    if sys.flags.hash_randomization:
        # -I and -E would make the interpreter ignore PYTHONHASHSEED, so the restart uses -s -B instead.
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable, "-s", "-B", *argv])
    t0 = time.time()

    def log(msg):
        print("[%6.0f s] %s" % (time.time() - t0, msg), flush=True)

    chosen = build(read_key(argv[1]), argv[2], log=log)
    if not chosen:
        sys.exit("no reference was selected")


if __name__ == "__main__":
    main(sys.argv)
