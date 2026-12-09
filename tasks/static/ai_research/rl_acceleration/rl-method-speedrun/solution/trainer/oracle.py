"""Oracle trainer: FlashRL (pinned, vendored, unchanged) running the task's method, with records.

    train ENV_DIR OUT_DIR

Runs the method of rlspeed.method with FlashRL's `flash` backend: the same per-epoch schedule,
rollout, backward and optimiser calls as FlashRL's train.py, from the run's own initial state and
random streams (rlspeed.method.init: the net is loaded into FlashRL's, act_rand and env_rand
replace the ones get_buffers drew). After every epoch it converts flash's buffers to the method's
state layout (f16 weights plus f32 residuals summed, flash's Muon momentum rescaled to torch's,
Anvil2 velocities and lanes reshaped per matrix) and commits it with rlspeed.record.Recorder.

Saves: every epoch whose training-batch target metric (previous epoch, already on the host) is at
or above the threshold, plus 64 evenly spaced ones, at most 256 in all; the policy is the
committed weights of that epoch.
"""
import json
import math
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
from rlspeed import method as M
from rlspeed.nets import write_net_json
from rlspeed.record import Recorder

MAX_POLICIES = 256
# Evenly spaced saves per run, besides the on-target ones: FlashRL's training metric (sampled actions)
# can stay below the threshold while greedy play is above it (AtariPong RAM: 0/8 runs by the training
# metric, 8/8 greedy, on the L40S replication), so the schedule alone must find the first good policy.
PERIODIC_SAVES = 64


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


def split_names(net):
    named = list(net.named_parameters())
    return [k for k, p in named if p.ndim > 1], [k for k, p in named if p.ndim == 1]


class FlashState:
    """The method's state (rlspeed.method.get_state's layout) from flash's buffers, on the GPU,
    without host syncs."""

    def __init__(self, net, bufs, env, optim, b1):
        self.net, self.bufs, self.env, self.optim, self.b1 = net, bufs, env, optim, b1
        params = dict(net.named_parameters())
        self.mats, self.vecs = split_names(net)
        self.shapes = {k: params[k].shape for k in params}
        self.step = torch.zeros((), dtype=torch.int64, device=env.device)

    def _split(self, flat, names):
        out, off = {}, 0
        for k in names:
            n = self.shapes[k].numel()
            out[k] = flat[off:off + n].view(self.shapes[k])
            off += n
        return out

    def __call__(self):
        b, net = self.bufs, self.net
        w = {}
        for kind, names in (('w', self.mats), ('b', self.vecs)):
            if names:
                w |= self._split(b[f'net_{kind}'].float() + b[f'net_{kind}_res'], names)
        if net.use_norm:
            w['norm.running_mean'] = b['norm_mean']
            w['norm.running_var'] = b['norm_var']
            w['norm.num_batches_tracked'] = b['norm_count'][0].to(torch.int64)
        w['decoder.running_mean'] = b['value_mean'][:1]
        w['decoder.running_var'] = b['value_var'][:1]
        weights = {k: w[k] for k in net.state_dict()}
        opt = {'step': self.step}
        adam_names = self.vecs if self.optim != 'adam' else self.mats + self.vecs
        for kind, names in (('w', self.mats), ('b', self.vecs)):
            if names and (kind == 'b' or self.optim == 'adam'):
                m, v = self._split(b[f'adam_m_{kind}'], names), self._split(b[f'adam_v_{kind}'], names)
                for k in names:
                    opt[f'adam_m.{k}'], opt[f'adam_v.{k}'] = m[k], v[k]
        if self.optim == 'muon':
            m = self._split(b['muon_m_w'] * (1 - self.b1), self.mats)  # flash: m = mu m + g; torch: lerp
            opt |= {f'muon_m.{k}': m[k] for k in self.mats}
        if self.optim == 'anvil2':
            w_size = b['w_size']
            fast, slow = self._split(b['anvil2_vel'][:w_size], self.mats), self._split(b['anvil2_vel'][w_size:], self.mats)
            off = 0
            for k in self.mats:
                n, m_ = self.shapes[k]
                opt[f'anvil2_vel.{k}'] = torch.stack([fast[k], slow[k]])
                opt[f'anvil2_lane.{k}'] = b['anvil2_lane'][off:off + max(n, m_)].view((n, 1) if n >= m_ else (1, m_))
                off += max(n, m_)
        assert set(opt) - {'step'} <= {f'{p}.{k}' for p in ('adam_m', 'adam_v') for k in adam_names} | \
            {f'{p}.{k}' for p in ('muon_m', 'anvil2_vel', 'anvil2_lane') for k in self.mats}
        env = {'ram': self.env.ram[:, :self.env.n_ram_bytes], 'rnn': b['rnn_h'][-1]}
        return {'weights': weights, 'opt': opt, 'env': env}


