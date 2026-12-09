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
    """Energy pumping with the cart kept near the middle, then a PD balance (nominal parameters)."""
    F, track, m, l, g = v['max_force'], v['track'], v['pole_mass'], v['half_len'], v['gravity']

    def pol(obs, t, state, g_):
        x, xd, c, s, w = obs.unbind(1)
        th = torch.atan2(s, c)
        energy = .5 * (4 / 3) * m * l ** 2 * w ** 2 + m * g * l * (c - 1)
        pump = (5 * energy * torch.sign(w * c + 1e-9)).clamp(-.5, .5) - .3 * x / track - .15 * xd
        bal = (40 * th + 8 * w + 2 * x + 4 * xd) / F
        return torch.where(c > .8, bal, pump).clamp(-1, 1)[:, None]
    return pol


def catch_policy(v, env, n_obj=5, pw=2):
    """Reads the env's ram (two frames: the current frame starts after the previous one)."""
    h, w = 20, 16
    base = 4 * n_obj + 4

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
            paddle = r[base + 4 * n_obj]
            objs = []
            for i in range(n_obj):
                x, y, dx, kind = r[base + 4 * i:base + 4 * i + 4]
                if kind:
                    steps = h - 1 - y
                    objs.append((steps, landing(x, dx, steps), kind))
            objs.sort()
            bad = [(s, lx) for s, lx, k in objs if k == 2]

            def safe(p, s, bad=bad):  # no bad object lands on paddle position p at step s
                return all(not (bs == s and p <= lx < p + pw) for bs, lx in bad)
            target = paddle
            for steps, lx, kind in objs:  # the soonest reachable good object
                p = min(max(lx - (pw - 1) // 2, 0), w - pw)
                if kind == 1 and abs(p - paddle) <= steps and safe(p, steps):
                    target = p
                    break
            move = 1 if target < paddle else 2 if target > paddle else 0
            nxt = paddle + (move == 2) - (move == 1)
            if not safe(nxt, 0) and not safe(nxt, 1):
                for alt in (0, 1, 2):
                    q = min(max(paddle + (alt == 2) - (alt == 1), 0), w - pw)
                    if safe(q, 0) and safe(q, 1):
                        move = alt
                        break
            out[a, 0] = move
        return out
    return pol


def workshop_policy(v, n_items=3, nk=4):
    """Knows the recipe: goes to the nearest item it can still finish before it expires."""
    recipe = torch.tensor(v['recipe']).view(nk, 2)
    w = 4 + nk

    def pol(obs, t, state, g):
        rel = torch.stack([obs[:, 3 + i * w:5 + i * w] for i in range(n_items)], 1)
        stage = torch.stack([obs[:, 5 + i * w] for i in range(n_items)], 1).long()
        ttl = torch.stack([obs[:, 6 + i * w] for i in range(n_items)], 1)
        kind = torch.stack([obs[:, 7 + i * w:7 + i * w + nk].argmax(1) for i in range(n_items)], 1)
        d = rel.abs().sum(2)
        cost = torch.where(ttl > d + (2 - stage), d, 1e9 + d)
        i = cost.argmin(1, keepdim=True)
        dx, dy = rel[:, :, 0].gather(1, i)[:, 0], rel[:, :, 1].gather(1, i)[:, 0]
        k, st = kind.gather(1, i)[:, 0], stage.gather(1, i)[:, 0].clamp(max=1)
        here = (dx == 0) & (dy == 0)
        move = torch.where(here, 0, step_toward(dx, dy))
        tool = torch.where(here, recipe[k, st], 0)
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
