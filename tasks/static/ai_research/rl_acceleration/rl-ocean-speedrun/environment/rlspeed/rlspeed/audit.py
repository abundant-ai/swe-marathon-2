"""Check a run's committed epochs and records against the method.

    python -m rlspeed.audit RUN_DIR

What is checked, for a run of rlspeed.run (see rlspeed.record for the protocol):

- commit 0 is the method's initial state (weights from the seed, zero momentum and carry);
- actions.bin holds, for every committed epoch, actions whose digest is the committed one and
  whose values are legal choices;
- each delivered record's states have the committed digests;
- each delivered record's epoch is the method's from its state before: the environments are
  replayed from the seed through every logged action (bit-exact: rlspeed.env), and the method's
  rollout of that epoch is run from the record's weights and carry with the logged actions, in
  float32 and in float64. Then
    actions: the logged actions are those the float32 method samples, except near a decision
      boundary: at most TOL['act_slack'] + TOL['act_frac'] x the steps may differ, and each must
      lie within max(TOL['far_ratio'] x the float64 method's largest such distance,
      TOL['far_floor']) of the float32 method's cumulative-probability boundary;
    carry: the record's carry after the epoch lies within TOL['ratio'] times the float64
      method's distance (or TOL['floor'], relative) of the float32 method's;
    update: the float32 method's update is computed from the record's state, on the batch the
      float32 rollout produced, and so are rounding yardsticks: the float64 method and
      TOL['reorders'] float32 updates that take each minibatch's rows in another order (the same
      arithmetic, rounded differently). The record's ratio is the distance of its weights (and
      of its momentum, whichever is larger) from the float32 update, over the largest yardstick
      distance (at least TOL['upd_floor']). Over many minibatches Muon can grow rounding
      differences by orders of magnitude, by an amount that varies from one rounding to the
      next, so the rule is statistical: each ratio must be at most TOL['upd_max'], and over the
      run's checked records the sum of log2(ratio), counting ratios below 1 as 1, at most
      TOL['upd_bits'] + TOL['upd_bits_per'] per record.
  Distances are relative: |x - x32| / |x32 - before| for the weights, |x - x32| / |x32| for the
  momentum and the carry.

A policy counts (rlspeed.evaluate) only if every record wanted for an epoch before its state was
delivered and passes. A trainer whose committed states or records fail is not counted.
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

import numpy as np
import torch

from . import config, nets
from .digest import digest_bytes
from .env import VecEnv
from .method import Spec, masked_logits, rollout, sample, uniforms, update
from .method import state_digests as host_state_digests
from .record import split_record

TOL = {'ratio': 8.0, 'floor': 1e-4, 'act_slack': 16, 'act_frac': 1e-4, 'far_ratio': 4.0, 'far_floor': 1e-5,
       'reorders': 4, 'upd_floor': 1.25e-5, 'upd_max': 1024.0, 'upd_bits': 8.0, 'upd_bits_per': 1.0}


def excess_bits(ratios):
    """The update rule's statistic over a run's checked records, and its limit."""
    bits = sum(math.log2(max(r, 1.0)) for r in ratios)
    return bits, TOL['upd_bits'] + TOL['upd_bits_per'] * len(ratios)


def rel(x, ref, base=None):
    d = (ref - base) if base is not None else ref
    return float((x.double() - ref.double()).norm() / d.double().norm().clamp(min=1e-30))


class Auditor:
    def __init__(self, run_dir, device=None):
        self.run_dir = Path(run_dir)
        self.info = json.loads((self.run_dir / 'run.json').read_text())
        self.env_dir = self.run_dir / 'env'
        self.cfg = config.load(self.env_dir)
        self.device = device or ('cuda' if torch.cuda.is_available() else 'cpu')
        self.env = VecEnv(self.env_dir, self.cfg, self.cfg['base']['seed'])
        self.spec = Spec(self.cfg, self.env.obs_size, self.env.act_sizes)
        self.commits = [tuple(c[0]) for c in self.info['commits']]
        heads = len(self.spec.act_sizes)
        per = 1 if max(self.spec.act_sizes) <= 256 else 2
        self.epoch_bytes = self.spec.horizon * self.spec.n_agents * heads * per
        self.dtype = np.uint8 if per == 1 else np.dtype('<u2')

    def initial_ok(self):
        s = self.spec
        w = nets.init_weights(s.shapes, s.seed)
        st = {'weights': w, 'momentum': torch.zeros_like(w), 'rnn': torch.zeros(s.layers, s.n_agents, s.hidden)}
        return self.commits and self.commits[0] == (*host_state_digests(st), digest_bytes(b''))

    def actions(self, k):
        """Epoch k's logged actions [T, N, heads] (int64)."""
        with open(self.run_dir / 'kept' / 'actions.bin', 'rb') as f:
            f.seek(k * self.epoch_bytes)
            b = f.read(self.epoch_bytes)
        return b, torch.from_numpy(np.frombuffer(b, self.dtype).astype(np.int64).reshape(
            self.spec.horizon, self.spec.n_agents, len(self.spec.act_sizes)))

    def check_actions_log(self, problems):
        for k in range(1, len(self.commits)):
            b, a = self.actions(k - 1)
            if len(b) != self.epoch_bytes or digest_bytes(b) != self.commits[k][3]:
                problems.append(f'actions.bin: epoch {k - 1} does not match its commit')
                return k - 1
            if (a >= torch.tensor(self.spec.act_sizes)).any():
                problems.append(f'actions.bin: epoch {k - 1} has an action out of range')
                return k - 1
        return len(self.commits) - 1


