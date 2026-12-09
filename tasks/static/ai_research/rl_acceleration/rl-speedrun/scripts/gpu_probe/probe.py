"""Measure FlashRL, pinned, on this machine's GPU: support, parity tests, time to target.

Development tooling for rl-speedrun, run as the oracle of a throwaway Oddish task
(see make_gpu_probe.py). Writes /app/probe/results.json after every step, so a
timeout still leaves what was measured.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

FLASHRL = Path('/opt/flashrl')
OUT = Path('/app/probe')
CUDA_INIT = FLASHRL / 'flashrl' / 'flash' / 'cuda' / '__init__.py'
# FlashRL configurations measured, as (env class, CONFIGS key); thresholds come from FlashRL.
CASES = [('Cartpole', 'state'), ('AtariPong', 'pixels'), ('AtariBreakout', 'pixels'),
         ('Snake', '32x32'), ('G2048', 'state')]
CASE_TIMEOUT_S = 900
PARITY_TIMEOUT_S = 1800


def save(results):
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = OUT / 'results.json.tmp'
    tmp.write_text(json.dumps(results, indent=1, default=str))
    os.replace(tmp, OUT / 'results.json')


def run(cmd, timeout, cwd=None, env=None):
    """Run a command; return its exit code, duration and the tail of its output."""
    start = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False)
        code, out = proc.returncode, proc.stdout + proc.stderr
    except subprocess.TimeoutExpired as e:
        parts = [e.stdout, e.stderr]
        code = 'timeout'
        out = ''.join(x.decode(errors='replace') if isinstance(x, bytes) else (x or '') for x in parts)
    return {'cmd': cmd, 'code': code, 'seconds': round(time.perf_counter() - start, 2), 'tail': out[-6000:]}


def machine():
    smi = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version,compute_cap,memory.total',
                          '--format=csv,noheader'], capture_output=True, text=True, check=False)
    probe = ('import torch, json; print(json.dumps({"torch": torch.__version__, "cuda": torch.version.cuda,'
             ' "available": torch.cuda.is_available(), "capability": torch.cuda.get_device_capability()'
             ' if torch.cuda.is_available() else None, "arch_list": torch.cuda.get_arch_list()}))')
    torch_info = run([sys.executable, '-c', probe], 300)
    nvcc = shutil.which('nvcc')
    return {'nvidia_smi': smi.stdout.strip() or smi.stderr.strip(), 'torch': torch_info,
            'nvcc_on_path': nvcc, 'cpus': os.cpu_count()}


def lower_capability_floor(capability):
    """Lower FlashRL's capability check to this GPU's, recording the one-line change."""
    src = CUDA_INIT.read_text()
    old = re.search(r'MIN_CAPABILITY = \(\d+, \d+\)', src)[0]
    new = f'MIN_CAPABILITY = ({capability[0]}, {capability[1]})'
    CUDA_INIT.write_text(src.replace(old, new, 1))
    return {'from': old, 'to': new}


CASE_SCRIPT = r'''
import json, sys, time
T0 = time.perf_counter()
sys.path.insert(0, "/opt/flashrl")
import torch, flashrl as frl, train as T
env_name, config, seed = sys.argv[1], sys.argv[2], int(sys.argv[3])
args = T.parse_args(["--env", env_name, "-c", config, "--play_time", "none", "--plots", "none",
                     "--seed", str(seed), "-b", "flash"])
hp = {k: getattr(args, k) for k in T.HPARAMS}
Env = frl.env.ENVS[env_name]
target = Env.TARGET.get("metric", "return")
threshold = getattr(args, "threshold", None)
if threshold is None:
    threshold = Env.TARGET.get("threshold")
env_kwargs = dict(args.env_kwargs)
if args.device:
    env_kwargs["device"] = args.device
env = Env(n_agents=args.n_agents, **env_kwargs)
t_env = time.perf_counter() - T0
torch.manual_seed(seed)
Net = {"mlp": frl.MLP, "mingru": frl.MinGRU}[args.net]
embed = frl.PatchEmbed(env, **dict(args.embed)) if args.embed else None
net = Net.from_env(env, args.n_hidden, args.n_layers, embed=embed, **dict(args.net_kwargs))
bufs = frl.get_buffers(env, net, hp["n_steps"])
frl.flash.setup_flash(env, net, bufs, optim=hp["optim"])
env.reset(bufs["env_rand"][0])
torch.cuda.synchronize()
t_setup = time.perf_counter() - T0
n_epochs = hp["n_epochs"]
i_target = env.metrics.index(target)
metrics = torch.full((n_epochs,), float("nan"), device=env.device)
events = [torch.cuda.Event(enable_timing=True) for _ in range(n_epochs + 1)]
events[0].record()
for epoch in range(n_epochs):
    lr, ent = frl.schedule(epoch / n_epochs, hp["lr"], hp["entropy_coef"], hp["sched_end"], hp["cooldown"])
    frl.flash.rollout(env, net, bufs, hp["gamma"], hp["lambda_"])
    frl.flash.backward(env, net, bufs, ent, hp["value_coef"])
    frl.flash.opt_step(net, bufs, lr, hp["b1"], hp["b2"], hp["eps"])
    metrics[epoch] = bufs["metrics_mean"][i_target].float().nanmean()
    events[epoch + 1].record()
torch.cuda.synchronize()
t_total = time.perf_counter() - T0
ms = [events[0].elapsed_time(e) for e in events[1:]]
m = metrics.tolist()
reached = [i for i, v in enumerate(m) if threshold is not None and v == v and v >= threshold]
first = reached[0] if reached else None
steps_per_epoch = args.n_agents * hp["n_steps"]
print("RESULT " + json.dumps({
    "env": env_name, "config": config, "seed": seed, "target": target, "threshold": threshold,
    "n_agents": args.n_agents, "n_steps": hp["n_steps"], "n_epochs": n_epochs, "net": args.net,
    "n_hidden": args.n_hidden, "n_layers": args.n_layers, "embed": dict(args.embed) if args.embed else None,
    "env_build_s": round(t_env, 3), "setup_s": round(t_setup, 3), "train_s": round(ms[-1] / 1e3, 3),
    "total_s": round(t_total, 3), "sps": round(steps_per_epoch * n_epochs / (ms[-1] / 1e3)),
    "first_epoch_on_target": first,
    "train_s_to_target": round(ms[first] / 1e3, 3) if first is not None else None,
    "launch_s_to_target": round(t_setup + ms[first] / 1e3, 3) if first is not None else None,
    "final_metric": m[-1], "best_metric": max((v for v in m if v == v), default=None),
    "metric_every_10_epochs": m[::10]}))
'''


def measure(env_name, config, seed, cold):
    """Time one FlashRL configuration in a fresh process; cold clears FlashRL's build cache."""
    if cold:
        shutil.rmtree(Path.home() / '.cache' / 'flashrl', ignore_errors=True)
    out = run([sys.executable, '-c', CASE_SCRIPT, env_name, config, str(seed)], CASE_TIMEOUT_S, cwd=FLASHRL)
    result = {'env': env_name, 'config': config, 'seed': seed, 'cold_cache': cold,
              'process_s': out['seconds'], 'code': out['code']}
    line = next((ln for ln in out['tail'].splitlines() if ln.startswith('RESULT ')), None)
    if line:
        result |= json.loads(line[len('RESULT '):])
    else:
        result['tail'] = out['tail']
    return result