def save_policy(out, n, weights):
    tmp = out / f'.policy-{n}.tmp'
    torch.save({k: v.detach().cpu() for k, v in weights.items()}, tmp)
    tmp.replace(out / f'policy-{n}.pt')


def main(env_dir, out_dir):
    t0 = time.monotonic()
    out = Path(out_dir)
    info = json.loads((Path(env_dir) / 'env.json').read_text())
    cfg = M.config(info)
    threshold, metric = info['target']['threshold'], info['target']['metric']

    def log(msg):
        print(f'[oracle {time.monotonic() - t0:8.3f}s] {msg}', flush=True)

    Env = env_class(env_dir, info)
    env = Env(n_agents=cfg['n_agents'], device='cuda' if torch.cuda.is_available() else 'cpu')
    init_net, act_rand, env_rand = M.init(env, cfg)
    doc = cfg['net']
    Net = {'mlp': frl.MLP, 'mingru': frl.MinGRU}[doc['net']]
    embed = frl.PatchEmbed(env, **doc['embed']) if doc.get('embed') else None
    net = Net.from_env(env, doc['n_hidden'], doc['n_layers'], use_norm=doc.get('use_norm', True), embed=embed)
    net.load_state_dict(init_net.state_dict())
    n_epochs, n_steps = cfg['n_epochs'], cfg['n_steps']
    bufs = frl.get_buffers(env, net, n_steps)
    bufs['act_rand'], bufs['env_rand'] = act_rand, env_rand
    frl.flash.setup_flash(env, net, bufs, n_runs=1, optim=cfg['optim'])
    env.reset(bufs['env_rand'][0])
    write_net_json(out, init_net)
    state = FlashState(net, bufs, env, cfg['optim'], cfg['b1'])
    rec = Recorder(env_dir, out)
    rec.commit(0, state())
    log(f'{info["name"]}: {cfg}')
    i_target = list(env.metrics).index(metric)
    periodic = {round(n_epochs * (k + 1) / PERIODIC_SAVES) for k in range(PERIODIC_SAVES)}
    host = [torch.empty(len(env.metrics), pin_memory=env.device == 'cuda') for _ in range(2)]
    events = [torch.cuda.Event(), torch.cuda.Event()] if env.device == 'cuda' else None
    n_saved, prev = 0, math.nan
    for epoch in range(n_epochs):
        lr, entropy_coef = M.schedule(epoch, cfg)
        frl.flash.rollout(env, net, bufs, cfg['gamma'], cfg['lambda_'])
        frl.flash.backward(env, net, bufs, entropy_coef, cfg['value_coef'])
        frl.flash.opt_step(net, bufs, lr, cfg['b1'], cfg['b2'], cfg['eps'])
        state.step += 1
        st = state()
        rec.commit(epoch + 1, st, bufs['act'])
        if events:  # like train.py: stay at most one epoch ahead of the GPU; read the previous epoch's metric
            host[epoch % 2].copy_(bufs['metrics_mean'][:, 0], non_blocking=True)
            events[epoch % 2].record()
            if epoch:
                events[epoch % 2 - 1].synchronize()
                prev = host[epoch % 2 - 1][i_target].item()
        else:
            prev = bufs['metrics_mean'][i_target, 0].item()
        on_target = not math.isnan(prev) and prev >= threshold
        if n_saved < MAX_POLICIES - 1 and (on_target or epoch + 1 in periodic):
            save_policy(out, epoch + 1, st['weights'])
            n_saved += 1
            log(f'epoch {epoch + 1} metric {prev:.4g} saved policy-{epoch + 1}')
    if n_epochs not in periodic or n_saved >= MAX_POLICIES - 1:
        save_policy(out, n_epochs, state()['weights'])
    rec.close()
    log('done')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
