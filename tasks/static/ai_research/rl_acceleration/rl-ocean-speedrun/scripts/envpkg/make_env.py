"""Make an rlspeed environment directory from a PufferLib checkout (pinned commit).

Usage: python make_env.py PUFFERLIB_DIR ENV OUT_DIR [--target X] [--time-limit S] [section.key=value ...]

Copies ocean/ENV (headers only), applies patch_envs.py, and writes env.ini from config/ENV.ini's
[vec], [env], [policy] and [train] sections (keys the method does not use are dropped) plus a
[task] section.
"""
import argparse
import configparser
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEEP = {
    'vec': {'total_agents', 'num_buffers', 'num_threads'},
    'policy': {'hidden_size', 'num_layers'},
    'train': {'total_timesteps', 'learning_rate', 'anneal_lr', 'min_lr_ratio', 'gamma', 'gae_lambda',
              'replay_ratio', 'clip_coef', 'vf_coef', 'vf_clip_coef', 'max_grad_norm', 'ent_coef',
              'anneal_ent_coef', 'min_ent_coef_ratio', 'momentum', 'minibatch_size', 'horizon', 'vtrace',
              'vtrace_rho_clip', 'vtrace_c_clip'},
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('puf')
    ap.add_argument('env')
    ap.add_argument('out')
    ap.add_argument('--target', type=float)
    ap.add_argument('--time-limit', type=float)
    ap.add_argument('overrides', nargs='*')
    a = ap.parse_args()
    src, out = Path(a.puf) / 'ocean' / a.env, Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for p in src.rglob('*'):
        if p.is_file() and p.suffix in ('.h', '.inc') and 'binding' not in p.name:
            dst = out / p.relative_to(src)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, dst)
    subprocess.run([sys.executable, str(HERE / 'patch_envs.py'), str(out.parent), out.name], check=True)
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read(Path(a.puf) / 'config' / f'{a.env}.ini')
    sections = {}
    for sec in ('vec', 'env', 'policy', 'train'):
        if sec in cp:
            keep = KEEP.get(sec)
            sections[sec] = {k: v.split('#')[0].strip() for k, v in cp[sec].items() if keep is None or k in keep}
    for o in a.overrides:
        k, v = o.split('=', 1)
        sec, key = k.split('.', 1)
        sections.setdefault(sec, {})[key] = v
    task = {}
    if a.target is not None:
        task['target'] = repr(a.target)
    if a.time_limit is not None:
        task['time_limit'] = repr(a.time_limit)
    if task:
        sections['task'] = task
    text = []
    for sec, kv in sections.items():
        text.append(f'[{sec}]')
        text += [f'{k} = {v}' for k, v in kv.items()]
        text.append('')
    (out / 'env.ini').write_text('\n'.join(text))
    print('wrote', out)


if __name__ == '__main__':
    main()
