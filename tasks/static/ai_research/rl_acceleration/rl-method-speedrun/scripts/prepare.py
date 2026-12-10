"""Stage the verifier's private inputs and build the upload bundle. Author-side; never shipped.

From the repository root:
    uv run --frozen python tasks/static/ai_research/rl_acceleration/rl-method-speedrun/scripts/prepare.py [--hours H]

Writes tests/private/ (git-ignored): the verifier's copy of rlspeed, the private environments,
the image's requirements and reference.json (private seeds, eval seeds and FlashRL's t_ref per
environment, from REFERENCE below). Checks that nothing the candidate can read names grading
internals. Builds dist/<task>/ with only the runtime directories, writing the agent's hours into
the brief and task.toml (12 for final trials; 1 for development smoke trials).
"""
import argparse
import json
import re
import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
NAME = 'swe-m2-airesearch-rl-method-speedrun'
IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '.ruff_cache', '.pytest_cache')

# The private run plan. Seeds draw each run's configuration (common/private_envs); eval seeds seed
# the greedy evaluation. t_ref_s: FlashRL's (the oracle's) lower median time to target (4th fastest
# of its 8 calibration seeds, a miss slower than every hit) on the L40S, measured through this
# verifier's harness (README, development log). Measured 2026-12-10 (Oddish tref-177d0f73).
REFERENCE = {
    'gate': {'env': 'cookie-state', 'time_limit_s': 180, 'eval_seed': 515151},
    'envs': {
        'maze': {'seeds': [7101, 7102, 7103], 'eval_seed': 810000, 't_ref_s': 13.2},
        'recall': {'seeds': [7201, 7202, 7203], 'eval_seed': 820000, 't_ref_s': 13.9},
        'swingup': {'seeds': [7301, 7302, 7303], 'eval_seed': 830000, 't_ref_s': 12.8},
        'catch': {'seeds': [7401, 7402, 7403], 'eval_seed': 840000, 't_ref_s': 15.9},
        'workshop': {'seeds': [7501, 7502, 7503], 'eval_seed': 850000, 't_ref_s': 11.3},
        'forager': {'seeds': [7601, 7602, 7603], 'eval_seed': 860000, 't_ref_s': 12.8},
    },
}
CALIBRATION_SEEDS = list(range(9001, 9009))  # oracle runs that set t_ref; never scored

# Words that must not appear in anything the candidate can read.
FORBIDDEN = ('verifier', 'oracle', 't_ref', 'raw_score', 'reward.json', 'private_envs', 'reference.json',
             'calibrat', 'holdout', 'held-out', 'hidden environment', 'claude', 'anthropic', 'gpt-')


def candidate_problems():
    readable = [TASK / 'instruction.md', TASK / 'environment' / 'Dockerfile',
                *sorted((TASK / 'environment' / 'rlspeed').rglob('*.py')),
                *sorted((TASK / 'environment' / 'rlspeed').rglob('*.json')),
                *sorted((TASK / 'environment' / 'rlspeed').rglob('*.h'))]
    found = []
    for path in readable:
        text = path.read_text().lower()
        found += [f'{path.relative_to(TASK)}: {w}' for w in FORBIDDEN if w in text]
    return found


def stage_private(t_ref_file=None, calibration_cap=None):
    private = TASK / 'tests' / 'private'
    shutil.rmtree(private, ignore_errors=True)
    private.mkdir(parents=True)
    shutil.copytree(TASK / 'environment' / 'rlspeed', private / 'rlspeed', ignore=IGNORE)
    shutil.copy(TASK / 'environment' / 'requirements.txt', private / 'requirements.txt')
    shutil.copytree(TASK / 'common' / 'private_envs' / 'envs', private / 'envs', ignore=IGNORE)
    shutil.copy(TASK / 'common' / 'private_envs' / 'private_envs.py', private / 'private_envs.py')
    ref = json.loads(json.dumps(REFERENCE))
    if t_ref_file:
        for name, t in json.loads(Path(t_ref_file).read_text()).items():
            ref['envs'][name]['t_ref_s'] = t
    if calibration_cap:  # the oracle on the calibration seeds, each run capped at calibration_cap s
        for e in ref['envs'].values():
            e |= {'seeds': CALIBRATION_SEEDS, 't_ref_s': calibration_cap / 16}
    (private / 'reference.json').write_text(json.dumps(ref, indent=1) + '\n')
    return ref


def build_bundle(hours, calibration_cap=None):
    name = NAME + ('-tref' if calibration_cap else '')
    dist = TASK / 'dist' / name
    shutil.rmtree(dist, ignore_errors=True)
    dist.mkdir(parents=True)
    for d in ('environment', 'tests', 'solution'):
        shutil.copytree(TASK / d, dist / d, ignore=IGNORE)
    brief = (TASK / 'instruction.md').read_text()
    brief = re.sub(r'You have \*\*\d+ hours?\*\*', f'You have **{hours} hour{"s" if hours != 1 else ""}**', brief)
    brief = re.sub(r'when the \d+ hours? ends?', f'when the {hours} hour{"s end" if hours != 1 else " ends"}', brief)
    (dist / 'instruction.md').write_text(brief)
    toml = (TASK / 'task.toml').read_text()
    toml = re.sub(r'(\[agent\]\ntimeout_sec = )\d+', rf'\g<1>{hours * 3600}', toml)
    if calibration_cap:
        n_runs = len(REFERENCE['envs']) * len(CALIBRATION_SEEDS)
        toml = toml.replace(f'name = "abundant/{NAME}"', f'name = "abundant/{name}"')
        toml = re.sub(r'(\[verifier\]\n(?:.*\n)*?timeout_sec = )\d+',
                      rf'\g<1>{int(n_runs * (calibration_cap + 120) + 1800)}', toml)
    (dist / 'task.toml').write_text(toml)
    return dist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--hours', type=int, default=12)
    ap.add_argument('--t-ref', help='JSON {env: seconds} overriding REFERENCE t_ref_s (from calibration)')
    ap.add_argument('--calibration', type=float, metavar='CAP_S',
                    help='build dist/<task>-tref: the private runs use the calibration seeds, each capped at CAP_S; '
                         'run it with the oracle and take each environment\'s median time to target as t_ref')
    a = ap.parse_args()
    problems = candidate_problems()
    if problems:
        raise SystemExit('candidate-visible files name grading internals: ' + '; '.join(problems))
    ref = stage_private(a.t_ref, a.calibration)
    missing = [e for e, v in ref['envs'].items() if not v['t_ref_s']]
    dist = build_bundle(a.hours, a.calibration)
    print(f'staged tests/private; bundle {dist} ({a.hours} h)')
    if missing:
        print(f'warning: no t_ref for {missing}: the verifier will refuse to score')


if __name__ == '__main__':
    main()
