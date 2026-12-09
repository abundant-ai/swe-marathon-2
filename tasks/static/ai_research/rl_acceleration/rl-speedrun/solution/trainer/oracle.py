"""Oracle trainer: FlashRL (pinned, vendored, unchanged) behind the task's trainer contract.

    train ENV_DIR OUT_DIR

Loads the environment from ENV_DIR/env.json through FlashRL's own EnvBase, trains with FlashRL's
`flash` backend and the configuration in configs.json for that environment (FlashRL's tuned
CONFIGS entry for the public environments), exactly as FlashRL's train.py does: the same
schedule, rollout, backward and optimiser calls per epoch. The wrapper only adds what the
contract needs:

- OUT_DIR/net.json before the first policy, and policy-<n>.pt state dicts (written, then renamed);
- saves: every epoch whose training-batch target metric (previous epoch, already on the host) is at
  or above the threshold, plus 64 evenly spaced ones per run, at most 256 in all;
- if a run ends without its training metric reaching the target, a new run with the next seed.
"""
import json
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# FlashRL runs from a private copy: the env header is staged inside the copy's env/ folder, where
# its `#include "../core.h"` resolves as for FlashRL's own envs (its GPU build copies every header
# by its path relative to /, so the include must stay relative). The trainer folder is read-only.
RUNTIME = Path(tempfile.mkdtemp(prefix='oracle-flashrl-'))
shutil.copytree(HERE / 'vendor' / 'flashrl', RUNTIME / 'flashrl', copy_function=shutil.copyfile)
for _p in [RUNTIME / 'flashrl', *(RUNTIME / 'flashrl').rglob('*')]:  # copytree keeps the 555 folder modes
    _p.chmod(0o755 if _p.is_dir() else 0o644)
sys.path.insert(0, str(RUNTIME))

import flashrl as frl
import torch
from flashrl.env.base import EnvBase

MAX_POLICIES = 256
# Evenly spaced saves per run, besides the on-target ones: FlashRL's training metric (sampled actions)
# can stay below the threshold while greedy play is above it (AtariPong RAM: 0/8 runs by the training
# metric, 8/8 greedy, on the L40S replication), so the schedule alone must find the first good policy.
PERIODIC_SAVES = 64
MAX_SAVES_PER_RUN = 128


def stage_header(env_dir, info):
    """A copy of the env header in FlashRL's env tree (see RUNTIME)."""
    src = (Path(env_dir) / info['header']).resolve()
    stage = Path(frl.env.base.ENV_DIR) / '_task' / src.name
    stage.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, stage)
    return stage


def env_class(env_dir, info):
    header = stage_header(env_dir, info)
    stem = header.stem
    spec = dict(info['spec'])
    spec['config_bytes'] = bytes.fromhex(spec.get('config_bytes', ''))
    for k in ('pixel_shape', 'disc_acts'):
        if isinstance(spec.get(k), list):
            spec[k] = tuple(spec[k])

    class DirEnv(EnvBase):
        ENV_METRICS = tuple(info['metrics'])
        FPS = info['fps']
        TARGET = dict(info['target'])  # noqa: RUF012
        env_h = property(lambda self: header, lambda self, value: None)  # the header in ENV_DIR

        def __init__(self, n_agents, device=None):
            super().__init__(n_agents=n_agents, device=device, **spec)

    DirEnv.__name__ = ''.join(p.title() for p in stem.split('_'))  # EnvBase names the env from it
    return DirEnv


class Saver:
    def __init__(self, out_dir):
        self.out = Path(out_dir)
        self.n = 0
        self.net_json_written = False

    def write_net_json(self, cfg, net):
        if self.net_json_written:
            return
        doc = {'net': cfg['net'], 'n_hidden': net.n_hidden, 'n_layers': net.n_layers, 'use_norm': net.use_norm,
               'embed': dict(cfg['embed']) if cfg.get('embed') else None}  # PatchEmbed's kwargs
        tmp = self.out / '.net.json.tmp'
        tmp.write_text(json.dumps(doc))
        tmp.replace(self.out / 'net.json')
        self.net_json_written = True

    def save(self, bufs, net):
        if self.n >= MAX_POLICIES:
            return False
        frl.flash.buffers_to_net(bufs, net)
        state = {k: v.detach().float().cpu() for k, v in net.state_dict().items()}
        tmp = self.out / f'.policy-{self.n}.tmp'
        torch.save(state, tmp)
        tmp.replace(self.out / f'policy-{self.n}.pt')
        self.n += 1
        return True


