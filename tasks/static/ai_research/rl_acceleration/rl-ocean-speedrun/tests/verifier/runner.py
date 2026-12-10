"""Run the submitted trainer once, as the worker user, on one environment, and time its policies.

The clock starts when the trainer process is started. A root watcher polls OUT_DIR and copies each
`policy-<k>.bin` that appears (renamed into place by the trainer) into a root-only folder with its
arrival time. At most MAX_POLICIES are kept. It also runs the harness side of the epoch-record
protocol (rlspeed.record): it reads each new line of OUT_DIR/commits.log, decides at random
(audit_rate) whether it wants that epoch's record, appends the decision to ENV_DIR/requests.log,
and copies each wanted record-<k>.bin when it appears; at the end it copies actions.bin and
commits.log. The run ends when the trainer exits or at the time limit; then every worker process is
killed and everything the worker could write is wiped, so the next run starts with nothing from
this one. The kept folder is laid out as rlspeed.run's RUN_DIR/kept, for rlspeed.audit.
"""
import hashlib
import os
import random
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from rlspeed.record import Requester

WORKER = 'worker'
WORKER_UID = 61001
MAX_POLICIES = 256
POLICY = re.compile(r'policy-(\d+)\.bin')
RECORD = re.compile(r'record-(\d+)\.bin')
POLL_S = 0.005
SHARED_TMP = [Path('/tmp'), Path('/var/tmp'), Path('/dev/shm')]  # writable by everyone


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def worker_processes():
    """Live processes of the worker user. Zombies hold nothing and wait to be reaped, so they do not count."""
    out = subprocess.run(['ps', '-u', str(WORKER_UID), '-o', 'pid=,stat='], capture_output=True, text=True,
                         check=False)
    return [int(line.split()[0]) for line in out.stdout.splitlines() if line.split() and 'Z' not in line.split()[1]]


def kill_worker():
    """Kill every process of the worker user; True when none is left within 10 s."""
    for _ in range(100):
        subprocess.run(['pkill', '-9', '-u', str(WORKER_UID)], check=False)
        if not worker_processes():
            return True
        time.sleep(.1)
    return False


def wipe_worker_files(roots):
    """Remove the worker's run folders and anything it owns in the shared temporary folders."""
    for root in roots:
        shutil.rmtree(root, ignore_errors=True)
    for tmp in SHARED_TMP:
        if tmp.exists():
            subprocess.run(['find', str(tmp), '-mindepth', '1', '-user', str(WORKER_UID), '-delete'],
                           check=False, capture_output=True)
    home = Path(f'/home/{WORKER}')
    if home.exists():
        for p in home.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() and not p.is_symlink() else p.unlink()


def prepare(run_root):
    """Fresh worker-owned folders for one run: out (OUT_DIR), home, tmp. Returns their paths."""
    paths = {k: run_root / k for k in ('out', 'home', 'tmp')}
    for p in paths.values():
        p.mkdir(parents=True)
        os.chown(p, WORKER_UID, WORKER_UID)
        p.chmod(0o700)
    run_root.chmod(0o755)
    return paths


def run_trainer(trainer, env_dir, run_root, kept, time_limit, audit_rate):
    """Run `trainer/train env_dir OUT_DIR` as the worker. Returns the run record (arrivals in seconds)."""
    shutil.rmtree(run_root, ignore_errors=True)
    shutil.rmtree(kept, ignore_errors=True)
    paths = prepare(run_root)
    kept.mkdir(parents=True)
    kept.chmod(0o700)
    out, home = paths['out'], paths['home']
    requester = Requester(out, env_dir, audit_rate, random.SystemRandom())  # creates ENV_DIR/requests.log
    (Path(env_dir) / 'requests.log').chmod(0o644)
    env = {'HOME': str(home), 'TMPDIR': str(paths['tmp']), 'XDG_CACHE_HOME': str(home / '.cache'),
           'PATH': '/opt/venv/bin:/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
           'CUDA_CACHE_PATH': str(home / '.nv'), 'PYTHONDONTWRITEBYTECODE': '1', 'USER': WORKER,
           'LOGNAME': WORKER, 'RLSPEED_CACHE': str(home / '.cache' / 'rlspeed'),
           'RLSPEED_RAYLIB': '/opt/raylib', 'RLSPEED_DIGEST_LIB': '/opt/rlspeed/lib/libdigest.so',
           'TRITON_CACHE_DIR': str(home / '.triton'), 'TORCHINDUCTOR_CACHE_DIR': str(home / '.inductor'),
           'TORCH_EXTENSIONS_DIR': str(home / '.torch_extensions')}
    log_path = run_root.parent / f'{run_root.name}.log'
    log = open(log_path, 'wb')  # noqa: SIM115 - closed below
    t0 = time.monotonic()
    try:
        proc = subprocess.Popen([str(trainer / 'train'), str(env_dir), str(out)], cwd=home, env=env,
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                user=WORKER_UID, group=WORKER_UID, extra_groups=[], start_new_session=True)
    except OSError as e:  # e.g. a missing interpreter on the #! line: the run never started
        log.close()
        clean = kill_worker()
        wipe_worker_files([run_root])
        return {'ended': f'could not start: {e}', 'wall_s': 0., 'time_limit_s': time_limit, 'policies': [],
                'worker_killed': clean, 'log_tail': '', 'commits': [], 'commit_error': None, 'wanted': [],
                'records': {}, 'audit_rate': audit_rate}
    seen, policies, ended, records = set(), [], 'time limit', {}
    while True:
        now = time.monotonic() - t0
        if now >= time_limit:
            break
        exited = proc.poll() is not None
        requester.poll(round(now, 4))
        try:
            names = sorted(os.listdir(out))
        except OSError:
            names = []
        for f in names:
            m = RECORD.fullmatch(f)
            if m and int(m[1]) in requester.wanted and int(m[1]) not in records:
                src = out / f
                if src.is_file() and not src.is_symlink():
                    try:
                        shutil.copyfile(src, kept / f)
                        records[int(m[1])] = round(now, 4)
                    except OSError:
                        pass
                continue
            m = POLICY.fullmatch(f)
            if not m or f in seen or len(policies) >= MAX_POLICIES:
                continue
            src = out / f
            if src.is_symlink() or not src.is_file():
                continue
            seen.add(f)
            name = f'{len(policies):03d}-{f}'
            try:
                shutil.copyfile(src, kept / name)
            except OSError:
                continue
            policies.append({'file': name, 'k': int(m[1]), 't': round(now, 4), 'sha256': sha256(kept / name)})
        if exited:
            ended = f'exit {proc.returncode}'
            break
        time.sleep(POLL_S)
    wall = time.monotonic() - t0
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=10)  # reap the trainer itself before looking for survivors
    except subprocess.TimeoutExpired:
        pass
    clean = kill_worker()
    log.close()
    requester.poll(round(wall, 4))
    for f in ('actions.bin', 'commits.log'):  # the audit replays the env through every logged action
        src = out / f
        if src.is_file() and not src.is_symlink():
            try:
                shutil.copyfile(src, kept / f)
            except OSError:
                pass
    tail = log_path.read_bytes()[-4000:].decode(errors='replace')
    wipe_worker_files([run_root])
    return {'ended': ended, 'wall_s': round(wall, 3), 'time_limit_s': time_limit, 'audit_rate': audit_rate,
            'policies': policies, 'worker_killed': clean, 'log_tail': tail,
            'commits': [[d, t] for d, t in requester.commits], 'commit_error': requester.error,
            'wanted': sorted(requester.wanted), 'records': {str(k): v for k, v in sorted(records.items())}}
