"""python -m infer SURVEY_DIR OUT_JSON [--work DIR] [--only a,b] [--redo a,b] [--cap-min 60]

Runs the measurement pipeline as a chain of stages. Each stage writes
`<work>/<name>.json`, and a rerun with the same work dir loads finished
stages instead of recomputing them (`--redo` forces named stages). The work
dir defaults to `$WORK`, or `<OUT_JSON dir>/infer_work` when that is unset.

Stage registry (in order; a stage whose module is not there yet is logged
as pending and skipped, and so is everything that depends on it):

    index      io.build_index                       index.json
    detect     chequer + pose on every still and    detect.json
               the clip mean frames (Pool(2))
    frames     frames.kitchen / units / clip_frames frames.json
    units      units.run(ctx)                       units.json
    closeup    closeup.run(ctx)                     closeup.json
    clips      clips.run(ctx)                       clips.json
    constants  constants.run(ctx)                   constants.json
    kitchen    kitchen.run(ctx)                     kitchen.json
    rules      rules.run(ctx)                       rules.json
    emit       emit.run(ctx)                        emit.json -> OUT_JSON

A later module plugs in by defining `run(ctx) -> dict` (JSON-ready). ctx
gives: ctx.survey (Path), ctx.work (Path), ctx.index (dict), ctx.get(name)
(another stage's output), ctx.pool (a shared multiprocessing.Pool(2)),
ctx.log(msg), ctx.remaining() (seconds before the cap).

`timing.json` in the work dir records each stage's seconds and status
({"stages": [{"name", "status": "done" | "cached" | "pending" | "failed",
"s"}], "total_s"}). The whole run aborts with exit 3 when it reaches the cap
(60 min by default).
"""

from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import argparse
import importlib
import importlib.util
import json
import signal
import sys
import time
import traceback
from multiprocessing import Pool
from pathlib import Path

from . import chequer, frames, io


class CapReached(Exception):
    pass


# ------------------------------------------------------------------ detect stage


def stage_detect(ctx):
    idx = ctx.index
    jobs = []
    for u in idx["units"].values():
        jobs += [(r, "unit") for r in u["photos"]]
    jobs += [(r, "kitchen") for r in idx["kitchen"]["photos"]]
    jobs += [(r, "practice") for r in idx["practice"]["photos"]]
    jobs += [(c["rel"], "clip") for c in idx["clips"]]
    part = ctx.work / "detect.partial.json"
    done = {}
    if part.exists():
        done = json.loads(part.read_text())
    todo = [(r, k, str(ctx.survey), io.K_of(idx, r)) for r, k in jobs if r not in done]
    ctx.log(f"detect: {len(jobs)} images, {len(todo)} to do")
    for n, (rel, dets, s, err) in enumerate(
        ctx.pool.imap_unordered(chequer.detect_file, todo, chunksize=1), 1
    ):
        done[rel] = {"dets": dets, "s": s, "err": err}
        if n % 20 == 0:
            part.write_text(json.dumps(done))
    part.write_text(json.dumps(done))
    out = {"images": {r: done[r] for r, _ in jobs}, "kinds": {r: k for r, k in jobs}}
    return out


def stage_frames(ctx):
    det = ctx.get("detect")["images"]
    dets = {r: v["dets"] for r, v in det.items()}
    idx = ctx.index
    k = idx["kitchen"]
    cams = {r: io.K_of(idx, r) for r in k["photos"]}
    out = {
        "kitchen": frames.kitchen(dets, cams, k["datum_mat"], k["photos"]),
        "units": frames.units(dets, idx),
        "clips": frames.clip_frames(
            {c["rel"]: dets.get(c["rel"], []) for c in idx["clips"]}
        ),
        "practice": frames.clip_frames(
            {r: dets.get(r, []) for r in idx["practice"]["photos"]}
        ),
    }
    return out


# ------------------------------------------------------------------ registry


def _module_stage(modname):
    def fn(ctx):
        mod = importlib.import_module(f".{modname}", __package__)
        return mod.run(ctx)

    fn.module = modname
    return fn


STAGES = [
    ("index", lambda ctx: io.build_index(ctx.survey), ()),
    ("detect", stage_detect, ("index",)),
    ("frames", stage_frames, ("detect",)),
    ("units", _module_stage("units"), ("frames",)),
    ("closeup", _module_stage("closeup"), ("frames", "units")),
    ("clips", _module_stage("clips"), ("frames", "units", "closeup")),
    ("constants", _module_stage("constants"), ("units", "closeup", "clips")),
    ("kitchen", _module_stage("kitchen"), ("frames", "constants")),
    ("rules", _module_stage("rules"), ("units", "clips", "constants", "kitchen")),
    ("emit", _module_stage("emit"), ("constants", "rules", "kitchen")),
]


