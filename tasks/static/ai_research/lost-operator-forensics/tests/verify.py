"""Grade a reconstructed plasticity operator against the lost original.

A sandboxed child process trains held-out networks with the submitted /app/op.py and reports
the full state whenever the operator acts. The grader mirrors that run step for step and, at
each step where the original operator would act, applies the original rule to the mirror's
state (the candidate's own trajectory) to get the reference outcome. Nothing flows back to the
candidate, and a mistake at one event does not make later events unscorable.

Every scheduled event of the original operator (one per firing layer) is scored in [0, 1]:

    event = J' * S * (0.6 + 0.25 * B + 0.15 * H),   J' = J if J == 1 else J / 2

    J  Jaccard overlap of the replaced unit sets (1 when both are empty)
    S  match of the layer's top 40 singular values after the event: the fraction of the
       ranks the true operator capped that agree within TOL_CAPPED relative (halved unless
       all of them agree), times the fraction of the other ranks that fall within 3 % of the
       range the original reaches over several redraws of the replaced rows
    B  1 when the next-layer bias moved by the replaced units' stored mean contribution
       (to within 8 % of the largest shift)
    H  1 when outgoing weights, the replaced units' biases and their Adam moments are zero

An imperfect unit set therefore costs at least half the event, so a candidate with the wrong
budget, threshold or score loses most of every event it gets wrong.

A layer the candidate fires when the original does not adds one event that scores 0.
A step that changes any state the original would leave alone (outside the layers that act,
or outside the replaced units' rows and columns of the biases, outgoing weights and moments)
ends the run, and the events left in it score 0.
The reward is the mean over the held-out networks of (sum of event scores / event count).
"""

from __future__ import annotations

import os

# pin the BLAS thread pools before numpy loads, whatever the image environment says
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_var] = "1"

import hashlib
import json
import math
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import numpy as np
import wire
from hidden_op import Operator
from stream import BATCH, N_POINTS, STEPS_PER_TASK, Adam, Net, make_inputs, task_labels

NOBODY = 65534
# author-only local mode: python verify.py --local SUBMISSION OUT_DIR (no privilege drop)
LOCAL = len(sys.argv) == 4 and sys.argv[1] == "--local"
if LOCAL:
    PUBLIC = HERE
    SUBMISSION = Path(sys.argv[2]).resolve()
    LOGS = Path(sys.argv[3]).resolve()
    CAND_DIR = LOGS / "cand"
else:
    PUBLIC = Path("/opt/lof")
    SUBMISSION = Path("/app/op.py")
    LOGS = Path("/logs/verifier")
    CAND_DIR = PUBLIC / "cand"

