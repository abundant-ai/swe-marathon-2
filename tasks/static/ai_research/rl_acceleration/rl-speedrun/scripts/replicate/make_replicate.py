"""Write a throwaway Oddish task whose oracle runs replicate.py on one GPU type.

Usage: python make_replicate.py [GPU]   (default: L40S)
Output: <task>/experiment/replicate/rl-speedrun-replicate-<gpu>/, ready for `oddish run ... -a oracle`.
The image is the GPU probe's: FlashRL at the pinned commit with its test extras.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'gpu_probe'))
from make_gpu_probe import DOCKERFILE, TASK, slug

TASK_TOML = '''schema_version = "1.4"

[task]
name = "abundant/{name}"
description = "Development run for rl-speedrun: replicate FlashRL's published results on one {gpu}."
authors = [{{ name = "rl-speedrun authors", email = "noreply@abundant.ai" }}]

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 10800

[environment]
network_mode = "no-network"
build_timeout_sec = 3600
cpus = 8
memory_mb = 65536
storage_mb = 102400
gpus = 1
gpu_types = ["{gpu}"]
workdir = "/app"

[environment.env]
PROBE_GPU = "{gpu}"

[verifier]
timeout_sec = 600
'''

INSTRUCTION = '''# FlashRL replication

This task reruns FlashRL's tuned configurations on this machine's GPU. Its reference solution does
the measuring; there is nothing to build.
'''

SOLVE = '''#!/usr/bin/env bash
set -uo pipefail
python /solution/replicate.py "$@"
'''

TEST = '''#!/usr/bin/env bash
set -uo pipefail
mkdir -p /logs/verifier
if [ -f /app/replicate/results.json ]; then
  cp /app/replicate/results.json /logs/verifier/replicate.json
  tar czf /logs/verifier/replicate-logs.tgz -C /app/replicate logs 2>/dev/null || true
  echo '{"score_raw": 1.0, "metric": "replication results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 1.0}' > /logs/verifier/reward.json
else
  echo '{"score_raw": 0.0, "metric": "replication results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 0.0}' > /logs/verifier/reward.json
fi
'''


def write(gpu):
    name = f'rl-speedrun-replicate-{slug(gpu)}'
    root = TASK / 'experiment' / 'replicate' / name
    shutil.rmtree(root, ignore_errors=True)
    for sub in ('environment', 'solution', 'tests'):
        (root / sub).mkdir(parents=True)
    (root / 'task.toml').write_text(TASK_TOML.format(name=name, gpu=gpu))
    (root / 'instruction.md').write_text(INSTRUCTION)
    (root / 'environment' / 'Dockerfile').write_text(DOCKERFILE)
    (root / 'environment' / '.dockerignore').write_text('**/.git\n')
    shutil.copy(HERE / 'replicate.py', root / 'solution' / 'replicate.py')
    (root / 'solution' / 'solve.sh').write_text(SOLVE)
    (root / 'tests' / 'test.sh').write_text(TEST)
    for script in (root / 'solution' / 'solve.sh', root / 'tests' / 'test.sh'):
        script.chmod(0o755)
    return root


if __name__ == '__main__':
    for gpu in sys.argv[1:] or ['L40S']:
        print(write(gpu))
