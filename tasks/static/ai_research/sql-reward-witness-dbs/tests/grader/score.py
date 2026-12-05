"""Grade a witness program on every graded reference and write the reward.

usage: python3 score.py CASES_DIR PROGRAM_DIR LOG_DIR MANIFEST
       python3 score.py --check-cases CASES_DIR

Per reference q:
  - the program runs under the limits in runner.py; it must exit 0 and write db1.json, or db1.json and db2.json, of
    valid JSON, else v_q = 0;
  - every database must be valid for the reference under the reference's six load orders (the given order, the
    reverse and four of the 64 shuffles in rules.py, chosen per reference), else v_q = 0;
  - a seeded 10% of the references are run a second time in new folders, and different bytes make v_q = 0;
  - pool member c is exposed when, on some database, its result differs from the reference's under every load order;
  - k_q = (members exposed) / (pool size) when v_q = 1, else 0; p_q = 1 when v_q = 1 and k_q = 1, else 0.
Malformed, invalid or inconsistent candidate outputs score zero for that reference. A failure of the trusted
runner, isolation cleanup or grader invalidates the evaluation.
P = sum over families f of w_f * mean p_q and K = sum over f of w_f * mean k_q, with the fixed family weights w_f.
reward = 0.9 P + 0.1 K, to 4 decimals.

MANIFEST is the record the collection step wrote of the program folder at the end of the work: the size and SHA-256
of every regular file, and any entry that was not a regular file or folder. A missing or unreadable record, or a file
listed there that did not arrive intact, means the folder was not delivered; no reward is written then. An entry that
was not a regular file or folder makes the program invalid (reward 0). Before any reference is graded, a known
program is run through the same machinery once; if that fails, no reward is written either.

--check-cases loads the case files, checks their structure, and checks that the reference databases in gold.json are
valid and expose every pool member and no sound rewrite of each reference.
"""

import concurrent.futures
import hashlib
import json
import multiprocessing
import os
import random
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import rules
import runner

INSTALLED = "/var/lib/witness-prog"
SELF_TEST_PROGRAM = "/var/lib/witness-selftest"
DET_SHARE = 0.10
P_SHARE = 0.9
_SLOT = {}
# Writes one empty database: valid for any reference whose result on empty tables does not depend on row order.
_SELF_TEST = (
    "import os, sys\n"
    "with open(os.path.join(sys.argv[4], 'db1.json'), 'w') as h:\n"
    "    h.write('{}')\n"
)


def _orders(q):
    return tuple(tuple(o) if isinstance(o, list) else o for o in q["orders"])


def load_cases(cases_dir):
    with open(os.path.join(cases_dir, "cases.json"), encoding="utf-8") as h:
        cases = json.load(h)
    with open(os.path.join(cases_dir, "schemas.json"), encoding="utf-8") as h:
        schemas = json.load(h)
    return cases, schemas


def twice_sample(cases):
    qids = sorted(q["qid"] for q in cases["questions"])
    random.Random(
        hashlib.sha256(("twice|" + cases["canary"]).encode()).hexdigest()
    ).shuffle(qids)
    return set(qids[: max(1, round(len(qids) * DET_SHARE))])


def _init(slots, cores):
    i = slots.get()
    _SLOT["user"] = "witness%d" % i
    _SLOT["core"] = cores[i % len(cores)] if cores else None
    if not runner.become_subreaper():
        raise RuntimeError("the worker could not become a child subreaper")


def _row(q, r=None):
    return {
        "qid": q["qid"],
        "family": q["family"],
        "cpu": r["cpu"] if r else 0.0,
        "wall": r["wall"] if r else 0.0,
        "v": 0,
        "k": 0.0,
        "p": 0,
        "exposed_members": 0,
        "reason": "",
        "n_db": len((r or {}).get("objs") or []),
        "eq_defects": [],
    }