# held-out runs: (width, depth, net seed, operator seed, tasks)
RUNS = [
    (160, 2, 29, 529, 48),
    (112, 5, 13, 513, 48),
    (96, 6, 83, 583, 48),
]
TOP = 40
# 1.5 times the worst relative cap miss over the corners of the (CAPG, CAPP) box that
# exhibit 06 allows when read to +-2 px (scripts/derive_constants.py, noise seeds 0-5)
TOL_CAPPED = 0.0033
TOL_FREE = 0.03
TOL_BIAS = 0.08
RUN_SECONDS = 1500
# alternative re-initialisation draws used to decide which ranks the original capped no
# matter how the replaced rows were redrawn, and the range the uncapped ranks can take
REDRAWS = 8
# a rank counts as capped only when its value before the cap clears the cap by this much
# under every draw, so a rank that sits on the cap is not held to TOL_CAPPED
CAP_MARGIN = 0.01
CHILD_MEMORY = 2 << 30


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def spectrum_score(w_cand, s_true, capped, s_lo, s_hi) -> tuple:
    """Spectrum match after an event, and the worst relative miss on the ranks the original
    capped (reported for calibration only).

    The top singular values split into the ranks the original capped with room to spare
    under every redraw of the replaced rows and the rest. S is the fraction of capped ranks
    within TOL_CAPPED times the fraction of the others within TOL_FREE of the range
    [s_lo, s_hi] the original reached over the redraws, where an empty group counts as 1.
    Scoring the groups separately keeps a wrong cap from hiding behind the many ranks that
    no cap touches, and halving an inexact capped group, as J' does for selections, keeps a
    cap that is right only on the lower ranks from collecting most of the credit. A rank
    whose capping depends on the random redraw is held only to TOL_FREE, because the
    candidate does not have to reproduce the original's draws."""
    if not np.all(np.isfinite(w_cand)):
        return 0.0, 1.0
    try:
        s_c = np.linalg.svd(w_cand, compute_uv=False)
    except np.linalg.LinAlgError:
        return 0.0, 1.0
    k = min(TOP, len(s_true))
    s_t, s_c, capped = s_true[:k], s_c[:k], capped[:k]
    rel = np.abs(s_c - s_t) / s_t
    worst = float(np.max(rel[capped], initial=0.0))
    s_cap = float(np.mean(rel[capped] <= TOL_CAPPED)) if capped.any() else 1.0
    if s_cap < 1.0:
        s_cap /= 2
    ok = (s_c >= s_lo[:k] * (1 - TOL_FREE)) & (s_c <= s_hi[:k] * (1 + TOL_FREE))
    s_free = float(np.mean(ok[~capped])) if (~capped).any() else 1.0
    return s_cap * s_free, worst


def score_layer(i, sel_true, cand_units, arrays, pre, ref) -> dict:
    s_true, capped, s_lo, s_hi = ref
    a, b = set(sel_true), set(cand_units)
    J = jaccard(a, b)
    need = [f"W{i}", f"b{i}", f"W{i + 1}", f"b{i + 1}"] + [
        f"{x}.{k}" for x in "mv" for k in (f"W{i}", f"b{i}", f"W{i + 1}")
    ]
    shapes_ok = (
        all(n in arrays for n in need)
        and arrays[f"W{i}"].shape == pre["W_in"].shape
        and arrays[f"W{i + 1}"].shape == pre["W_next"].shape
        and arrays[f"b{i + 1}"].shape == pre["b_next"].shape
        and arrays[f"b{i}"].shape == (pre["W_in"].shape[0],)
    )
    if not shapes_ok:
        return {"J": J, "S": 0.0, "B": 0.0, "H": 0.0, "score": 0.0}
    S, cap_err = spectrum_score(arrays[f"W{i}"], s_true, capped, s_lo, s_hi)
    units = sorted(b)
    shift = (
        pre["W_next"][:, units] @ pre["f"][units]
        if units
        else np.zeros_like(pre["b_next"])
    )
    expected = pre["b_next"] + shift
    scale = float(np.max(np.abs(shift), initial=0.0))
    with np.errstate(all="ignore"):
        miss = float(np.max(np.abs(arrays[f"b{i + 1}"] - expected)))
    B = float(math.isfinite(miss) and miss <= TOL_BIAS * scale + 1e-8)
    if units:
        zero = [
            arrays[f"W{i + 1}"][:, units],
            arrays[f"b{i}"][units],
            arrays[f"m.W{i}"][units],
            arrays[f"v.W{i}"][units],
            arrays[f"m.b{i}"][units],
            arrays[f"v.b{i}"][units],
            arrays[f"m.W{i + 1}"][:, units],
            arrays[f"v.W{i + 1}"][:, units],
        ]
        H = float(all(np.all(z == 0.0) for z in zero))
    else:
        H = 1.0
    return {
        "J": J,
        "S": S,
        "B": B,
        "H": H,
        "score": (J if J == 1.0 else 0.5 * J) * S * (0.6 + 0.25 * B + 0.15 * H),
        "cap_err": cap_err,
        "bias_err": miss / scale if scale > 0 and math.isfinite(miss) else 0.0,
    }


