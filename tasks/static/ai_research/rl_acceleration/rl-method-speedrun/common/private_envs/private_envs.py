"""The private environments: their headers (envs/), configuration ranges and targets.

Each run of a private environment gets its own configuration, drawn from that environment's range
with the run's seed, and written as an environment directory (header + env.json) like the public
ones. `make_env_dir(name, seed, out_dir)` does that; nothing else in the verifier knows the ranges.
"""
import json
import random
import shutil
import struct
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENVS = HERE / 'envs'
EVAL_AGENTS = 1024


# maze ------------------------------------------------------------------------------------------

def _maze_walls(rng, size, p_loop):
    """A perfect maze on the odd cells of a size x size grid (size odd), plus a few extra openings."""
    wall = [[1] * size for _ in range(size)]
    cells = [(x, y) for y in range(1, size - 1, 2) for x in range(1, size - 1, 2)]
    start = rng.choice(cells)
    wall[start[1]][start[0]] = 0
    stack, seen = [start], {start}
    while stack:
        x, y = stack[-1]
        nbrs = [(x + dx, y + dy) for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2))
                if 0 < x + dx < size - 1 and 0 < y + dy < size - 1 and (x + dx, y + dy) not in seen]
        if not nbrs:
            stack.pop()
            continue
        nx, ny = rng.choice(nbrs)
        wall[(y + ny) // 2][(x + nx) // 2] = 0
        wall[ny][nx] = 0
        seen.add((nx, ny))
        stack.append((nx, ny))
    for y in range(1, size - 1):
        for x in range(1, size - 1):
            if wall[y][x] and (x + y) % 2 == 1 and rng.random() < p_loop:
                wall[y][x] = 0
    return wall


def _bfs(wall, src):
    size = len(wall)
    dist = {src: 0}
    q = deque([src])
    while q:
        x, y = q.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < size and 0 <= ny < size and not wall[ny][nx] and (nx, ny) not in dist:
                dist[(nx, ny)] = dist[(x, y)] + 1
                q.append((nx, ny))
    return dist


def maze_config(rng):
    size = rng.choice([27, 29, 31])
    wall = _maze_walls(rng, size, p_loop=.05)
    open_cells = [(x, y) for y in range(size) for x in range(size) if not wall[y][x]]
    exit_ = rng.choice(open_cells)
    far = max(_bfs(wall, exit_).values())
    max_steps = int(1.5 * far) + 16
    rows = [sum(wall[y][x] << x for x in range(size)) for y in range(size)] + [0] * (32 - size)
    values = {'size': size, 'exit_x': exit_[0], 'exit_y': exit_[1], 'max_steps': max_steps, 'walls': rows}
    return struct.pack('<4i32I', size, exit_[0], exit_[1], max_steps, *rows), values, {}


# the others ------------------------------------------------------------------------------------

def recall_config(rng):
    v = {'n_show': 4, 'delay': rng.randint(15, 30), 'noise': 1.}
    return struct.pack('<iif', v['n_show'], v['delay'], v['noise']), v, {}


def swingup_config(rng, over=None):
    v = {'gravity': 9.8 * rng.uniform(.95, 1.05), 'cart_mass': 1., 'm1': .1 * rng.uniform(.9, 1.1),
         'm2': .05 * rng.uniform(.9, 1.1), 'l1': .5 * rng.uniform(.9, 1.1), 'l2': .5 * rng.uniform(.9, 1.1),
         'max_force': 30. * rng.uniform(.95, 1.05), 'dt': .02, 'track': 2.5, 'upright': .8, 'jitter': .1,
         'damping': .01, 'max_steps': 500, 'hold': 200, 'n_sub': 4}
    keys = ('gravity', 'cart_mass', 'm1', 'm2', 'l1', 'l2', 'max_force', 'dt', 'track', 'upright', 'jitter',
            'damping', 'max_steps', 'hold', 'n_sub')
    v |= over or {}  # development: difficulty sweeps (scripts/sweep)
    return struct.pack('<12f3i', *(v[k] for k in keys)), v, {}


def catch_config(rng):
    v = {'n_drop': 40, 'spawn_every': rng.choice([2, 3]), 'fall_every': 1, 'good_mask': rng.choice([1, 2, 4, 3, 5, 6]),
         'p_drift': .7}
    data = struct.pack('<4if', v['n_drop'], v['spawn_every'], v['fall_every'], v['good_mask'], v['p_drift'])
    return data, v, {}


def workshop_config(rng):
    size = rng.choice([8, 9])
    recipe = [rng.randint(1, 4) for _ in range(8)]  # tool for (kind, stage), kind-major
    v = {'size': size, 'n_items': 20, 'max_steps': 400, 'ttl': 2 * size + rng.randint(2, 6), 'idle_cost': .05,
         'recipe': recipe}
    return struct.pack('<4if8b', v['size'], v['n_items'], v['max_steps'], v['ttl'], v['idle_cost'], *recipe), v, {}


def forager_config(rng):
    size, home = 11, 5
    ring = [(x, y) for y in range(size) for x in range(size) if 4 <= abs(x - home) + abs(y - home) <= 6]
    patches = rng.sample(ring, 6)
    v = {'size': size, 'home_x': home, 'home_y': home, 'max_steps': 1000, 'max_energy': 40, 'capacity': 3,
         'regrow': 30, 'patches': patches}
    data = struct.pack('<7i6b6b', size, home, home, v['max_steps'], v['max_energy'], v['capacity'], v['regrow'],
                       *(p[0] for p in patches), *(p[1] for p in patches))
    return data, v, {}


# name -> header, config draw, spec, metric, target, eval steps
PRIVATE = {
    'maze': {'header': 'maze.h', 'draw': maze_config, 'spec': {'use_pixels': False, 'n_rows': 32},
             'metrics': ['escaped'], 'target': {'metric': 'escaped', 'threshold': .95}, 'n_steps': 512, 'fps': 10},
    'recall': {'header': 'recall.h', 'draw': recall_config, 'spec': {'use_pixels': False, 'n_rows': 1},
               'metrics': ['all_right'], 'target': {'metric': 'all_right', 'threshold': .9}, 'n_steps': 256,
               'fps': 4},
    'swingup': {'header': 'swingup.h', 'draw': swingup_config, 'spec': {'use_pixels': False, 'n_rows': 1},
                'metrics': ['upright'], 'target': {'metric': 'upright', 'threshold': .85}, 'n_steps': 1000,
                'fps': 50},
    'catch': {'header': 'catch.h', 'draw': catch_config,
              'spec': {'use_pixels': True, 'prev_frame': True, 'n_rows': 20, 'pixel_shape': [1, 20, 16]},
              'metrics': ['net_catch'], 'target': {'metric': 'net_catch', 'threshold': .58}, 'n_steps': 512, 'fps': 15},
    'workshop': {'header': 'workshop.h', 'draw': workshop_config, 'spec': {'use_pixels': False, 'n_rows': 9},
                 'metrics': ['right'], 'target': {'metric': 'right', 'threshold': .55}, 'n_steps': 512, 'fps': 8},
    'forager': {'header': 'forager.h', 'draw': forager_config, 'spec': {'use_pixels': False, 'n_rows': 11},
                'metrics': ['deposited'], 'target': {'metric': 'deposited', 'threshold': 120}, 'n_steps': 2048,
                'fps': 15},
}


# The method each environment is trained with (env.json's train block; the verifier adds the run's seed).
# FlashRL settings tuned per environment during development (README, development log).
TRAIN = {
    'maze': {"n_agents": 4096, "net": {"net": "mlp", "n_hidden": 128, "n_layers": 2, "use_norm": True, "embed": None}, "n_epochs": 5000, "n_steps": 128, "lr": 0.005, "gamma": 0.99, "lambda_": 0.95, "optim": "anvil2", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.03, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
    'recall': {"n_agents": 4096, "net": {"net": "mingru", "n_hidden": 64, "n_layers": 2, "use_norm": True, "embed": None}, "n_epochs": 3000, "n_steps": 64, "lr": 0.005, "gamma": 0.9, "lambda_": 0.95, "optim": "muon", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.01, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
    'swingup': {"n_agents": 4096, "net": {"net": "mlp", "n_hidden": 128, "n_layers": 2, "use_norm": True, "embed": None}, "n_epochs": 3000, "n_steps": 256, "lr": 0.005, "gamma": 0.99, "lambda_": 0.95, "optim": "anvil2", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.01, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
    'catch': {"n_agents": 4096, "net": {"net": "mlp", "n_hidden": 128, "n_layers": 2, "use_norm": True, "embed": {"patch_size": 4, "embed_dim": 8}}, "n_epochs": 1000, "n_steps": 128, "lr": 0.005, "gamma": 0.95, "lambda_": 0.95, "optim": "anvil2", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.01, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
    'workshop': {"n_agents": 4096, "net": {"net": "mlp", "n_hidden": 128, "n_layers": 2, "use_norm": True, "embed": None}, "n_epochs": 1000, "n_steps": 128, "lr": 0.005, "gamma": 0.99, "lambda_": 0.95, "optim": "anvil2", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.01, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
    'forager': {"n_agents": 4096, "net": {"net": "mlp", "n_hidden": 128, "n_layers": 2, "use_norm": True, "embed": None}, "n_epochs": 500, "n_steps": 256, "lr": 0.005, "gamma": 0.995, "lambda_": 0.95, "optim": "anvil2", "cooldown": 0.2, "sched_end": 1.0, "entropy_coef": 0.02, "value_coef": 0.5, "b1": 0.9, "b2": 0.999, "eps": 1e-05},
}

def make_env_dir(name, seed, out_dir, threshold=None, over=None):
    """Draw run `seed`'s configuration of private environment `name` into out_dir (header + env.json).
    Returns the drawn values (for the verifier's records, never shown to the trainer)."""
    e = PRIVATE[name]
    rng = random.Random(f'{name}:{seed}')
    data, values, extra_spec = e['draw'](rng, over) if over else e['draw'](rng)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(ENVS / e['header'], out / e['header'])
    target = dict(e['target'])
    if threshold is not None:
        target['threshold'] = threshold
    doc = {'name': name, 'header': e['header'], 'spec': e['spec'] | extra_spec | {'config_bytes': data.hex()},
           'metrics': e['metrics'], 'fps': e['fps'], 'target': target,
           'eval': {'n_agents': EVAL_AGENTS, 'n_steps': e['n_steps']}, 'time_limit_s': None,
           'train': json.loads(json.dumps(TRAIN[name]))}
    (out / 'env.json').write_text(json.dumps(doc, indent=2) + '\n')
    return values