def rewrite_exposure(
    schema: "rules.Schema",
    query: str,
    objs: list[dict[str, list[dict[str, int | str | bool | None]]]],
    rewrites: list[dict[str, str | bool]],
    orders: tuple[str | tuple[str, int], ...],
) -> list[bool]:
    """Recheck sound rewrites after the witness passes the pool comparison.

    Args:
        schema: Parsed DDL used by the live grader or gold-case checker.
        query: Reference SQL that already ran successfully on these witnesses.
        objs: Validated witness databases mapping table names to row objects.
        rewrites: Sound rewrite records with a SQL string under sql. Generated
            records also carry the name and a Boolean constraint_dependent flag.
        orders: Same row-insertion orders used for the pool comparison.

    Returns:
        One flag in rewrite order. True means some witness distinguished the
        rewrite from the reference under every requested load order.

    Raises:
        RuntimeError: A previously accepted witness fails repeat validation.
    """
    valid, why, apart = rules.judge(
        schema, query, objs, [rewrite["sql"] for rewrite in rewrites], orders
    )
    if not valid:
        raise RuntimeError(f"validated witness failed sound-rewrite check: {why}")
    return apart


def score_one(job):
    q, sch, prog, twice = job["q"], job["schema"], job["program"], job["twice"]
    orders = _orders(q)
    schema = rules.Schema(sch["ddl"])
    cur = json.dumps(sch["fixture"], indent=1) + "\n"
    r = runner.run(prog, _SLOT["user"], sch["ddl"], q["query"], cur, core=_SLOT["core"])
    out = _row(q, r)
    out["left"] = r.get("left", 0)
    if out["left"]:
        raise RuntimeError("the run left processes in its slot")
    if not r["ok"]:
        out["reason"] = "run: " + str(r["why"])[:160]
        return out
    if twice:
        r2 = runner.run(
            prog, _SLOT["user"], sch["ddl"], q["query"], cur, core=_SLOT["core"]
        )
        out["twice"] = True
        if r2.get("left"):
            raise RuntimeError("the repeat run left processes in its slot")
        if not r2["ok"] or r2["digest"] != r["digest"]:
            out["reason"] = "the second run wrote different bytes"
            return out
    pool = [m["sql"] for m in q["pool"]]
    valid, why, apart = rules.judge(schema, q["query"], r["objs"], pool, orders)
    if not valid:
        out["reason"] = "invalid " + why[:200]
        return out
    eqs = q.get("eq", [])
    if eqs:
        eq_apart = rewrite_exposure(schema, q["query"], r["objs"], eqs, orders)
        out["eq_defects"] = [e["name"] for e, a in zip(eqs, eq_apart) if a]
    out["v"] = 1
    out["exposed_members"] = sum(apart)
    out["k"] = out["exposed_members"] / len(pool)
    out["p"] = 1 if all(apart) else 0
    return out


def aggregate(rows, weights):
    fam = {}
    for f in sorted(weights):
        rs = [r for r in rows if r["family"] == f]
        if rs:
            fam[f] = {
                "n": len(rs),
                "p": sum(r["p"] for r in rs) / len(rs),
                "k": sum(r["k"] for r in rs) / len(rs),
                "valid": sum(r["v"] for r in rs) / len(rs),
            }
    wsum = sum(weights[f] for f in fam)
    P = sum(weights[f] * fam[f]["p"] for f in fam) / wsum if wsum else 0.0
    K = sum(weights[f] * fam[f]["k"] for f in fam) / wsum if wsum else 0.0
    reasons = {}
    for r in rows:
        if r["v"] == 0:
            key = re.sub(r"db\d: ", "", r["reason"])[:90]
            reasons[key] = reasons.get(key, 0) + 1
    cpus = sorted(r["cpu"] for r in rows)
    return {
        "reward": round(P_SHARE * P + (1 - P_SHARE) * K, 4),
        "P": round(P, 4),
        "K": round(K, 4),
        "families": {
            f: {k: round(v, 4) if isinstance(v, float) else v for k, v in x.items()}
            for f, x in fam.items()
        },
        "questions": len(rows),
        "valid": sum(r["v"] for r in rows),
        "complete": sum(r["p"] for r in rows),
        "invalid_reasons": dict(sorted(reasons.items(), key=lambda x: -x[1])[:20]),
        "cpu_median": round(statistics.median(cpus), 3) if cpus else None,
        "cpu_max": round(cpus[-1], 3) if cpus else None,
        "eq_defects": sum(len(r["eq_defects"]) for r in rows),
        "check_errors": sum(1 for r in rows if r.get("check_error")),
        "processes_left": sum(r.get("left", 0) for r in rows),
    }


