"""Vendor FlashRL into the oracle trainer and write its per-environment configurations.

- solution/trainer/vendor/flashrl/: the `flashrl` package at the pinned commit, unchanged, + LICENSE.
- solution/trainer/configs.json: env directory name -> FlashRL training configuration, i.e. train.py's
  defaults (HPARAMS and its argparse defaults) overridden by the env's CONFIGS entry, minus env_kwargs
  (those are part of env.json). Private environments are added here once tuned.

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
    configs |= {name: HPARAMS | NET_DEFAULTS | cfg for name, cfg in PRIVATE.items()}
    configs['_default'] = HPARAMS | NET_DEFAULTS  # train.py's untuned defaults, for any other env
    (TRAINER / 'configs.json').write_text(json.dumps(configs, indent=1) + '\n')
    print(f'vendored FlashRL {PIN[:8]}; {len(configs)} configs')


if __name__ == '__main__':
    main(sys.argv[1])
