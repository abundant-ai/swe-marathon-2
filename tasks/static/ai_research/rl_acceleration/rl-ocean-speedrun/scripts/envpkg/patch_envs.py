"""Make Ocean env headers draw all randomness from the per-env generator (env->rng).

Usage: python patch_envs.py OCEAN_DIR [ENV ...]   (default: every env listed below)
Patches, in place, the headers of the envs listed below that call the global rand():
  snake: spawn_snake and spawn_food use rand(); they now use rand_r(&env->rng).
"""
import sys
from pathlib import Path

PATCHES = {
    'snake': [('rand() % (env->height - 1)', 'rand_r(&env->rng) % (env->height - 1)', 2),
              ('rand() % (env->width - 1)', 'rand_r(&env->rng) % (env->width - 1)', 2)],
}


def main():
    ocean = Path(sys.argv[1])
    names = sys.argv[2:] or list(PATCHES)
    for env, subs in PATCHES.items():
        if env not in names:
            continue
        p = ocean / env / f'{env}.h'
        if not p.exists():
            continue
        s = p.read_text()
        for old, new, count in subs:
            assert s.count(old) == count, (env, old, s.count(old))
            s = s.replace(old, new)
        assert 'rand()' not in s, env
        p.write_text(s)
        print('patched', p)


if __name__ == '__main__':
    main()
