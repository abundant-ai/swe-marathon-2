"""Check the delivered Noir checker against nargo check 1.0.0's recorded diagnostics.

Reads only /tests and the delivered folder /app/rebuild. Writes reward.txt, score_raw.json
and metrics.json to /logs/verifier. A fault of this checking program or its machine writes
no reward and exits with status 2.
"""

import gzip
import hashlib
import json
import os
import shutil
import stat
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verifier import runner, score

TESTS = os.path.dirname(os.path.abspath(__file__))
REBUILD = "/app/rebuild"
OUT = "/logs/verifier"
LANES = 6
EXEC_MANIFEST = ".delivered-modes.json"
SEAL_FILE = ".oracle-seal"


class Fault(Exception):
    """A fault of the checking side; no reward is written."""


def load_units():
    path = os.path.join(TESTS, "private", "units.jsonl.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        units = [json.loads(line) for line in f if line.strip()]
    with open(os.path.join(TESTS, "verifier", "expected.json")) as f:
        fixed = json.load(f)
    counts = {}
    for u in units:
        n = (
            sum(len(g) for g in u["gold"])
            if u["shape"] == "session"
            else len(u["gold"])
        )
        counts[u["family"]] = counts.get(u["family"], 0) + n
    if counts != fixed["gold"] or len(units) != fixed["units"]:
        raise Fault("the private cases do not match their fixed counts")
    return units, fixed["gold"]


def seal_matches():
    path = os.path.join(REBUILD, SEAL_FILE)
    if not os.path.isfile(path) or os.path.islink(path):
        return False
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read(4096).strip()).hexdigest()
    with open(os.path.join(TESTS, "verifier", "seal.sha256")) as f:
        return digest == f.read().strip()


def _looks_executable(path):
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head.startswith(b"#!") or head == b"\x7fELF"


def settle_tree():
    """Make the delivered folder root-owned and read-only, and give back its exec bits.

    The collect step records which files were executable; without that record (a regrade
    from stored files, whose modes are lost), a file that starts with #! or an ELF header
    is taken as executable.
    """
    if not os.path.isdir(REBUILD) or os.path.islink(REBUILD):
        return False
    modes = {}
    mpath = os.path.join(REBUILD, EXEC_MANIFEST)
    if os.path.isfile(mpath) and not os.path.islink(mpath):
        try:
            with open(mpath) as f:
                modes = {
                    k: int(v) for k, v in json.load(f).get("executable", {}).items()
                }
        except (ValueError, OSError, AttributeError, TypeError):
            modes = {}
    for dp, dns, fns in os.walk(REBUILD):
        for n in dns + fns:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                target = os.path.realpath(p)
                if not (target == REBUILD or target.startswith(REBUILD + "/")):
                    os.unlink(p)
                continue
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                os.unlink(p)
                continue
            os.lchown(p, 0, 0)
            if stat.S_ISDIR(st.st_mode):
                os.chmod(p, 0o755)
                continue
            rel = os.path.relpath(p, REBUILD)
            execute = bool(modes.get(rel)) if modes else _looks_executable(p)
            os.chmod(p, 0o755 if execute or st.st_mode & 0o111 else 0o644)
    os.chown(REBUILD, 0, 0)
    os.chmod(REBUILD, 0o755)
    return True


def preflight():
    """The machine's own check: a lane user can run a program in a fresh folder."""
    for lane in range(LANES):
        base, _pkg, _home, _tmp = runner.prepare_folder(
            "preflight", lane, {"x.txt": "x\n"}
        )
        shutil.rmtree(base, ignore_errors=True)
        runner.lane_user(lane)
    if not os.access("/app/stdlib/lib.nr", os.R_OK):
        raise Fault("the shipped standard library is missing")