def _available(fn) -> bool:
    mod = getattr(fn, "module", None)
    if mod is None:
        return True
    return importlib.util.find_spec(f"{__package__}.{mod}") is not None


class Ctx:
    def __init__(self, survey, work, pool, t0, cap_s):
        self.survey, self.work, self.pool = survey, work, pool
        self.t0, self.cap_s = t0, cap_s
        self.results = {}
        self.index = None

    def get(self, name):
        if name not in self.results:
            p = self.work / f"{name}.json"
            if not p.exists():
                raise KeyError(f"stage {name} has no output")
            self.results[name] = json.loads(p.read_text())
        return self.results[name]

    def remaining(self) -> float:
        return self.cap_s - (time.time() - self.t0)

    def log(self, msg):
        print(
            f"[infer {time.time() - self.t0:7.1f}s] {msg}", file=sys.stderr, flush=True
        )


def _on_alarm(signum, frame):
    raise CapReached("time cap reached")


def run(survey, out, work, only=None, redo=(), cap_min=60.0):
    survey, out, work = Path(survey), Path(out), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cap_s = cap_min * 60
    timing = {"stages": [], "total_s": None, "cap_min": cap_min}
    signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(int(cap_s))
    status = {}
    code = 0
    with Pool(2) as pool:
        ctx = Ctx(survey, work, pool, t0, cap_s)
        try:
            for name, fn, deps in STAGES:
                if only and name not in only:
                    # outputs on disk stay usable by later stages (ctx.get loads them)
                    status[name] = (
                        "cached" if (work / f"{name}.json").exists() else "skipped"
                    )
                    if name == "index" and status[name] == "cached":
                        ctx.index = ctx.get("index")
                    continue
                ts = time.time()
                p = work / f"{name}.json"
                if any(
                    status.get(d) in ("pending", "failed", "skipped")
                    and not (work / f"{d}.json").exists()
                    for d in deps
                ):
                    status[name] = "pending"
                    ctx.log(
                        f"{name}: waits on {[d for d in deps if status.get(d) != 'done' and status.get(d) != 'cached']}"
                    )
                elif not _available(fn):
                    status[name] = "pending"
                    ctx.log(f"{name}: module not written yet")
                elif p.exists() and name not in redo:
                    status[name] = "cached"
                    ctx.results[name] = json.loads(p.read_text())
                else:
                    ctx.log(f"{name}: start")
                    try:
                        res = fn(ctx)
                        p.write_text(json.dumps(res, indent=1, default=float))
                        ctx.results[name] = res
                        status[name] = "done"
                    except CapReached:
                        raise
                    except Exception:  # noqa: BLE001
                        status[name] = "failed"
                        ctx.log(f"{name}: FAILED\n{traceback.format_exc()}")
                        code = 2
                if name == "index" and status[name] in ("done", "cached"):
                    ctx.index = ctx.get("index")
                dt = round(time.time() - ts, 2)
                timing["stages"].append({"name": name, "status": status[name], "s": dt})
                ctx.log(f"{name}: {status[name]} ({dt} s)")
                (work / "timing.json").write_text(json.dumps(timing, indent=1))
        except CapReached:
            ctx.log(f"ABORT: {cap_min:.0f} min cap reached")
            timing["stages"].append(
                {"name": "ABORT", "status": "cap", "s": round(time.time() - t0, 1)}
            )
            (work / "timing.json").write_text(json.dumps(timing, indent=1))
            pool.terminate()
            return 3
        finally:
            signal.alarm(0)
    timing["total_s"] = round(time.time() - t0, 1)
    (work / "timing.json").write_text(json.dumps(timing, indent=1))
    # the measured twin parameters for infer.install
    if status.get("emit") in ("done", "cached"):
        res = json.loads((work / "emit.json").read_text())
    else:
        res = {"error": "emit did not run", "stages": status}
        code = code or 2
    out.write_text(json.dumps(res, indent=1, default=float))
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m infer")
    ap.add_argument("survey")
    ap.add_argument("out")
    ap.add_argument("--work", default=os.environ.get("WORK"))
    ap.add_argument("--only", default="")
    ap.add_argument("--redo", default="")
    ap.add_argument("--cap-min", type=float, default=60.0)
    a = ap.parse_args(argv)
    work = a.work or str(Path(a.out).resolve().parent / "infer_work")
    only = set(filter(None, a.only.split(",")))
    redo = set(filter(None, a.redo.split(",")))
    return run(a.survey, a.out, work, only=only, redo=redo, cap_min=a.cap_min)


if __name__ == "__main__":
    sys.exit(main())