def boundary_distance(dec, act_sizes, mask, u, a_ref, a):
    """For steps whose sampled actions differ, the largest distance |u - cdf| from the reference's
    cumulative probability at the boundary between the two choices, per step."""
    lg = masked_logits(dec, act_sizes, mask)
    out = torch.zeros(dec.shape[0], dtype=torch.float64, device=dec.device)
    o = 0
    for h, n in enumerate(act_sizes):
        cdf = torch.softmax(lg[:, o:o + n].double(), -1).cumsum(-1)
        lo = torch.minimum(a_ref[:, h], a[:, h]).clamp(max=n - 1)
        d = (cdf.gather(-1, lo[:, None]).squeeze(-1) - u[:, h].double()).abs()
        diff = a_ref[:, h] != a[:, h]
        out = torch.where(diff, torch.maximum(out, d), out)
        o += n
    return out


def precheck(aud):
    """The checks that need no replay: the commit log, the initial state and actions.bin. Returns
    (problems, valid_until): policies at states up to valid_until may count; past it, a wanted record
    was not delivered or the log is unusable."""
    problems = []
    if aud.info.get('commit_error'):
        problems.append(aud.info['commit_error'])
    if not aud.initial_ok():
        problems.append("commit 0 is not the method's initial state")
    last = aud.check_actions_log(problems) if not problems else 0
    valid_until = last
    delivered = {int(t) for t in aud.info['records']}
    for t in sorted(int(t) for t in aud.info['wanted']):
        if t not in delivered or t + 1 > last:
            valid_until = min(valid_until, t)
            break
    return problems, valid_until


def check_records(aud, todo, quiet=True):
    """Replays the environments from the seed to the last epoch in todo and checks those epochs'
    records. Returns (problems, per-record stats); stops at the first record that fails on its own,
    then applies the update rule over the records checked."""
    s, dev = aud.spec, aud.device
    todo = set(todo)
    problems, checked = [], []
    env = aud.env
    env.reset()
    prev = (torch.zeros(s.n_agents), torch.zeros(s.n_agents))
    for k in range(max(todo, default=-1) + 1):
        _, act = aud.actions(k)
        if k not in todo:
            for t in range(s.horizon):
                env.step(act[t].numpy())
            prev = (torch.from_numpy(env.rewards.copy()), torch.from_numpy(env.terminals.copy()))
            continue
        try:
            before, after = split_record((aud.run_dir / 'kept' / f'record-{k}.bin').read_bytes(), s)
        except (OSError, ValueError) as e:
            problems.append(f'record {k}: {e}')
            break
        for name, want, have in (('before', aud.commits[k][:3], before), ('after', aud.commits[k + 1][:3], after)):
            if host_state_digests(have) != want:
                problems.append(f'record {k}: the {name} state does not match its commit')
        if not all(torch.isfinite(v).all() for v in before.values()):
            problems.append(f'record {k}: the state before is not finite')
        if problems:
            break
        st = {'epoch': k, **check_epoch(s, env, prev, before, after, act, dev, problems, k)}
        prev = st.pop('_prev')
        checked.append(st)
        if not quiet:
            print(json.dumps(st), flush=True)
        if problems:
            break
        if dev != 'cpu':
            torch.cuda.empty_cache()
    if not problems and checked:
        bits, limit = excess_bits([st['upd_ratio'] for st in checked])
        if bits > limit:
            problems.append(f"the updates lie further from the method's than rounding explains: {bits:.1f} bits "
                            f"over {len(checked)} records (at most {limit:.1f})")
    return problems, checked