def train_run(Env, cfg, seed, saver, threshold, metric, log):
    torch.manual_seed(seed)
    env = Env(n_agents=cfg['n_agents'], device='cuda' if torch.cuda.is_available() else 'cpu')
    Net = {'mlp': frl.MLP, 'mingru': frl.MinGRU}[cfg['net']]
    embed = frl.PatchEmbed(env, **cfg['embed']) if cfg.get('embed') else None
    net = Net.from_env(env, cfg['n_hidden'], cfg['n_layers'], embed=embed)
    n_epochs, n_steps = cfg['n_epochs'], cfg['n_steps']
    bufs = frl.get_buffers(env, net, n_steps)
    frl.flash.setup_flash(env, net, bufs, n_runs=1, optim=cfg['optim'])
    env.reset(bufs['env_rand'][0])
    saver.write_net_json(cfg, net)
    i_target = list(env.metrics).index(metric)
    periodic = {round(n_epochs * (k + 1) / PERIODIC_SAVES) - 1 for k in range(PERIODIC_SAVES)}
    host = [torch.empty(len(env.metrics), pin_memory=env.device == 'cuda') for _ in range(2)]
    events = [torch.cuda.Event(), torch.cuda.Event()] if env.device == 'cuda' else None
    saves, reached, prev = 0, False, math.nan
    for epoch in range(n_epochs):
        lr, entropy_coef = frl.schedule(epoch / n_epochs, cfg['lr'], cfg['entropy_coef'], cfg['sched_end'],
                                        cfg['cooldown'])
        frl.flash.rollout(env, net, bufs, cfg['gamma'], cfg['lambda_'])
        frl.flash.backward(env, net, bufs, entropy_coef, cfg['value_coef'])
        frl.flash.opt_step(net, bufs, lr, cfg['b1'], cfg['b2'], cfg['eps'])
        if events:  # like train.py: stay at most one epoch ahead of the GPU; read the previous epoch's metric
            host[epoch % 2].copy_(bufs['metrics_mean'][:, 0], non_blocking=True)
            events[epoch % 2].record()
            if epoch:
                events[epoch % 2 - 1].synchronize()
                prev = host[epoch % 2 - 1][i_target].item()
        else:
            prev = bufs['metrics_mean'][i_target, 0].item()
        on_target = not math.isnan(prev) and prev >= threshold
        reached |= on_target
        if saves < MAX_SAVES_PER_RUN and (on_target or epoch in periodic) and saver.save(bufs, net):
            saves += 1
            log(f'epoch {epoch} metric {prev:.4g} saved policy-{saver.n - 1}')
    if events:
        torch.cuda.synchronize()
        last = host[(n_epochs - 1) % 2][i_target].item()
        reached |= not math.isnan(last) and last >= threshold
    if saver.save(bufs, net):
        log(f'run end, saved policy-{saver.n - 1}')
    return reached


def main(env_dir, out_dir):
    t0 = time.monotonic()
    info = json.loads((Path(env_dir) / 'env.json').read_text())
    configs = json.loads((HERE / 'configs.json').read_text())
    cfg = configs.get(info['name'])
    if cfg is None:
        cfg = configs['_default']
    cfg = cfg | json.loads(os.environ.get('ORACLE_OVERRIDE', '{}'))  # development: smoke runs and sweeps
    threshold, metric = info['target']['threshold'], info['target']['metric']
    Env = env_class(env_dir, info)
    saver = Saver(out_dir)

    def log(msg):
        print(f'[oracle {time.monotonic() - t0:8.3f}s] {msg}', flush=True)

    # Greedy play can lag the sampled training metric (snake-32x32: the metric reaches 25, greedy stays
    # near 20), so reaching the target in training does not end the trainer: it starts the next seed
    # until MAX_POLICIES are saved (or the time limit stops it). Time to target is the first greedy hit.
    seed = int(os.environ.get('ORACLE_SEED', '1'))
    while saver.n < MAX_POLICIES:
        log(f'run seed {seed}: {cfg}')
        if train_run(Env, cfg, seed, saver, threshold, metric, log):
            log('training metric reached the target')
        seed += 1
    log(f'{MAX_POLICIES} policies saved; done')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