def main():
    results = {'flashrl_commit': os.environ.get('FLASHRL_COMMIT'), 'gpu_label': os.environ.get('PROBE_GPU'),
               'started_unix': time.time(), 'machine': machine()}
    save(results)
    sys.path.insert(0, str(FLASHRL))
    import torch
    from flashrl.flash import cuda as flash_cuda
    capability = torch.cuda.get_device_capability()
    results['flash_supported_as_shipped'] = flash_cuda.flash_supported()
    if capability < flash_cuda.MIN_CAPABILITY:
        results['capability_patch'] = lower_capability_floor(capability)
    save(results)

    results['cases'] = []
    for env_name, config in CASES:
        for seed, cold in ((1, True), (2, False)):
            results['cases'].append(measure(env_name, config, seed, cold))
            save(results)

    pytest = [sys.executable, '-m', 'pytest', '-x', '-q', '-p', 'no:cacheprovider',
              'test/test_cuda.py', '-m', 'not fuzz and not slow', '-k', 'test_learn or (test_stages and (cartpole- or atari_pong_gray- or patches-))']
    results['parity_tests'] = run(pytest, PARITY_TIMEOUT_S, cwd=FLASHRL)
    results['finished_unix'] = time.time()
    save(results)


if __name__ == '__main__':
    main()
