#!/usr/bin/env python3
"""Turn the recordings into the graded dataset: which cases are graded and, per case, which
outputs are compared.

    package.py <manifest.jsonl> <rec_dir> <xarch.jsonl> <out_dir>

Inputs: the bundle manifest, the extracted amd64 recording (record.py: records.jsonl, <id>/r1,
r2, rt) and the arm64 cross-check (xarch_check.py). Rules:
  - drop a case if its exit code is not stable (r1 vs r2, vs 4 threads, vs arm64), if the gold
    crashed (signal) or timed out, or if it is in a feature group's DROP notes (already removed);
  - per output (each file, and stdout): grade it only if it is text, byte-stable r1 vs r2 after
    masking, and passes compare.py r1 vs the 4-thread run and r1 vs arm64;
  - grade the streams of every ccx run (stdout on its message blocks, even when there are none);
    drop a case where one of them is not stable;
  - drop a case whose graded outputs are empty (only the exit code would be checked: a program
    that does nothing could pass it).
Writes <out_dir>/cases.jsonl ({"id", "set", "family", "rc", "graded": [names], "kinds": {...}})
and <out_dir>/report.json (counts per family and why cases/outputs were dropped).
"""
import argparse, collections, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import compare, gradable_binary, is_binary, is_stream, output_kind  # noqa: E402

CRASH = {-6, -11, 134, 139}
MAX_GOLD_SECONDS = 20.0   # graded runs are stopped after 120 s: keep at least 6x headroom
# Not graded: the SPOOLES library's own log (a rebuild may not use SPOOLES), the iteration
# residuals in .cvg and the iteration counts in .sta (both depend on the solver's internals), and
# the undocumented .12d file.
NOT_GRADED_NAMES = {"spooles.out"}
NOT_GRADED_SUFFIXES = (".cvg", ".12d", ".sta", ".fcv")
PRIVATE_SUFFIXES = (".rout", ".rin", ".eig")   # restart and eigenmode files: the program's own format


def is_cgx(case):
    return any("cgx" in s for s in case.get("steps", []))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path); ap.add_argument("rec", type=Path)
    ap.add_argument("xarch", type=Path); ap.add_argument("out", type=Path)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    cases = {c["id"]: c for c in map(json.loads, a.manifest.read_text().splitlines())}
    recs = {r["id"]: r for r in map(json.loads, (a.rec / "records.jsonl").read_text().splitlines())}
    xarch = {r["id"]: r for r in map(json.loads, a.xarch.read_text().splitlines())} if a.xarch.exists() else {}
    why = collections.Counter(); out_why = collections.Counter()
    fam = collections.defaultdict(lambda: {"cases": 0, "graded": 0, "outputs": 0})
    kept = []
    for cid, case in cases.items():
        # scoring family = case set (16 families with gui and fresh); the fine label is kept as subfamily
        f = case.get("set") or case.get("family")
        sub = case.get("family", f)
        fam[f]["cases"] += 1
        r = recs.get(cid)
        if r is None:
            why["not recorded"] += 1; continue
        x = xarch.get(cid, {})
        if r["rc"] in CRASH or r["rc"] < 0:
            why["gold crash"] += 1; continue
        if r["rc"] == 124:
            why["timeout"] += 1; continue
        if r.get("time", 0) > MAX_GOLD_SECONDS:
            why[f"gold slower than {MAX_GOLD_SECONDS:.0f} s"] += 1; continue
        if (not r["stable"].get("rc", True) or not r.get("threads_tol", r.get("threads", {})).get("rc", True)
                or not r.get("alt_tol", {}).get("rc", True) or not x.get("rc_same", True)):
            why["exit code unstable"] += 1; continue
        d = a.rec / cid
        graded, kinds = [], {}
        for name in sorted(n for n in r["stable"] if n not in ("rc", "file_set")):
            if not is_stream(name) and (name in NOT_GRADED_NAMES or name.endswith(NOT_GRADED_SUFFIXES + PRIVATE_SUFFIXES)):
                out_why["not graded by rule (solver logs)"] += 1; continue
            if name in r.get("empty", []):
                out_why["empty file (created, never written)"] += 1; continue
            p = d / "r1" / name
            if p.exists():
                data = p.read_bytes()
                if is_binary(data) and not gradable_binary(name, data):
                    out_why["binary"] += 1; continue
            elif "threads_tol" in r or "alt_tol" in r:
                # outputs not kept: text outputs are exactly those with a tolerance verdict
                if name not in r.get("threads_tol", r.get("alt_tol", {})):
                    out_why["binary"] += 1; continue
                data = None
            else:
                out_why["missing in recording"] += 1; continue
            if not r["stable"][name]:
                out_why["unstable r1 vs r2"] += 1; continue
            kind = output_kind(name, case)
            if "threads_tol" in r:          # verdict computed in the recording container
                if not r["threads_tol"].get(name, True):
                    out_why["differs with 4 threads"] += 1; continue
            elif not r.get("threads", {}).get(name, True):
                t = d / "rt" / name
                if not t.exists() or not compare(name, data, t.read_bytes(), kind)[0]:
                    out_why["differs with 4 threads"] += 1; continue
            if not r.get("alt_tol", {}).get(name, True):
                out_why["differs in the alternative build"] += 1; continue
            xf = x.get("files", {}).get(name)
            if xf is not None and not xf[0]:
                out_why["differs on arm64"] += 1; continue
            graded.append(name)
            kinds[name] = kind
        # every ccx run's streams are graded (its messages; also when there are none, so that a
        # message the gold does not print fails): a case where one is unstable is dropped
        runs = [k for k, s_ in enumerate(case.get("steps", [{}])) if "copy" not in s_]
        need = [n for k in runs if "cgx" not in case.get("steps", [{}])[k]
                for n in ((["stdout", "stderr"]) if k == runs[-1] else [f"stdout@{k}", f"stderr@{k}", f"rc@{k}"])]
        if [n for n in need if n not in graded]:
            why["a ccx stream unstable"] += 1; continue
        # the exit codes and a stream that may stay empty do not make a case worth grading alone
        if not [n for n in graded if not (n.split("@")[0] == "stderr" or n.startswith("rc@"))]:
            why["nothing to grade but the exit code"] += 1; continue
        kept.append({**{k: v for k, v in case.items() if k not in ("family",)}, "family": f, "subfamily": sub,
                     "rc": r["rc"], "graded": graded, "kinds": kinds})
        fam[f]["graded"] += 1; fam[f]["outputs"] += len(graded)
    with open(a.out / "cases.jsonl", "w") as fh:
        for k in kept:
            fh.write(json.dumps(k) + "\n")
    rep = {"cases": len(cases), "graded": len(kept), "dropped": dict(why), "outputs_dropped": dict(out_why),
           "families": fam}
    (a.out / "report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v for k, v in rep.items() if k != "families"}, indent=1))
    for k, v in sorted(fam.items()):
        print(f"  {k:28s} {v['graded']:5d}/{v['cases']:5d} cases, {v['outputs']} outputs")


if __name__ == "__main__":
    main()
