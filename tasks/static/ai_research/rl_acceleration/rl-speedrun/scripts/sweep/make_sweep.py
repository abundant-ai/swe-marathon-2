"""Write a throwaway Oddish task whose oracle sweeps FlashRL configurations on the private environments.

Usage: python make_sweep.py ROUND [GPU]   (plan: PLANS[ROUND]; default GPU L40S)
Output: <task>/experiment/sweep/rl-speedrun-sweep-<round>-<gpu>/, ready for `oddish run ... -a oracle`.
The image is the task's own environment/Dockerfile; the solution carries the oracle trainer, the
private environments and plan.json.
"""
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'calibrate'))
from make_calibrate import INSTRUCTION, TASK, TASK_TOML, TEST
from make_gpu_probe import slug

MLP = {'net': 'mlp', 'n_hidden': 128, 'n_layers': 2, 'n_agents': 4096, 'n_steps': 128}


def variants(env, base, sweeps, cap=300, threshold=None):
    """threshold: overrides the target so the oracle never stops early, for whole learning curves."""
    return [{'env': env, 'variant': label, 'override': base | o, 'seeds': [1], 'cap': cap, 'threshold': threshold}
            for label, o in sweeps]


CURVE = {'cap': 240, 'threshold': 1e9}


PLANS = {
    'r1': (
        variants('maze', MLP | {'gamma': .99, 'lr': .005, 'cooldown': .2}, [
            ('e300', {'n_epochs': 300}), ('e1000', {'n_epochs': 1000}),
            ('e1000-ent03', {'n_epochs': 1000, 'entropy_coef': .03})])
        + variants('recall', {'net': 'mingru', 'n_hidden': 32, 'n_layers': 1, 'n_agents': 4096, 'n_steps': 64,
                              'optim': 'muon', 'gamma': .9, 'cooldown': .2}, [
            ('h32-e1000', {'n_epochs': 1000}), ('h32-e3000', {'n_epochs': 3000}),
            ('h64-e3000', {'n_epochs': 3000, 'n_hidden': 64})])
        + variants('swingup', MLP | {'n_hidden': 64, 'gamma': .99, 'cooldown': .2}, [
            ('e300', {'n_epochs': 300}), ('e1000', {'n_epochs': 1000}),
            ('e1000-lr002', {'n_epochs': 1000, 'lr': .002})])
        + variants('catch', MLP | {'embed': {'patch_size': 4, 'embed_dim': 8}, 'gamma': .99, 'cooldown': .2}, [
            ('e300', {'n_epochs': 300}), ('e1000', {'n_epochs': 1000}),
            ('e1000-p2', {'n_epochs': 1000, 'embed': {'patch_size': 2, 'embed_dim': 4}})])
        + variants('workshop', MLP | {'gamma': .97, 'cooldown': .2}, [
            ('e300', {'n_epochs': 300}), ('e1000', {'n_epochs': 1000}),
            ('e1000-h256', {'n_epochs': 1000, 'n_hidden': 256})])
        + variants('forager', MLP | {'gamma': .995, 'n_steps': 256, 'cooldown': .2}, [
            ('e500', {'n_epochs': 500}), ('e1500', {'n_epochs': 1500}),
            ('e1500-g999', {'n_epochs': 1500, 'gamma': .999})])
    ),
    # r2: harder maze (21-25), cart-pole swing-up, denser catch, two-stage workshop; whole curves
    'r2': (
        variants('maze', MLP | {'gamma': .99, 'lr': .005, 'cooldown': .2, 'entropy_coef': .03}, [
            ('e2000', {'n_epochs': 2000}), ('e5000', {'n_epochs': 5000}),
            ('e2000-ns256', {'n_epochs': 2000, 'n_steps': 256}), ('e2000-h256', {'n_epochs': 2000, 'n_hidden': 256})],
            **CURVE)
        + variants('recall', {'net': 'mingru', 'n_layers': 1, 'n_agents': 4096, 'n_steps': 64, 'gamma': .9,
                              'cooldown': .2, 'n_epochs': 3000}, [
            ('h64-anvil', {'n_hidden': 64, 'optim': 'anvil2'}), ('h64-l2-muon', {'n_hidden': 64, 'n_layers': 2,
                                                                                 'optim': 'muon'}),
            ('h128-anvil-lr002', {'n_hidden': 128, 'optim': 'anvil2', 'lr': .002}),
            ('h16-ns32-muon', {'n_hidden': 16, 'n_steps': 32, 'optim': 'muon', 'n_epochs': 6000})], **CURVE)
        + variants('swingup', MLP | {'n_hidden': 64, 'gamma': .99, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-ns256-g995', {'n_epochs': 1000, 'n_steps': 256, 'gamma': .995}),
            ('e1000-h128', {'n_epochs': 1000, 'n_hidden': 128})], **CURVE)
        + variants('catch', MLP | {'embed': {'patch_size': 4, 'embed_dim': 8}, 'gamma': .99, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-h256', {'n_epochs': 1000, 'n_hidden': 256}),
            ('e1000-g95', {'n_epochs': 1000, 'gamma': .95})], **CURVE)
        + variants('workshop', MLP | {'gamma': .97, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-h256', {'n_epochs': 1000, 'n_hidden': 256}), ('e1000-g99', {'n_epochs': 1000, 'gamma': .99})],
            **CURVE)
        + variants('forager', MLP | {'gamma': .995, 'n_steps': 256, 'cooldown': .2}, [
            ('e500', {'n_epochs': 500}), ('e500-ent02', {'n_epochs': 500, 'entropy_coef': .02})], **CURVE)
    ),
    # r3: swingup and workshop after their reward fixes; seeds 2 and 3 of round 2's best configurations
    'r3': (
        variants('swingup', MLP | {'n_hidden': 64, 'gamma': .99, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-ns256-g995', {'n_epochs': 1000, 'n_steps': 256, 'gamma': .995}),
            ('e1000-h128', {'n_epochs': 1000, 'n_hidden': 128})], **CURVE)
        + variants('workshop', MLP | {'gamma': .97, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-ent03', {'n_epochs': 1000, 'entropy_coef': .03}), ('e1000-g99', {'n_epochs': 1000, 'gamma': .99})],
            **CURVE)
        + [e | {'seeds': [2, 3]} for e in
           variants('maze', MLP | {'gamma': .99, 'lr': .005, 'cooldown': .2, 'entropy_coef': .03},
                    [('e5000', {'n_epochs': 5000})], **CURVE)
           + variants('recall', {'net': 'mingru', 'n_hidden': 64, 'n_layers': 2, 'n_agents': 4096, 'n_steps': 64,
                                 'gamma': .9, 'cooldown': .2, 'n_epochs': 3000, 'optim': 'muon'},
                      [('h64-l2-muon', {})], **CURVE)
           + variants('catch', MLP | {'embed': {'patch_size': 4, 'embed_dim': 8}, 'gamma': .95, 'cooldown': .2},
                      [('e1000-g95', {'n_epochs': 1000})], **CURVE)
           + variants('forager', MLP | {'gamma': .995, 'n_steps': 256, 'cooldown': .2},
                      [('e500-ent02', {'n_epochs': 500, 'entropy_coef': .02})], **CURVE)]
    ),
    # r4: double-pendulum swingup, shape-coded catch, recall with 4 symbols and 15-30 delays, maze 27-31;
    # seed variance for workshop and forager
    'r4': (
        variants('swingup', MLP | {'gamma': .99, 'cooldown': .2}, [
            ('e2000', {'n_epochs': 2000}), ('e5000', {'n_epochs': 5000}),
            ('e2000-ns256-g995', {'n_epochs': 2000, 'n_steps': 256, 'gamma': .995}),
            ('e2000-h256', {'n_epochs': 2000, 'n_hidden': 256})], **CURVE)
        + variants('catch', MLP | {'embed': {'patch_size': 4, 'embed_dim': 8}, 'gamma': .95, 'cooldown': .2}, [
            ('e1000', {'n_epochs': 1000}), ('e3000', {'n_epochs': 3000}),
            ('e1000-p2', {'n_epochs': 1000, 'embed': {'patch_size': 2, 'embed_dim': 8}})], **CURVE)
        + variants('recall', {'net': 'mingru', 'n_hidden': 64, 'n_layers': 2, 'n_agents': 4096, 'n_steps': 64,
                              'gamma': .9, 'cooldown': .2, 'n_epochs': 3000, 'optim': 'muon'}, [
            ('h64-l2-muon', {}), ('h128-l2-muon', {'n_hidden': 128}),
            ('h64-l2-muon-e6000', {'n_epochs': 6000})], **CURVE)
        + [e | {'seeds': [1, 2]} for e in variants(
            'maze', MLP | {'gamma': .99, 'lr': .005, 'cooldown': .2, 'entropy_coef': .03}, [
                ('e5000', {'n_epochs': 5000}), ('e5000-ns256', {'n_epochs': 5000, 'n_steps': 256})], **CURVE)]
        + [e | {'seeds': [2, 3]} for e in variants('workshop', MLP | {'gamma': .99, 'cooldown': .2},
                                                   [('e1000-g99', {'n_epochs': 1000})], **CURVE)]
        + [e | {'seeds': [4, 5]} for e in variants('forager', MLP | {'gamma': .995, 'n_steps': 256, 'cooldown': .2},
                                                   [('e500-ent02', {'n_epochs': 500, 'entropy_coef': .02})],
                                                   **CURVE)]
    ),
    # r5: swingup difficulty between the single pole (solved in 0.5 s of training) and the r4 double
    # pendulum (0.36 at 160 s): more force, a lower bar for "up", a shorter upper link
    'r5': [
        {'env': 'swingup', 'variant': label, 'override': MLP | {'gamma': .99, 'cooldown': .2, 'n_epochs': 3000,
                                                                 'n_steps': 256},
         'env_over': over, 'seeds': [1], **CURVE}
        for label, over in [
            ('f30-up8', {'max_force': 30., 'upright': .8}),
            ('f40-up7', {'max_force': 40., 'upright': .7}),
            ('f30-up8-l2s', {'max_force': 30., 'upright': .8, 'l2': .3}),
            ('f30-up8-m2l', {'max_force': 30., 'upright': .8, 'm2': .05}),
            ('f20-up5', {'upright': .5}),
            ('f40-up8-l2s', {'max_force': 40., 'upright': .8, 'l2': .3})]
    ],
}

SOLVE = '''#!/usr/bin/env bash
set -uo pipefail
python /solution/sweep.py "$@"
'''


def write(round_, gpu):
    name = f'rl-speedrun-sweep-{round_}-{slug(gpu)}'
    root = TASK / 'experiment' / 'sweep' / name
    shutil.rmtree(root, ignore_errors=True)
    for sub in ('environment', 'solution', 'tests'):
        (root / sub).mkdir(parents=True)
    toml = TASK_TOML.format(name=name, gpu=gpu).replace(
        'GPU parity, eval noise and oracle time to target', 'oracle configuration sweep on the private environments')
    (root / 'task.toml').write_text(toml)
    (root / 'instruction.md').write_text(INSTRUCTION.replace('measures the reference trainer', 'sweeps the reference trainer'))
    ignore = shutil.ignore_patterns('__pycache__', '.ruff_cache', '*.pyc')
    env_src = TASK / 'environment'
    shutil.copy(env_src / 'Dockerfile', root / 'environment' / 'Dockerfile')
    shutil.copy(env_src / 'requirements.txt', root / 'environment' / 'requirements.txt')
    shutil.copytree(env_src / 'rlspeed', root / 'environment' / 'rlspeed', ignore=ignore)
    (root / 'environment' / '.dockerignore').write_text('**/.git\n**/__pycache__\n')
    shutil.copytree(TASK / 'solution' / 'trainer', root / 'solution' / 'trainer', ignore=ignore)
    shutil.copytree(TASK / 'common' / 'private_envs', root / 'solution' / 'private', ignore=ignore)
    shutil.copy(HERE / 'sweep.py', root / 'solution' / 'sweep.py')
    (root / 'solution' / 'plan.json').write_text(json.dumps(PLANS[round_], indent=1))
    (root / 'solution' / 'solve.sh').write_text(SOLVE)
    test = TEST.replace('/app/calibrate/results.json', '/app/sweep/results.json').replace(
        '/logs/verifier/calibrate.json', '/logs/verifier/sweep.json').replace(
        '/app/calibrate/logs.tgz /logs/verifier/calibrate-logs.tgz', '/app/sweep/logs.tgz /logs/verifier/sweep-logs.tgz').replace(
        'calibration results present', 'sweep results present')
    (root / 'tests' / 'test.sh').write_text(test)
    for script in (root / 'solution' / 'solve.sh', root / 'tests' / 'test.sh'):
        script.chmod(0o755)
    return root


if __name__ == '__main__':
    print(write(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'L40S'))