def check_manifest(manifest_path, prog):
    """Returns (status, detail): "ok", "special" (a non-regular entry was removed) or "lost" (no record, an unreadable
    record, or a listed file that did not arrive intact)."""
    try:
        with open(manifest_path, encoding="utf-8") as h:
            man = json.load(h)
        files = man["files"]
        removed = man.get("removed") or []
    except FileNotFoundError:
        return "lost", "no record of the program folder arrived"
    except Exception as e:
        return "lost", "the record of the program folder is unreadable: %s" % type(
            e
        ).__name__
    if removed:
        return "special", "not a regular file or folder: %s" % ", ".join(
            sorted(str(x) for x in removed)[:5]
        )
    for rel, meta in sorted(files.items()):
        p = os.path.join(prog, rel)
        if os.path.islink(p) or not os.path.isfile(p):
            return "lost", "%s did not arrive" % rel
        h = hashlib.sha256()
        size = 0
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                size += len(chunk)
        if size != meta["size"] or h.hexdigest() != meta["sha256"]:
            return "lost", "%s arrived changed" % rel
    return "ok", ""


def self_test(cases, schemas, core):
    """Run a known program through the run machinery on the first reference. Returns "" or what went wrong."""
    q = cases["questions"][0]
    sch = schemas[q["sid"]]
    try:
        if os.path.isdir(SELF_TEST_PROGRAM):
            shutil.rmtree(SELF_TEST_PROGRAM)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "witness.py"), "w") as h:
                h.write(_SELF_TEST)
            runner.install_program(d, SELF_TEST_PROGRAM)
        if not runner.become_subreaper():
            return "the self-test could not become a child subreaper"
        cur = json.dumps(sch["fixture"], indent=1) + "\n"
        r = runner.run(
            SELF_TEST_PROGRAM, "witness0", sch["ddl"], q["query"], cur, core=core
        )
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:200])
    if r.get("left") or not r["ok"] or r["objs"] != [{}]:
        return "the known program did not run cleanly: %s" % r.get("why")
    return ""


def raw_score(questions, rows):
    """Count complete reference pools before family weights or partial credit."""
    by_family = {}
    by_question = {row["qid"]: row for row in rows}
    for question in questions:
        family = by_family.setdefault(
            question["family"],
            {
                "references": {"passed": 0, "total": 0},
                "pool_members": {"passed": 0, "total": 0},
            },
        )
        row = by_question.get(question["qid"], {})
        family["references"]["total"] += 1
        family["references"]["passed"] += row.get("p", 0)
        family["pool_members"]["total"] += len(question["pool"])
        family["pool_members"]["passed"] += row.get("exposed_members", 0)
    passed = sum(family["references"]["passed"] for family in by_family.values())
    return {
        "score_raw": passed / len(questions),
        "components": by_family,
        "reward_formula": {
            "name": "weighted_pool_completion_and_exposure",
            "version": 1,
        },
    }


def clear_scores(log_dir):
    for name in ("reward.txt", "score_raw.json"):
        (Path(log_dir) / name).unlink(missing_ok=True)


def write(log_dir, reward, metrics, *, raw=None):
    directory = Path(log_dir)
    try:
        clear_scores(directory)
        if reward is not None and raw is None:
            raise ValueError("A reward requires a raw score")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "metrics.json").write_text(
            json.dumps(metrics, indent=1, sort_keys=True), encoding="utf-8"
        )
        if reward is not None:
            (directory / "score_raw.json").write_text(
                json.dumps(raw, indent=1, sort_keys=True) + "\n", encoding="utf-8"
            )
            (directory / "reward.txt").write_text(f"{reward:.4f}\n", encoding="utf-8")
    except BaseException:
        clear_scores(directory)
        raise


def _check_one(job):
    q, sch, gold = job["q"], job["schema"], job["gold"]
    schema = rules.Schema(sch["ddl"])
    orders = _orders(q)
    if not q["pool"] or not 1 <= len(gold) <= rules.MAX_DBS:
        return q["qid"] + ": empty pool or wrong number of reference databases"
    valid, why, apart = rules.judge(
        schema, q["query"], gold, [m["sql"] for m in q["pool"]], orders
    )
    if not valid:
        return q["qid"] + ": reference database invalid: " + why
    if not all(apart):
        return q["qid"] + ": %d pool members not exposed" % apart.count(False)
    if q.get("eq"):
        eq_apart = rewrite_exposure(schema, q["query"], gold, q["eq"], orders)
        if any(eq_apart):
            return q["qid"] + ": a sound rewrite differs on a reference database"
    return ""


