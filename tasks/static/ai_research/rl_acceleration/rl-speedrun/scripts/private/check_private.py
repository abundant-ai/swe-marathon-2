"""Sanity-check the private environments on the CPU: they build, random play stays below the target,
and a scripted policy that knows the configuration reaches it.

Usage: python check_private.py [--seeds 3] [--only NAME ...] [--device cpu]
Prints, per environment and seed, the target metric of random play and of the scripted policy.
"""
import argparse
import math
import sys
import tempfile
from pathlib import Path

import torch

TASK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK / 'environment' / 'rlspeed'))
sys.path.insert(0, str(TASK / 'common' / 'private_envs'))
import private_envs as pe
from rlspeed import Env


def run(env, policy, n_steps, metric_row, seed=0):
    g = torch.Generator().manual_seed(seed)
    dev = env.device

    def rand():
        return torch.rand(env.n_envs, env.n_rands, generator=g).to(dev)

    env.reset(rand())
    n = env.n_agents
    reward = torch.zeros(n, device=dev)
    done = torch.zeros(n, dtype=torch.int8, device=dev)
    metrics = torch.full((max(1, len(env.env_metrics)), n), math.nan, device=dev)
    vals = []
    state = {}
    for t in range(n_steps):
        obs = env.get_obs()
        act = policy(obs, t, state, g).float().to(dev).contiguous()
        env.step(act, rand(), reward, done, metrics)
        state['done'] = done.bool().cpu()
        v = metrics[metric_row]
        vals.append(v[~v.isnan()].cpu())
    v = torch.cat(vals)
    return (v.mean().item() if len(v) else math.nan), len(v)


def random_policy(env):
    def pol(obs, t, state, g):
        n = obs.shape[0]
        cols = [torch.rand(n, env.n_cont_acts, generator=g) * 2 - 1]
        cols += [torch.randint(0, d, (n, 1), generator=g).float() for d in env.disc_acts]
        return torch.cat(cols, 1)
    return pol


# scripted policies: obs -> actions, knowing the drawn configuration ---------------------------

MOVES = {(0, 0): 0, (-1, 0): 1, (1, 0): 2, (0, -1): 3, (0, 1): 4}


def step_toward(dx, dy):
    """Action for a move that reduces |dx| first, then |dy| (dx, dy: target - position)."""
    out = torch.zeros(dx.shape[0], dtype=torch.long)
    out[dx < 0], out[dx > 0] = 1, 2
    out[(dx == 0) & (dy < 0)], out[(dx == 0) & (dy > 0)] = 3, 4
    return out


def maze_policy(v):
    size = v['size']
    wall = [[(v['walls'][y] >> x) & 1 for x in range(size)] for y in range(size)]
    dist = pe._bfs(wall, (v['exit_x'], v['exit_y']))
    best = torch.zeros(size, size, dtype=torch.long)
    for (x, y), d in dist.items():
        for (dx, dy), a in MOVES.items():
            if dist.get((x + dx, y + dy), 1e9) < d:
                best[y, x] = a

    def pol(obs, t, state, g):
        x, y = obs[:, 0].long(), obs[:, 1].long()
        return best[y, x][:, None]
    return pol


def recall_policy(v):
    k = 4

    def pol(obs, t, state, g):
        n = obs.shape[0]
        if 'seq' not in state:
            state['seq'] = torch.zeros(n, v['n_show'], dtype=torch.long)
            state['t'] = torch.zeros(n, dtype=torch.long)
        if 'done' in state:
            state['t'][state['done']] = 0
        tt = state['t']
        showing = obs[:, k] > .5
        idx = tt.clamp(max=v['n_show'] - 1)
        sym = obs[:, :k].argmax(1)
        state['seq'][showing, idx[showing]] = sym[showing]
        ask = (tt - v['n_show'] - v['delay']).clamp(0, v['n_show'] - 1)
        act = state['seq'].gather(1, ask[:, None])
        state['t'] = tt + 1
        return act
    return pol


def swingup_policy(v):
    def pol(obs, t, state, g):
        c, s, w = obs[:, 0], obs[:, 1], obs[:, 2]
        theta = torch.atan2(s, c)
        energy = .5 * w ** 2 / 3 * v['length'] - 1.5 * v['gravity'] / v['length'] * (1 - c) * v['length'] / 3
        pump = torch.sign(w * c + 1e-6) * torch.sign(-energy + 1e-6)
        pump = torch.where(c < .0, torch.sign(w + 1e-6), pump)
        hold = (-6 * theta - 1.5 * w).clamp(-1, 1)
        return torch.where(c > .85, hold, pump)[:, None]
    return pol


