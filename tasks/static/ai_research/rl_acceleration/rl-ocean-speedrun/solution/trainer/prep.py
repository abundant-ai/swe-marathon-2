"""Per-run preparation: the method's initial weights and PufferLib's config for this environment.

    python3 prep.py ENV_DIR WORK NAME

Writes WORK/init.bin (rlspeed's initial weights for the run's seed, flat float32 in PufferLib's
layout), WORK/config/NAME.ini (env.ini without [task]) and WORK/run.args (the command-line options),
and prints the number of epochs between saved policies.
"""
import configparser
import math
import sys
from pathlib import Path

from rlspeed import config, nets
from rlspeed.env import VecEnv
from rlspeed.method import Spec

POLICIES = 128  # saved policies per full run


def main():
    env_dir, work, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    cfg = config.load(env_dir)
    seed = int(cfg['base']['seed'])
    env = VecEnv(env_dir, cfg, seed, threads=1)
    spec = Spec(cfg, env.obs_size, env.act_sizes)
    (work / 'init.bin').write_bytes(nets.init_weights(spec.shapes, seed).numpy().tobytes())
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read(env_dir / 'env.ini')
    lines = []
    for sec in cp.sections():
        if sec == 'task':
            continue
        lines.append(f'[{sec}]')
        lines += [f'{k} = {v}' for k, v in cp[sec].items()]
        lines.append('')
    (work / 'config').mkdir(exist_ok=True)
    (work / 'config' / f'{name}.ini').write_text('\n'.join(lines))
    args = [f'--base.seed={seed}', '--base.async=0', f'--base.load_model_path={work / "init.bin"}',
            '--base.eval_episodes=0', f'--base.checkpoint_dir={work / "ck"}', f'--base.log_dir={work / "logs"}',
            '--base.checkpoint_interval=0']
    (work / 'run.args').write_text('\n'.join(args) + '\n')
    epochs = int(cfg['train']['total_timesteps']) // (spec.n_agents * spec.horizon)
    print(max(1, math.ceil(epochs / POLICIES)))


if __name__ == '__main__':
    main()
