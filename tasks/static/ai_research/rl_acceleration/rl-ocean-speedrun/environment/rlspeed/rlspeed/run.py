"""Run a trainer on one environment the way the grader times it.

    python -m rlspeed.run --trainer /app/trainer --env /opt/rlspeed/envs/pong --out RUN_DIR

Copies the environment to RUN_DIR/env, with a seed (--seed, else random) as [base] seed in its
env.ini, and starts `TRAINER/train RUN_DIR/env RUN_DIR/out` in an empty scratch directory with
fresh, empty cache directories (HOME, TMPDIR, XDG_CACHE_HOME and the usual compiler caches point
inside it), so every run starts cold, as in grading. The clock starts when the process is
started. Each `policy-<k>.bin` that appears in RUN_DIR/out is stamped with its arrival time and
copied to RUN_DIR/kept, at most 256 per run. It also plays the harness's side of rlspeed.record:
each committed epoch is wanted with probability [task] audit_rate (default 1/32), and wanted
records are copied to RUN_DIR/kept, with actions.bin at the end, for
`python -m rlspeed.audit RUN_DIR`. The run ends when the trainer exits or at the environment's
time limit, when its whole process group is killed. RUN_DIR/run.json records the result; then
`python -m rlspeed.evaluate RUN_DIR` scores it.

Differences from grading: grading also runs the trainer as an unprivileged user without network,
from a read-only copy of /app/trainer, and checks that the GPU is idle between runs.
"""
import argparse
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config
from .record import Requester

MAX_POLICIES = 256
POLICY = re.compile(r'policy-(\d+)\.bin')
RECORD = re.compile(r'record-(\d+)\.bin')
AUDIT_RATE = 1 / 32
POLL_S = 0.005


def run(trainer, env_dir, run_dir, time_limit=None, quiet=False, seed=None, audit_rate=None):
    src_env, run_dir, trainer = Path(env_dir).resolve(), Path(run_dir).resolve(), Path(trainer).resolve()
    cfg = config.load(src_env)
    task = cfg.get('task', {})
    limit = float(time_limit or task.get('time_limit') or 0)
    if limit <= 0:
        raise SystemExit(f'{env_dir}/env.ini has no [task] time_limit: pass --time-limit')
    rate = float(audit_rate if audit_rate is not None else task.get('audit_rate', AUDIT_RATE))
    if run_dir.exists() and any(run_dir.iterdir()):
        raise SystemExit(f'{run_dir} is not empty')
    out, kept, scratch = run_dir / 'out', run_dir / 'kept', run_dir / 'scratch'
    for d in (out, kept, scratch / 'home', scratch / 'tmp'):
        d.mkdir(parents=True)
    env_dir = run_dir / 'env'  # this run's copy, with its seed and requests.log
    shutil.copytree(src_env, env_dir, ignore=shutil.ignore_patterns('requests.log'))
    seed = random.SystemRandom().randrange(1 << 31) if seed is None else int(seed)
    text = (env_dir / 'env.ini').read_text()
    text = re.sub(r'(?ms)^\[base\].*?(?=^\[|\Z)', '', text)
    (env_dir / 'env.ini').write_text(f'[base]\nseed = {seed}\n\n' + text)
    requester = Requester(out, env_dir, rate, random.Random(seed ^ 0x5EED))
    home = scratch / 'home'
    env = dict(os.environ, HOME=str(home), TMPDIR=str(scratch / 'tmp'), XDG_CACHE_HOME=str(home / '.cache'),
               RLSPEED_CACHE=str(home / '.cache' / 'rlspeed'), CUDA_CACHE_PATH=str(home / '.nv'),
               TRITON_CACHE_DIR=str(home / '.triton'), TORCHINDUCTOR_CACHE_DIR=str(home / '.inductor'),
               TORCH_EXTENSIONS_DIR=str(home / '.torch_extensions'), PYTHONDONTWRITEBYTECODE='1')
    log = open(run_dir / 'trainer.log', 'wb')  # noqa: SIM115 - closed below
    t0 = time.monotonic()
    proc = subprocess.Popen([str(trainer / 'train'), str(env_dir), str(out)], cwd=scratch, env=env,
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    seen, policies, ended, records = set(), [], 'time limit', {}
    while True:
        now = time.monotonic() - t0
        exited = proc.poll() is not None  # checked before the scan, so a last save is still collected
        requester.poll(round(now, 4))
        for f in sorted(os.listdir(out)):
            m = RECORD.fullmatch(f)
            if m and int(m[1]) in requester.wanted and int(m[1]) not in records:
                try:
                    shutil.copy(out / f, kept / f)
                    records[int(m[1])] = round(now, 4)
                except OSError:
                    pass
                continue
            m = POLICY.fullmatch(f)
            if not m or f in seen or len(policies) >= MAX_POLICIES:
                continue
            seen.add(f)
            name = f'{len(policies):03d}-{f}'
            try:
                shutil.copy(out / f, kept / name)
            except OSError:
                continue
            policies.append({'file': name, 'k': int(m[1]), 't': round(now, 4)})
            if not quiet:
                print(f'{now:9.3f} s  {f}', flush=True)
        if exited:
            ended = f'exit {proc.returncode}'
            break
        if now >= limit:
            break
        time.sleep(POLL_S)
    wall = time.monotonic() - t0
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    log.close()
    requester.poll(round(wall, 4))
    for f in ('actions.bin', 'commits.log'):  # the audit replays the env through every logged action
        try:
            shutil.copy(out / f, kept / f)
        except OSError:
            pass
    result = {'env': str(src_env), 'seed': seed, 'trainer': str(trainer), 'time_limit_s': limit, 'ended': ended,
              'wall_s': round(wall, 3), 'audit_rate': rate, 'policies': policies,
              'commits': [[d, t] for d, t in requester.commits], 'commit_error': requester.error,
              'wanted': sorted(requester.wanted), 'records': {str(k): v for k, v in sorted(records.items())}}
    (run_dir / 'run.json').write_text(json.dumps(result, indent=1))
    if not quiet:
        print(f'{ended} after {wall:.2f} s; {len(policies)} policies, {len(requester.commits)} commits, '
              f'{len(records)}/{len(requester.wanted)} wanted records kept; log in {run_dir / "trainer.log"}')
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--trainer', default='/app/trainer')
    ap.add_argument('--env', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--time-limit', type=float, help="seconds; default: env.ini's [task] time_limit")
    ap.add_argument('--seed', type=int, help="the run's seed ([base] seed in its env.ini); default: random")
    ap.add_argument('--audit-rate', type=float, help="probability an epoch is wanted; default: [task] audit_rate")
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args(argv)
    run(a.trainer, a.env, a.out, a.time_limit, a.quiet, a.seed, a.audit_rate)
    return 0


if __name__ == '__main__':
    sys.exit(main())
