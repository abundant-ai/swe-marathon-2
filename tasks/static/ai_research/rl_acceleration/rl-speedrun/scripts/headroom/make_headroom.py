"""Write a throwaway Oddish task that measures the headroom of the fixed-method variant (version A).

It runs FlashRL's own train.py twice on the same configurations and seeds: with the `torch` backend
(the readable implementation of the method) and with the `flash` backend (the fused one). Both start
cold for seed 1. The ratio of their times to target is the room a trainer that runs the same method
has between the slow implementation and FlashRL's.

Usage: python make_headroom.py [GPU]   (default: L40S)
Output: <task>/experiment/headroom/rl-speedrun-headroom-<gpu>/, ready for `oddish run ... -a oracle`.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'replicate'))
sys.path.insert(0, str(HERE.parent / 'gpu_probe'))
import make_replicate  # noqa: E402
from make_gpu_probe import TASK, slug  # noqa: E402

CASES = ['Cookie/pixels', 'Cartpole/state', 'Cartpole/pixels', 'SelfplayPong/pixels', 'Snake/8x8',
         'AtariPong/ram', 'AtariPong/pixels', 'AtariBreakout/ram', 'AtariBreakout/pixels', 'Snake/32x32']
SEEDS = 3

SOLVE = f'''#!/usr/bin/env bash
set -uo pipefail
for b in flash torch; do
  REPLICATE_BACKEND=$b REPLICATE_OUT=/app/replicate/$b python /solution/replicate.py --n-seeds {SEEDS} --only {' '.join(CASES)}
done
'''

TEST = '''#!/usr/bin/env bash
set -uo pipefail
mkdir -p /logs/verifier
ok=1
for b in flash torch; do
  if [ -f /app/replicate/$b/results.json ]; then cp /app/replicate/$b/results.json /logs/verifier/$b.json; else ok=0; fi
done
echo "{\\"reward\\": $ok}" > /logs/verifier/reward.json
'''


def write(gpu):
    src = make_replicate.write(gpu)
    name = f'rl-speedrun-headroom-{slug(gpu)}'
    root = TASK / 'experiment' / 'headroom' / name
    shutil.rmtree(root, ignore_errors=True)
    root.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(src, root)
    toml = (root / 'task.toml').read_text().replace(src.name, name)
    toml = toml.replace('replicate FlashRL\'s published results', 'FlashRL torch vs flash backend times')
    (root / 'task.toml').write_text(toml)
    (root / 'solution' / 'solve.sh').write_text(SOLVE)
    (root / 'tests' / 'test.sh').write_text(TEST)
    return root


if __name__ == '__main__':
    for gpu in sys.argv[1:] or ['L40S']:
        print(write(gpu))