def scheduled_events(depth: int, steps: int) -> int:
    op = Operator.__new__(Operator)
    op.depth = depth
    return sum(
        len([t for t in range(1, steps + 1) if op.fires(i, t)]) for i in range(depth)
    )


def state_digest(net, opt, keys) -> str:
    h = hashlib.blake2b(digest_size=16)
    params = net.params()
    for k in keys:
        for arr in (params[k], opt.m[k], opt.v[k]):
            h.update(np.ascontiguousarray(arr, dtype=np.float64).tobytes())
    return h.hexdigest()


class Stop(Exception):
    pass


def limit_child() -> None:
    """Runs in the candidate process after the privilege drop: bound its memory and, in the
    real grader, the number of processes the sandbox user may own."""
    resource.setrlimit(resource.RLIMIT_AS, (CHILD_MEMORY, CHILD_MEMORY))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not LOCAL:
        resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))


def kill_sandbox_user() -> None:
    """Kill anything still running as the sandbox user (real grader only), so nothing a
    candidate leaves behind outlives its run."""
    if LOCAL:
        return
    for _ in range(3):
        found = False
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                status = (entry / "status").read_text()
            except OSError:
                continue
            uid = next(
                (ln.split()[1] for ln in status.splitlines() if ln.startswith("Uid:")),
                None,
            )
            if uid == str(NOBODY):
                found = True
                try:
                    os.kill(int(entry.name), signal.SIGKILL)
                except OSError:
                    pass
        if not found:
            return
        time.sleep(0.2)


def check_secrecy() -> None:
    """Refuse to grade if the sandbox user could read the original operator."""
    os.chmod(HERE, 0o700)
    shutil.rmtree(HERE / "__pycache__", ignore_errors=True)
    for f in HERE.iterdir():
        if f.is_file():
            os.chmod(f, 0o600 if f.suffix == ".py" else 0o700)
    probe = subprocess.run(
        [sys.executable, "-I", "-c", f"open({str(HERE / 'hidden_op.py')!r}).read()"],
        user=NOBODY,
        group=NOBODY,
        extra_groups=[],
        cwd="/",
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        timeout=60,
        check=False,
    )
    if probe.returncode == 0:
        raise SystemExit(
            "the sandbox user can read the grader's files; refusing to grade"
        )