def catch_policy(v, env):
    """Reads the env's ram (two frames: the current frame's objects start at byte 16)."""
    h, w, pw = 20, 16, 3

    def landing(x, dx, steps):
        for _ in range(steps):
            nx = x + dx
            if nx < 0 or nx >= w:
                dx = -dx
                nx = x + dx
            x = nx
        return x

    def pol(obs, t, state, g):
        ram = env.ram.cpu().to(torch.int8)
        out = torch.zeros(ram.shape[0], 1)
        for a in range(ram.shape[0]):
            r = ram[a].tolist()
            paddle = r[16 + 12]
            objs = []
            for i in range(3):
                x, y, dx, kind = r[16 + 4 * i:20 + 4 * i]
                if kind:
                    steps = h - 1 - y
                    objs.append((steps, landing(x, dx, steps), kind))
            objs.sort()
            target = paddle + 1
            for steps, lx, kind in objs:
                if kind == 1 and abs(lx - (paddle + 1)) <= steps + 1:
                    target = lx
                    break
            for steps, lx, kind in objs:  # a bad one landing soon under the paddle: step aside
                if kind == 2 and steps <= 2 and paddle - 1 <= lx <= paddle + pw:
                    target = paddle + 1 + (3 if lx <= paddle + 1 else -3)
            d = target - (paddle + 1)
            out[a, 0] = 1 if d < 0 else 2 if d > 0 else 0
        return out
    return pol


def workshop_policy(v):
    nk = 3

    def pol(obs, t, state, g):
        rel = [obs[:, 3 + i * (2 + nk):5 + i * (2 + nk)] for i in range(2)]
        kinds = [obs[:, 5 + i * (2 + nk):5 + i * (2 + nk) + nk].argmax(1) for i in range(2)]
        d = [r.abs().sum(1) for r in rel]
        near = (d[1] < d[0]).long()
        dx = torch.where(near == 1, rel[1][:, 0], rel[0][:, 0])
        dy = torch.where(near == 1, rel[1][:, 1], rel[0][:, 1])
        kind = torch.where(near == 1, kinds[1], kinds[0])
        here = (dx == 0) & (dy == 0)
        move = torch.where(here, 0, step_toward(dx, dy))
        tool = torch.where(here, kind + 1, 0)
        return torch.stack([move, tool], 1)
    return pol


def forager_policy(v):
    hx, hy = v['home_x'], v['home_y']
    px = torch.tensor([p[0] - hx for p in v['patches']])
    py = torch.tensor([p[1] - hy for p in v['patches']])

    def pol(obs, t, state, g):
        x, y, carried, energy = obs[:, 0], obs[:, 1], obs[:, 2], obs[:, 3]
        avail = obs[:, 4:] > .5
        to_p = (px[None] - x[:, None]).abs() + (py[None] - y[:, None]).abs()
        back = px.abs() + py.abs()
        ok = avail & (to_p + back[None] + 1 < energy[:, None])
        cost = torch.where(ok, to_p, 1e9)
        i = cost.argmin(1)
        has = ok.any(1) & (carried < v['capacity'])
        tx = torch.where(has, px[i], 0)
        ty = torch.where(has, py[i], 0)
        return step_toward(tx - x, ty - y)[:, None]
    return pol


SCRIPTED = {'maze': maze_policy, 'recall': recall_policy, 'swingup': swingup_policy, 'catch': catch_policy,
            'workshop': workshop_policy, 'forager': forager_policy}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seeds', type=int, default=3)
    ap.add_argument('--only', nargs='*')
    ap.add_argument('--device', default='cpu')
    ap.add_argument('--agents', type=int, default=1024)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix='private-'))
    for name in a.only or pe.PRIVATE:
        for seed in range(a.seeds):
            d = tmp / f'{name}-{seed}'
            values = pe.make_env_dir(name, seed, d)
            env = Env(d, n_agents=a.agents, device=a.device)
            row = env.env_metrics.index(pe.PRIVATE[name]['target']['metric'])
            n_steps = pe.PRIVATE[name]['n_steps']
            r, nr = run(env, random_policy(env), n_steps, row)
            env = Env(d, n_agents=a.agents, device=a.device)
            pol = SCRIPTED[name](values, env) if name == 'catch' else SCRIPTED[name](values)
            s, ns = run(env, pol, n_steps, row)
            th = pe.PRIVATE[name]['target']['threshold']
            print(f'{name:9} seed {seed}: random {r:8.3f} ({nr:6d})  scripted {s:8.3f} ({ns:6d})  threshold {th}  '
                  f'obs {env.obs_shape} acts {env.disc_acts}+{env.n_cont_acts}', flush=True)


if __name__ == '__main__':
    main()