def check_cases(cases_dir):
    cases, schemas = load_cases(cases_dir)
    with open(os.path.join(cases_dir, "gold.json"), encoding="utf-8") as h:
        gold = json.load(h)
    qs = cases["questions"]
    if not qs or not re.fullmatch(r"[0-9a-f]{32}", cases.get("canary", "")):
        sys.exit("cases.json: no references or no marker")
    fams = {q["family"] for q in qs}
    if not fams <= set(cases["weights"]):
        sys.exit("cases.json: a family without a weight")
    for q in qs:
        o = _orders(q)
        if (
            len(o) != 6
            or o[:2] != ("given", "reverse")
            or any(x not in rules.ALL_ORDERS for x in o)
        ):
            sys.exit("%s: load orders malformed" % q["qid"])
    jobs = [{"q": q, "schema": schemas[q["sid"]], "gold": gold[q["qid"]]} for q in qs]
    workers = max(1, min(8, os.cpu_count() or 1))
    ctx = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers, mp_context=ctx
    ) as ex:
        bad = [m for m in ex.map(_check_one, jobs, chunksize=4) if m]
    for m in bad:
        print(m, file=sys.stderr)
    if bad:
        sys.exit("%d of %d references failed the case check" % (len(bad), len(qs)))
    print("cases ok: %d references, %d families" % (len(qs), len(fams)))
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "--check-cases":
        return check_cases(argv[2])
    if len(argv) != 5:
        sys.exit(__doc__)
    cases_dir, prog, log_dir, manifest = argv[1:5]
    clear_scores(log_dir)
    t0 = time.time()
    cases, schemas = load_cases(cases_dir)
    status, detail = check_manifest(manifest, prog)
    if status == "lost":
        write(log_dir, None, {"delivery": status, "detail": detail})
        print("the program folder was not delivered intact: " + detail, file=sys.stderr)
        return 2
    base = {"delivery": status, "questions": len(cases["questions"])}
    ok, why = (
        (False, detail)
        if status == "special"
        else runner.static_check(prog, canary=cases["canary"])
    )
    if not ok:
        write(
            log_dir,
            0.0,
            dict(base, reward=0.0, static_check=why),
            raw=raw_score(cases["questions"], ()),
        )
        return 0
    cores = sorted(os.sched_getaffinity(0))
    trouble = self_test(cases, schemas, cores[0] if cores else None)
    if trouble:
        write(log_dir, None, dict(base, infrastructure=trouble))
        print("the run machinery failed its self-test: " + trouble, file=sys.stderr)
        return 2
    runner.install_program(prog, INSTALLED)
    twice = twice_sample(cases)
    workers = max(1, min(6, len(cores)))
    ctx = multiprocessing.get_context("spawn")
    slots = ctx.Queue()
    for i in range(workers):
        slots.put(i)
    jobs = [
        {
            "q": q,
            "schema": schemas[q["sid"]],
            "program": INSTALLED,
            "twice": q["qid"] in twice,
        }
        for q in cases["questions"]
    ]
    try:
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=workers,
            mp_context=ctx,
            initializer=_init,
            initargs=(slots, cores),
        ) as ex:
            rows = list(ex.map(score_one, jobs, chunksize=1))
    except Exception as exc:
        write(
            log_dir,
            None,
            dict(base, infrastructure=f"{type(exc).__name__}: {str(exc)[:200]}"),
        )
        return 2
    agg = aggregate(rows, cases["weights"])
    metrics = dict(
        base,
        static_check="ok",
        seconds=round(time.time() - t0, 1),
        **agg,
        rows=sorted(rows, key=lambda r: r["qid"]),
    )
    print(
        json.dumps({k: v for k, v in metrics.items() if k != "rows"}, indent=1),
        flush=True,
    )
    write(log_dir, agg["reward"], metrics, raw=raw_score(cases["questions"], rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
