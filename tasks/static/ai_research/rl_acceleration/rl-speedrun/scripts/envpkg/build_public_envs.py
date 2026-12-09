"""Write the public environments of the rlspeed package from a FlashRL checkout.

Each FlashRL environment configuration becomes one directory under environment/rlspeed/envs/:
the env's C header (unchanged) and env.json. env.json holds the arguments the FlashRL env class
passes to EnvBase for that configuration (captured by running the class on the CPU), the env's
metrics, its target, its evaluation protocol and (after oracle calibration) its time limit. It
holds no training hyperparameters. core.h and common.h are copied next to the env directories.

Usage: python build_public_envs.py FLASHRL_DIR   (run with a Python that has torch; CPU is enough)
"""
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parents[1]
PKG = TASK / 'environment' / 'rlspeed'
ENVS = PKG / 'envs'

# (FlashRL class, config, evaluation steps per agent). The evaluation horizon must let a good greedy
# policy finish at least one episode on almost every agent; set from the oracle's episode lengths.
PUBLIC = [
    ('Cookie', 'state', 64), ('Cookie', 'hide', 64), ('Cookie', 'pixels', 64),
    ('SelfplayPong', 'state', 1024), ('SelfplayPong', 'pixels', 1024),
    ('Cartpole', 'state', 600), ('Cartpole', 'pixels', 600),
    ('Snake', '8x8', 2048), ('Snake', '32x32', 2048),
    ('AtariPong', 'pixels', 4096), ('AtariPong', 'ram', 4096),
    ('AtariBreakout', 'pixels', 8192), ('AtariBreakout', 'ram', 8192),
    ('G2048', 'state', 4096),
]
EVAL_AGENTS = 1024


def capture(flashrl, Env, config):
    """Instantiate Env for `config` on the CPU and record what it passes to EnvBase.__init__."""
    base = flashrl.env.base.EnvBase
    seen = {}
    orig = base.__init__

    def spy(self, **kwargs):
        seen.update(kwargs)
        orig(self, **kwargs)

    base.__init__ = spy
    try:
        env_kwargs = dict(Env.CONFIGS[config].get('env_kwargs', {}))
        env = Env(n_agents=64, device='cpu', **env_kwargs)
    finally:
        base.__init__ = orig
    seen.pop('n_agents', None)
    seen.pop('device', None)
    spec = {}
    for k, v in seen.items():
        if k == 'config_bytes':
            v = bytes(v).hex()
        elif isinstance(v, tuple):
            v = list(v)
        spec[k] = v
    return env, spec


def main(flashrl_dir):
    sys.path.insert(0, str(flashrl_dir))
    import flashrl
    src = Path(flashrl_dir) / 'flashrl' / 'env'
    shutil.rmtree(ENVS, ignore_errors=True)
    ENVS.mkdir(parents=True)
    for f in ('core.h', 'common.h'):
        shutil.copy(src / f, ENVS / f)
    for cls_name, config, eval_steps in PUBLIC:
        Env = flashrl.env.ENVS[cls_name]
        env, spec = capture(flashrl, Env, config)
        cfg = Env.CONFIGS[config]
        threshold = cfg.get('threshold', Env.TARGET.get('threshold'))
        name = f'{env.name}-{config}'
        out = ENVS / name
        out.mkdir()
        shutil.copy(env.env_h, out / env.env_h.name)
        doc = {
            'name': name,
            'header': env.env_h.name,
            'spec': spec,
            'metrics': list(Env.ENV_METRICS),
            'fps': env.FPS,
            'target': {'metric': Env.TARGET.get('metric', 'return'), 'threshold': threshold},
            'eval': {'n_agents': EVAL_AGENTS, 'n_steps': eval_steps},
            'time_limit_s': None,
        }
        (out / 'env.json').write_text(json.dumps(doc, indent=2) + '\n')
        print(name, doc['target'], f'obs {env.n_obs}', f'acts {env.disc_acts}/{env.n_cont_acts}')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