def run_one(cfg, cand_dir: Path, log_path: Path) -> dict:
    """Mirror the candidate's training run and judge each of its events against the original.

    The grader trains its own copy of the network in lockstep with the candidate process.
    At every step where the original operator would act, it applies the original rule to the
    mirror's current state (the candidate's own trajectory, not the original's), records what
    the original would have produced, then puts the mirror back to whatever the candidate
    actually produced. The original's unit statistics follow the candidate's trajectory too,
    including which units the candidate really replaced. Its replacement carry, cumulative
    count and regime advance by what the original itself would have replaced on the
    candidate's state, so the reference schedule does not depend on the candidate's choices.
    One wrong event does not make later events unscorable, and the candidate never sees a
    single bit of the original's output.
    """
    width, depth, seed, op_seed, n_tasks = cfg
    steps = n_tasks * STEPS_PER_TASK
    n_sched = scheduled_events(depth, steps)
    rows, extras, error = [], 0, None

    net = Net(width, depth, seed=seed)
    init = net.state()
    opt = Adam(net)
    op = Operator(net, init, opt, seed=op_seed)
    keys = list(net.params().keys())
    shapes = {k: v.shape for k, v in net.params().items()}

    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/tmp",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    log = open(log_path, "wb")  # noqa: SIM115 - closed in the finally block below
    drop = {} if LOCAL else {"user": NOBODY, "group": NOBODY, "extra_groups": []}
    child = subprocess.Popen(
        [sys.executable, "-I", "-B", str(PUBLIC / "child.py"), str(cand_dir)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log,
        env=env,
        cwd=tempfile.gettempdir(),
        close_fds=True,
        start_new_session=True,
        preexec_fn=limit_child,  # noqa: PLW1509 - the grader runs no threads
        **drop,
    )
    from_child = child.stdout.fileno()
    deadline = time.monotonic() + RUN_SECONDS
    pending: list = []

    def next_message():
        if not pending:
            pending.append(wire.recv(from_child, deadline))
        meta, _ = pending[0]
        if not isinstance(meta, dict):
            raise Stop("malformed message from the candidate process")
        if "error" in meta:
            raise Stop(f"candidate raised\n{str(meta['error'])[:4000]}")
        return pending[0]

    def touched_snapshot(i):
        names = [f"W{i}", f"b{i}", f"W{i + 1}", f"b{i + 1}"]
        params = net.params()
        return {k: (params[k].copy(), opt.m[k].copy(), opt.v[k].copy()) for k in names}

    def restore(snap):
        params = net.params()
        for k, (p, m, v) in snap.items():
            params[k][...] = p
            opt.m[k] = m.copy()
            opt.v[k] = v.copy()

    def footprint(acting: dict) -> dict:
        """Where an event may change the state: for each acting layer i with replaced units
        U, all of W_i and b_{i+1}, and b_i[U], W_{i+1}[:, U] with the moments of those rows
        and columns. Every other entry has to come back bit for bit."""
        free = {}
        for k in keys:
            for name in (k, "m." + k, "v." + k):
                free[name] = np.zeros(shapes[k], dtype=bool)
        for i, units in acting.items():
            free[f"W{i}"][...] = True
            free[f"b{i + 1}"][...] = True
            free[f"b{i}"][units] = True
            free[f"W{i + 1}"][:, units] = True
            for x in "mv":
                free[f"{x}.W{i}"][units] = True
                free[f"{x}.b{i}"][units] = True
                free[f"{x}.W{i + 1}"][:, units] = True
        return free

    def load_candidate(arrays, acting: dict, t: int):
        params = net.params()
        free = footprint(acting)
        for k in keys:
            current = ((k, params[k]), ("m." + k, opt.m[k]), ("v." + k, opt.v[k]))
            for name, cur in current:
                a = arrays.get(name)
                if a is None or a.shape != shapes[k]:
                    raise Stop(
                        f"candidate state is missing {name} or has the wrong shape"
                    )
                fixed = ~free[name]
                if not np.array_equal(a[fixed], cur[fixed]):
                    raise Stop(
                        f"step {t}: the operator changed {name} outside the original's "
                        "footprint"
                    )
        for k in keys:
            params[k][...] = arrays[k]
            opt.m[k] = arrays["m." + k].copy()
            opt.v[k] = arrays["v." + k].copy()

    try:
        try:
            wire.send(
                child.stdin.fileno(),
                {
                    "width": width,
                    "depth": depth,
                    "seed": seed,
                    "op_seed": op_seed,
                    "n_tasks": n_tasks,
                },
                deadline=deadline,
            )
            child.stdin.close()
        except (OSError, wire.WireError) as exc:
            raise Stop(f"could not start the candidate: {exc}") from None
        X = make_inputs()
        rng = np.random.default_rng(seed + 991)
        for task in range(n_tasks):
            y = task_labels(task, seed)
            for _ in range(STEPS_PER_TASK):
                idx = rng.integers(0, N_POINTS, BATCH)
                logits, acts, cache = net.forward(X[idx])
                _, g = net.grads(logits, y[idx], cache)
                opt.step(g)
                t = opt.t
                pre_digest = state_digest(net, opt, keys)
                op.observe(acts)
                op.t += 1
                fired = [i for i in range(depth) if op.fires(i, t)]

                # the child only writes at steps where something happened, so the next message
                # can belong to a later step, or be the end-of-run summary
                meta, _ = next_message()
                mt = None if meta.get("done") else meta.get("t")
                if mt is not None and (not isinstance(mt, int) or mt < t):
                    raise Stop(f"step {t}: protocol out of step")
                msg = None
                if mt == t:
                    msg = pending.pop()
                    if meta.get("pre") != pre_digest:
                        raise Stop(
                            f"step {t}: the candidate's network diverged from the grader's mirror "
                            "before the operator ran (state changed outside observe/step?)"
                        )
                cand = {}
                if msg is not None:
                    event = meta.get("event") or {}
                    if not isinstance(event, dict):
                        raise Stop(f"step {t}: malformed event")
                    for k, v in event.items():
                        try:
                            layer = int(k)
                            if not isinstance(v, list):
                                raise TypeError
                            units = sorted({int(j) for j in v})
                        except (TypeError, ValueError, OverflowError):
                            raise Stop(f"step {t}: malformed event") from None
                        if not 0 <= layer < depth or any(
                            j < 0 or j >= shapes[f"W{layer}"][0] for j in units
                        ):
                            raise Stop(f"step {t}: malformed event")
                        cand[layer] = units

                truth = {}
                for i in fired:
                    snap = touched_snapshot(i)
                    stats = (op.u[i].copy(), op.f[i].copy(), op.age[i].copy())
                    carry, cum, settled = op.carry[i], op.cum[i], op.settled[i]
                    # the cap of this event depends on the regime before it
                    capv = op.cap(i)
                    p = {
                        "W_in": net.W[i].copy(),
                        "W_next": net.W[i + 1].copy(),
                        "b_next": net.b[i + 1].copy(),
                        "f": op.f[i].copy(),
                    }
                    regime = (bool(settled), float(op.gain(i)))
                    try:
                        sel, s = op._fire(i)
                        s = np.asarray(s)
                        k = min(TOP, len(s))
                        capped = op.raw_sv[:k] >= capv[:k] * (1 + CAP_MARGIN)
                        s_lo, s_hi = s.copy(), s.copy()
                        # replay with other redraws of the replaced rows; a rank counts as
                        # capped only if it clears the cap with margin under all of them
                        kept = (op.rng, op.carry[i], op.cum[i], op.settled[i])
                        for r in range(REDRAWS):
                            restore(snap)
                            op.u[i], op.f[i], op.age[i] = (x.copy() for x in stats)
                            op.carry[i], op.cum[i] = carry, cum
                            op.settled[i] = settled
                            op.rng = np.random.default_rng([op_seed, t, i, r])
                            _, s_alt = op._fire(i)
                            s_alt = np.asarray(s_alt)
                            capped &= op.raw_sv[:k] >= capv[:k] * (1 + CAP_MARGIN)
                            s_lo = np.minimum(s_lo, s_alt)
                            s_hi = np.maximum(s_hi, s_alt)
                        op.rng, op.carry[i], op.cum[i], op.settled[i] = kept
                    except (np.linalg.LinAlgError, ValueError, FloatingPointError):
                        raise Stop(
                            f"step {t}: the candidate's state is not finite"
                        ) from None
                    truth[i] = (sel, p, (s, capped, s_lo, s_hi), regime)
                    restore(snap)
                    op.u[i], op.f[i], op.age[i] = stats

                if msg is not None:
                    acting = {i: [] for i in truth}
                    acting.update(cand)
                    load_candidate(msg[1], acting, t)
                    for i, units in cand.items():
                        op.u[i][units] = 0.0
                        op.f[i][units] = 0.0
                        op.age[i][units] = 0
                    if not cand:
                        extras += 1  # the operator changed the state without reporting an event

                for i, (sel, p, ref, regime) in truth.items():
                    if i in cand:
                        r = score_layer(i, sel, cand[i], msg[1], p, ref)
                    else:
                        r = {"J": 0.0, "S": 0.0, "B": 0.0, "H": 0.0, "score": 0.0}
                    rows.append(
                        dict(
                            t=t,
                            layer=i,
                            n_true=len(sel),
                            n_cand=len(cand[i]) if i in cand else None,
                            settled=regime[0],
                            gain=regime[1],
                            n_capped=int(ref[1].sum()),
                            **r,
                        )
                    )
                extras += len(set(cand) - set(truth))

        meta, _ = next_message()
        if not meta.get("done"):
            raise Stop("candidate reported steps past the end of training")
        pending.clear()
        if meta.get("final") != state_digest(net, opt, keys):
            raise Stop("the candidate's final state does not match the grader's mirror")
    except Stop as exc:
        error = str(exc)
    except wire.WireError as exc:
        error = f"channel: {exc}"
    except Exception as exc:  # noqa: BLE001 - anything the candidate provokes ends the run, scored so far
        error = (
            f"grader stopped on candidate input: {type(exc).__name__}: {str(exc)[:300]}"
        )
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            child.kill()
        except OSError:
            pass
        child.wait()
        kill_sandbox_user()
        log.close()
    total = sum(r["score"] for r in rows)
    denom = n_sched + extras
    return {
        "width": width,
        "depth": depth,
        "scheduled_events": n_sched,
        "scored_events": len(rows),
        "extra_events": extras,
        "error": error,
        "score": total / denom if denom else 0.0,
        "mean_J": float(np.mean([r["J"] for r in rows])) if rows else 0.0,
        "mean_S": float(np.mean([r["S"] for r in rows])) if rows else 0.0,
        "mean_B": float(np.mean([r["B"] for r in rows])) if rows else 0.0,
        "mean_H": float(np.mean([r["H"] for r in rows])) if rows else 0.0,
        "events": rows,
    }


def write_reward(reward: float, results: list) -> float:
    if not math.isfinite(reward):
        reward = 0.0
    reward = min(1.0, max(0.0, reward))
    (LOGS / "details.json").write_text(
        json.dumps({"reward": reward, "runs": results}, indent=1)
    )
    (LOGS / "reward.json").write_text(json.dumps({"reward": round(reward, 6)}) + "\n")
    return reward


def main() -> int:
    if not LOCAL and os.geteuid() != 0:
        print("the grader must start as root", file=sys.stderr)
        return 1
    LOGS.mkdir(parents=True, exist_ok=True)
    os.chmod(LOGS, 0o700)
    for name in ("reward.json", "details.json"):
        (LOGS / name).unlink(missing_ok=True)
    if not LOCAL:
        check_secrecy()
        kill_sandbox_user()
    # a grader killed part way leaves the reward earned so far, with unfinished runs at 0
    write_reward(0.0, [])
    if CAND_DIR.exists():
        shutil.rmtree(CAND_DIR)
    CAND_DIR.mkdir(mode=0o755)
    results = []
    if SUBMISSION.is_file():
        shutil.copyfile(SUBMISSION, CAND_DIR / "op.py")
        os.chmod(CAND_DIR / "op.py", 0o644)
        if not LOCAL:
            os.chmod("/app", 0o700)
        for k, cfg in enumerate(RUNS):
            started = time.monotonic()
            res = run_one(cfg, CAND_DIR, LOGS / f"candidate_run{k}.log")
            res["seconds"] = round(time.monotonic() - started, 1)
            results.append(res)
            write_reward(sum(r["score"] for r in results) / len(RUNS), results)
            print(
                f"run {k}: width {cfg[0]} depth {cfg[1]} score {res['score']:.4f} "
                f"(J {res['mean_J']:.3f} S {res['mean_S']:.3f} B {res['mean_B']:.2f} H {res['mean_H']:.2f}, "
                f"{res['scored_events']}/{res['scheduled_events']} events, {res['extra_events']} extra) "
                f"{res['seconds']} s"
                + (f"\n  error: {res['error'][:600]}" if res["error"] else "")
            )
        reward = float(np.mean([r["score"] for r in results]))
    else:
        print("no /app/op.py submitted")
        reward = 0.0
    reward = write_reward(reward, results)
    print(f"reward {reward:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
