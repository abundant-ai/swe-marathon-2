"""Check rlspeed's env layer against FlashRL's own env classes on the CPU (or GPU with --device cuda).

For each public environment: same reset rand, same random actions and step rands for N steps; the
observations (raw and, for pixel envs, patch-embedded), rewards, dones and metrics must match exactly.
Usage: python parity_cpu.py FLASHRL_DIR [--device cpu|cuda] [--steps N]
"""
import argparse
import json
import sys
from pathlib import Path

import torch

TASK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK / 'environment' / 'rlspeed'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('flashrl')
    ap.add_argument('--device', default='cpu')
    ap.add_argument('--steps', type=int, default=300)
    ap.add_argument('--agents', type=int, default=64)
    a = ap.parse_args()
    sys.path.insert(0, a.flashrl)
    import flashrl as frl
    import rlspeed
    from build_public_envs import PUBLIC
    bad = 0
    for cls_name, config, _ in PUBLIC:
        Env = frl.env.ENVS[cls_name]
        ref = Env(n_agents=a.agents, device=a.device, **Env.CONFIGS[config].get('env_kwargs', {}))
        env_dir = TASK / 'environment' / 'rlspeed' / 'envs' / f'{ref.name}-{config}'
        env = rlspeed.Env(env_dir, n_agents=a.agents, device=a.device)
        same = {k: getattr(ref, k) == getattr(env, k) for k in
                ('n_obs', 'n_act', 'disc_acts', 'n_cont_acts', 'n_rands', 'n_envs', 'obs_shape', 'n_output')}
        embeds = [(None, None)]
        if env.pixel_shape is not None:
            embeds.append((frl.PatchEmbed(ref), rlspeed.PatchEmbed(env)))
        g = torch.Generator().manual_seed(0)
        def rand(n, k, g=g):
            return torch.rand(n, k, generator=g).to(a.device)
        r0 = rand(env.n_envs, env.n_rands)
        ref.reset(r0.clone()); env.reset(r0.clone())
        nm = max(1, len(env.env_metrics))
        diffs = []
        for t in range(a.steps):
            for e_ref, e_env in embeds:
                o1, o2 = ref.get_obs(ref.ram, embed=e_ref), env.get_obs(embed=e_env)
                if not torch.equal(o1, o2):
                    diffs.append((t, 'obs' if e_ref is None else 'embed', (o1 - o2).abs().max().item()))
            cont = (torch.rand(a.agents, env.n_cont_acts, generator=g) * 2 - 1)
            disc = [torch.randint(0, d, (a.agents, 1), generator=g).float() for d in env.disc_acts]
            act = torch.cat([cont, *disc], 1).to(a.device).contiguous()
            r = rand(env.n_envs, env.n_rands)
            outs = []
            for e in (ref, env):
                rew = torch.zeros(a.agents, device=a.device)
                done = torch.zeros(a.agents, dtype=torch.int8, device=a.device)
                met = torch.full((nm, a.agents), float('nan'), device=a.device)
                e.step(act, r.clone(), rew, done, met)
                outs.append((rew, done, met))
            for name, x, y in zip(('reward', 'done', 'metrics'), *outs):
                if not torch.equal(x.nan_to_num(-999), y.nan_to_num(-999)):
                    diffs.append((t, name))
            if not torch.equal(ref.ram, env.ram):
                diffs.append((t, 'ram'))
            if len(diffs) > 5:
                break
        ok = all(same.values()) and not diffs
        bad += not ok
        print(f'{env.name:24} {"OK " if ok else "BAD"} {json.dumps({k: v for k, v in same.items() if not v})} '
              f'{diffs[:5]}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
