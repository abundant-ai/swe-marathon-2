"""Vendor FlashRL into the oracle trainer and write the method's per-environment settings.

- solution/trainer/vendor/flashrl/: the `flashrl` package at the pinned commit, unchanged, + LICENSE.
- environment/rlspeed/envs/<name>/env.json `train` blocks: FlashRL's training configuration for each
  public environment, i.e. train.py's defaults (HPARAMS and its argparse defaults) overridden by the
  env's CONFIGS entry, minus env_kwargs (those are part of env.json).
- the private environments' TRAIN blocks (common/private_envs/private_envs.py) come from PRIVATE
  below; this script checks that they agree.

Usage: python make_oracle.py FLASHRL_DIR   (FLASHRL_DIR checked out at the pinned commit)
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parents[1]
TRAINER = TASK / 'solution' / 'trainer'
PIN = '64a404b7ab6388ea147eb9b857ab1b80bae57a1a'
NET_DEFAULTS = {'net': 'mlp', 'n_hidden': 64, 'n_layers': 1, 'n_agents': 4096, 'embed': None}  # train.py
# Private environments: the fastest configuration of the sweeps (scripts/sweep, README development log),
# applied over train.py's defaults like FlashRL's own CONFIGS entries.
MLP = {'net': 'mlp', 'n_hidden': 128, 'n_layers': 2, 'n_agents': 4096, 'n_steps': 128, 'cooldown': .2}
PRIVATE = {
    'maze': MLP | {'gamma': .99, 'lr': .005, 'entropy_coef': .03, 'n_epochs': 5000},
    'recall': {'net': 'mingru', 'n_hidden': 64, 'n_layers': 2, 'n_agents': 4096, 'n_steps': 64, 'gamma': .9,
               'cooldown': .2, 'n_epochs': 3000, 'optim': 'muon'},
    'swingup': MLP | {'gamma': .99, 'n_steps': 256, 'n_epochs': 3000},
    'catch': MLP | {'embed': {'patch_size': 4, 'embed_dim': 8}, 'gamma': .95, 'n_epochs': 1000},
    'workshop': MLP | {'gamma': .99, 'n_epochs': 1000},
    'forager': MLP | {'gamma': .995, 'n_steps': 256, 'n_epochs': 500, 'entropy_coef': .02},
}


def main(flashrl_dir):
    flashrl_dir = Path(flashrl_dir).resolve()
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=flashrl_dir, capture_output=True, text=True,
                          check=True).stdout.strip()
    assert head == PIN, f'FlashRL checkout is at {head}, not {PIN}'
    vendor = TRAINER / 'vendor'
    shutil.rmtree(vendor, ignore_errors=True)
    shutil.copytree(flashrl_dir / 'flashrl', vendor / 'flashrl',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copy(flashrl_dir / 'LICENSE', vendor / 'LICENSE-flashrl')
    (vendor / 'FLASHRL_COMMIT').write_text(PIN + '\n')
    sys.path.insert(0, str(flashrl_dir))
    import flashrl as frl
    from train import HPARAMS
    sys.path.insert(0, str(TASK / 'scripts' / 'envpkg'))
    from build_public_envs import PUBLIC
    configs = {}
    for cls_name, config, _ in PUBLIC:
        Env = frl.env.ENVS[cls_name]
        cfg = {k: v for k, v in Env.CONFIGS[config].items() if k not in ('env_kwargs', 'threshold')}
        merged = HPARAMS | NET_DEFAULTS | cfg
        name = f"{Env(n_agents=64, device='cpu', **Env.CONFIGS[config].get('env_kwargs', {})).name}-{config}"
        configs[name] = merged
    for name, cfg in configs.items():
        p = TASK / 'environment' / 'rlspeed' / 'envs' / name / 'env.json'
        doc = json.loads(p.read_text())
        doc['train'] = train_block(cfg, HPARAMS)
        p.write_text(json.dumps(doc, indent=2) + '\n')
    sys.path.insert(0, str(TASK / 'common' / 'private_envs'))
    from private_envs import TRAIN
    for name, cfg in PRIVATE.items():
        assert TRAIN[name] == train_block(HPARAMS | NET_DEFAULTS | cfg, HPARAMS), f'private_envs.TRAIN[{name!r}]'
    print(f'vendored FlashRL {PIN[:8]}; {len(configs)} public train blocks; private TRAIN agrees')


def train_block(cfg, hparams):
    net = {'net': cfg['net'], 'n_hidden': cfg['n_hidden'], 'n_layers': cfg['n_layers'], 'use_norm': True,
           'embed': cfg.get('embed')}
    return {'n_agents': cfg['n_agents'], 'net': net} | {k: cfg[k] for k in hparams}


if __name__ == '__main__':
    main(sys.argv[1])