def audit(run_dir, device=None, quiet=False, upto=None, max_records=None):
    """Checks a run: precheck, then the delivered records of epochs before state `upto` (default:
    valid_until), at most max_records of them drawn at random. Returns {'ok', 'problems', 'checked',
    'valid_until', 'n_wanted', 'n_delivered'}."""
    aud = Auditor(run_dir, device)
    problems, valid_until = precheck(aud)
    upto = valid_until if upto is None else min(upto, valid_until)
    todo = sorted(int(t) for t in aud.info['records'] if int(t) + 1 <= upto)
    if max_records is not None and len(todo) > max_records:
        todo = sorted(random.SystemRandom().sample(todo, max_records))
    checked = []
    if not problems:
        problems, checked = check_records(aud, todo, quiet)
    return {'ok': not problems, 'problems': problems, 'checked': checked, 'valid_until': valid_until,
            'n_wanted': len(aud.info['wanted']), 'n_delivered': len(aud.info['records'])}


def check_epoch(s, env, prev, before, after, act, dev, problems, k):
    """Replays epoch k through env (at state k) with the logged actions and checks the record."""
    stats = {}
    w32 = before['weights'].to(dev)
    rnn32 = before['rnn'].to(dev)
    outs = {}

    def on_step(t, dec, sampled, taken):
        outs.setdefault('dec', []).append(dec)
        outs.setdefault('sampled', []).append(sampled)

    # Rollout in float32, stepping the env; record the batch for the float64 rollout and the update.
    batch32, carry32, prev_after = rollout(s, env, w32, rnn32, k, prev, actions=act, on_step=on_step)
    sampled32 = torch.stack(outs['sampled'])
    diff = (sampled32 != act.to(dev)).any(-1)
    n_diff = int(diff.sum())
    # float64 forward over the same observations (no env stepping): the rounding yardstick.
    w64 = nets.unflatten(before['weights'].to(dev, torch.float64), s.shapes)
    dec64, _ = nets.forward(w64, batch32['obs'].transpose(0, 1).double(), batch32['carry'].double(),
                            batch32['terminals'].transpose(0, 1).double())
    dec64 = dec64.transpose(0, 1)
    far = torch.zeros(0, dtype=torch.float64, device=dev)
    far64 = torch.zeros(0, dtype=torch.float64, device=dev)
    n_diff64 = 0
    for t in range(s.horizon):
        u = uniforms(s, k * s.horizon + t, dev)
        mask = batch32['mask'][t]
        a64, _ = sample(dec64[t], s.act_sizes, mask, u.double())
        d64 = (a64 != sampled32[t]).any(-1)
        n_diff64 += int(d64.sum())
        if d64.any():
            far64 = torch.cat([far64, boundary_distance(dec64[t], s.act_sizes, mask, u, sampled32[t], a64)[d64]])
        if diff[t].any():
            far = torch.cat([far, boundary_distance(outs['dec'][t].double(), s.act_sizes, mask, u, sampled32[t],
                                                    act[t].to(dev))[diff[t]]])
    n_steps = s.horizon * s.n_agents
    far_tol = max(TOL['far_ratio'] * (float(far64.max()) if far64.numel() else 0.0), TOL['far_floor'])
    stats.update({'n_steps': n_steps, 'act_diff': n_diff, 'act_diff_f64': n_diff64,
                  'act_far_max': float(far.max()) if far.numel() else 0.0, 'act_far_tol': far_tol})
    if n_diff > TOL['act_slack'] + TOL['act_frac'] * n_steps:
        problems.append(f"epoch {k}: {n_diff} of {n_steps} logged actions are not the method's samples")
    elif far.numel() and float(far.max()) > far_tol:
        problems.append(f"epoch {k}: a logged action differs from the method's sample {float(far.max()):.3g} "
                        f"from the decision boundary (at most {far_tol:.3g})")
    # carry after the epoch
    carry64 = _carry64(s, before, batch32, prev_after[1], dev)
    d_rnn, d_rnn64 = rel(after['rnn'].to(dev), carry32), rel(carry64, carry32)
    stats.update({'rnn_rel': d_rnn, 'rnn_rel_f64': d_rnn64})
    if d_rnn > max(TOL['ratio'] * d_rnn64, TOL['floor']):
        problems.append(f"epoch {k}: the carry after the epoch is {d_rnn:.3g} from the method's "
                        f"(float64: {d_rnn64:.3g})")
    # update, from the record's state on the float32 batch
    w_ref, m_ref = before['weights'].to(dev).clone(), before['momentum'].to(dev).clone()
    update(s, w_ref, m_ref, batch32, k)
    b64 = {key: (v.double() if v.is_floating_point() else v) for key, v in batch32.items()}
    w_64, m_64 = before['weights'].to(dev, torch.float64).clone(), before['momentum'].to(dev, torch.float64).clone()
    update(s, w_64, m_64, b64, k)
    w0 = before['weights'].to(dev)
    d_w, d_m = rel(after['weights'].to(dev), w_ref, w0), rel(after['momentum'].to(dev), m_ref)
    yw, ym = [rel(w_64, w_ref, w0)], [rel(m_64, m_ref)]
    for i in range(TOL['reorders']):
        w_r, m_r = before['weights'].to(dev).clone(), before['momentum'].to(dev).clone()
        update(s, w_r, m_r, batch32, k, shuffle=torch.Generator().manual_seed(k * 1000 + i))
        yw.append(rel(w_r, w_ref, w0))
        ym.append(rel(m_r, m_ref))
    ratio = max(d / max(max(yard), TOL['upd_floor']) for d, yard in ((d_w, yw), (d_m, ym)))
    stats.update({'upd_rel': d_w, 'upd_yard': yw, 'mom_rel': d_m, 'mom_yard': ym, 'upd_ratio': ratio})
    if not np.isfinite(ratio) or ratio > TOL['upd_max']:
        problems.append(f"epoch {k}: after the update, the state lies {ratio:.3g} times the rounding yardstick "
                        f"from the method's (weights {d_w:.3g}, momentum {d_m:.3g})")
    stats['_prev'] = prev_after
    return stats


def _carry64(s, before, batch, last_term, dev):
    """The float64 carry after the epoch over batch's inputs, zeroed where the last step ended."""
    w64 = nets.unflatten(before['weights'].to(dev, torch.float64), s.shapes)
    _, h = nets.forward(w64, batch['obs'].transpose(0, 1).double(), batch['carry'].double(),
                        batch['terminals'].transpose(0, 1).double())
    return torch.where(last_term.to(dev)[None, :, None] != 0, torch.zeros_like(h), h)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run_dir')
    ap.add_argument('--device')
    ap.add_argument('--max-records', type=int, help='check at most this many records, drawn at random')
    a = ap.parse_args(argv)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    r = audit(a.run_dir, a.device, max_records=a.max_records)
    (Path(a.run_dir) / 'audit.json').write_text(json.dumps(r, indent=1))
    print('ok' if r['ok'] else 'FAILED', *r['problems'], sep='\n')
    print(f"{len(r['checked'])} records checked of {r['n_wanted']} wanted; policies count up to state {r['valid_until']}")
    return 0 if r['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