def grade(units, oracle_group):
    families = {f: score.new_family() for f in score.WEIGHTS}
    detail = []
    extra = (oracle_group,) if oracle_group is not None else ()

    def one(job):
        lane, u = job
        if u["shape"] == "session":
            outs = runner.run_session(u["id"], lane, u["package"], u["steps"], extra)
            return u, outs
        try:
            return u, runner.run_package(u["id"], lane, u["package"], extra)
        except runner.RunFailed:
            return u, None

    jobs = [(i % LANES, u) for i, u in enumerate(units)]
    lanes = [[j for j in jobs if j[0] == k] for k in range(LANES)]

    def lane_work(js):
        return [one(j) for j in js]

    with ThreadPoolExecutor(LANES) as ex:
        results = [r for rs in ex.map(lane_work, lanes) for r in rs]
    for u, out in results:
        fam = families[u["family"]]
        if u["shape"] == "session":
            for gold, cand in zip(u["gold"], out):
                score.add_unit(fam, u["family"], gold, cand, cand is None, not gold)
            detail.append(
                {
                    "id": u["id"],
                    "checks": len(u["gold"]),
                    "answered": sum(o is not None for o in out),
                }
            )
        else:
            score.add_unit(
                fam, u["family"], u["gold"], out, out is None, u["shape"] == "clean"
            )
            if out is None:
                detail.append({"id": u["id"], "failed": True})
    return families, detail


def write_results(families, expected, oracle, detail):
    rew, fscores = score.reward(families, expected)
    units = sum(f["units"] for f in families.values())
    exact = sum(f["units_exact"] for f in families.values())
    raw = {
        "score_raw": exact / units if units else 0.0,
        "score_raw_definition": "units whose reported diagnostics equal the expected ones exactly, over all units",
        "formula": score.FORMULA,
        "formula_version": score.FORMULA_VERSION,
        "reward": rew,
        "weights": score.WEIGHTS,
        "tier_credit": dict(score.TIERS),
        "false_report_charge": score.FALSE_REPORT_CHARGE,
        "families": {
            f: {
                "weight": score.WEIGHTS[f],
                "expected": expected[f],
                "units": t["units"],
                "units_exact": t["units_exact"],
                "failed_runs": t["failed_runs"],
                "credit": round(t["credit"], 6),
                "tiers": t["tiers"],
                "false_reports": t["false_reports"],
                "charged_false_reports": t["charged_false_reports"],
                "clean_units": t["clean_units"],
                "clean_units_with_reports": t["clean_units_with_reports"],
                "score": fscores[f],
            }
            for f, t in families.items()
        },
        "diagnostics_expected": sum(expected.values()),
        "diagnostics_exact": sum(t["tiers"]["column"] for t in families.values()),
        "units": units,
        "units_exact": exact,
        "reference_mode": oracle,
    }
    clean = sum(t["clean_units"] for t in families.values())
    noisy = sum(t["clean_units_with_reports"] for t in families.values())
    metrics = {
        "reward": rew,
        "family_scores": fscores,
        "clean_false_report_rate": noisy / clean if clean else 0.0,
        "failed_runs": sum(t["failed_runs"] for t in families.values()),
        "failures": detail[:200],
    }
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "score_raw.json"), "w") as f:
        json.dump(raw, f, indent=1, sort_keys=True)
    with open(os.path.join(OUT, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1, sort_keys=True)
    with open(os.path.join(OUT, "reward.txt"), "w") as f:
        f.write(f"{rew:.6f}\n")
    return rew


def main():
    try:
        units, expected = load_units()
        preflight()
        delivered = settle_tree()
        oracle = delivered and seal_matches()
        group = None
        if oracle:
            import grp

            group = grp.getgrnam("nargoref").gr_gid
        if delivered:
            families, detail = grade(units, group)
        else:
            families = {f: score.new_family() for f in score.WEIGHTS}
            for u in units:
                golds = u["gold"] if u["shape"] == "session" else [u["gold"]]
                for g in golds:
                    score.add_unit(
                        families[u["family"]], u["family"], g, None, True, not g
                    )
            detail = [{"id": "all", "failed": True, "why": "no /app/rebuild folder"}]
        rew = write_results(families, expected, oracle, detail)
        print(f"reward {rew:.6f}")
        return 0
    except Exception:  # noqa: BLE001 - any fault here is the checking side's, never a score
        traceback.print_exc()
        print("checking fault: no reward written", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
