"""Write a throwaway Oddish task whose oracle runs calibrate.py on one GPU type.

Usage: python make_calibrate.py [GPU]   (default: L40S)
Output: <task>/experiment/calibrate/rl-speedrun-calibrate-<gpu>/, ready for `oddish run ... -a oracle`.
The image is the task's own environment/Dockerfile plus FlashRL at /opt/flashrl, used only by the
GPU parity check; the oracle trainer brings its vendored copy as in the real task.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'gpu_probe'))
from make_gpu_probe import FLASHRL_COMMIT, TASK, slug

FLASHRL_LAYER = f'''
# Calibration only: FlashRL for the GPU parity check. The agent image never has it.
# provenance-okay
RUN curl -fsSL https://github.com/codingfisch/flashrl/archive/{FLASHRL_COMMIT}.tar.gz | tar xz -C /opt \\
 && mv /opt/flashrl-{FLASHRL_COMMIT} /opt/flashrl
'''

TASK_TOML = '''schema_version = "1.4"

[task]
name = "abundant/{name}"
description = "Development run for rl-speedrun: GPU parity, eval noise and oracle time to target on one {gpu}."
authors = [{{ name = "rl-speedrun authors", email = "noreply@abundant.ai" }}]

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 18000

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

INSTRUCTION = '''# rl-speedrun calibration

This task measures the reference trainer on this machine's GPU. Its reference solution does the
measuring; there is nothing to build.
'''

SOLVE = '''#!/usr/bin/env bash
set -uo pipefail
mkdir -p /solution/environment
ln -sfn /opt/rlspeed /solution/environment/rlspeed  # parity_cpu.py finds rlspeed beside its scripts dir
python /solution/calibrate.py "$@"
'''

TEST = '''#!/usr/bin/env bash
set -uo pipefail
mkdir -p /logs/verifier
if [ -f /app/calibrate/results.json ]; then
  cp /app/calibrate/results.json /logs/verifier/calibrate.json
  cp /app/calibrate/logs.tgz /logs/verifier/calibrate-logs.tgz 2>/dev/null || true
  echo '{"score_raw": 1.0, "metric": "calibration results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 1.0}' > /logs/verifier/reward.json
else
  echo '{"score_raw": 0.0, "metric": "calibration results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 0.0}' > /logs/verifier/reward.json
fi
'''


def write(gpu):
    name = f'rl-speedrun-calibrate-{slug(gpu)}'
    root = TASK / 'experiment' / 'calibrate' / name
    shutil.rmtree(root, ignore_errors=True)
    for sub in ('environment', 'solution/scripts', 'tests'):
        (root / sub).mkdir(parents=True)
    (root / 'task.toml').write_text(TASK_TOML.format(name=name, gpu=gpu))
    (root / 'instruction.md').write_text(INSTRUCTION)
    env_src = TASK / 'environment'
    dockerfile = (env_src / 'Dockerfile').read_text()
    head, sep, tail = dockerfile.partition('ENV PATH=')
    (root / 'environment' / 'Dockerfile').write_text(head + FLASHRL_LAYER.lstrip('\n') + sep + tail)
    shutil.copy(env_src / 'requirements.txt', root / 'environment' / 'requirements.txt')
    ignore = shutil.ignore_patterns('__pycache__', '.ruff_cache', '*.pyc')
    shutil.copytree(env_src / 'rlspeed', root / 'environment' / 'rlspeed', ignore=ignore)
    (root / 'environment' / '.dockerignore').write_text('**/.git\n**/__pycache__\n')
    shutil.copytree(TASK / 'solution' / 'trainer', root / 'solution' / 'trainer', ignore=ignore)
    shutil.copytree(TASK / 'scripts' / 'envpkg', root / 'solution' / 'scripts' / 'envpkg', ignore=ignore)
    shutil.copy(HERE / 'calibrate.py', root / 'solution' / 'calibrate.py')
    (root / 'solution' / 'solve.sh').write_text(SOLVE)
    (root / 'tests' / 'test.sh').write_text(TEST)
    for script in (root / 'solution' / 'solve.sh', root / 'tests' / 'test.sh'):
        script.chmod(0o755)
    return root


if __name__ == '__main__':
    for gpu in sys.argv[1:] or ['L40S']:
        print(write(gpu))
