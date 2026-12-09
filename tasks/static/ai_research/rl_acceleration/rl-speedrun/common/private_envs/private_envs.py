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
    size = rng.choice([13, 15])
    wall = _maze_walls(rng, size, p_loop=.08)
    open_cells = [(x, y) for y in range(size) for x in range(size) if not wall[y][x]]
    exit_ = rng.choice(open_cells)
    far = max(_bfs(wall, exit_).values())
    max_steps = int(1.5 * far) + 16
    rows = [sum(wall[y][x] << x for x in range(size)) for y in range(size)] + [0] * (16 - size)
    values = {'size': size, 'exit_x': exit_[0], 'exit_y': exit_[1], 'max_steps': max_steps, 'walls': rows}
    return struct.pack('<4i16H', size, exit_[0], exit_[1], max_steps, *rows), values, {}


# the others ------------------------------------------------------------------------------------

def recall_config(rng):
    v = {'n_show': 3, 'delay': rng.randint(10, 20), 'noise': 1.}
    return struct.pack('<iif', v['n_show'], v['delay'], v['noise']), v, {}


def swingup_config(rng):
    v = {'gravity': 10. * rng.uniform(.9, 1.1), 'mass': rng.uniform(.9, 1.1), 'length': rng.uniform(.9, 1.1),
         'max_torque': 2. * rng.uniform(.9, 1.), 'dt': .05, 'damping': .1, 'upright_cos': .95,
         'max_steps': 200, 'hold': 100}
    data = struct.pack('<7f2i', *(v[k] for k in ('gravity', 'mass', 'length', 'max_torque', 'dt', 'damping',
                                                  'upright_cos', 'max_steps', 'hold')))
    return data, v, {}


def catch_config(rng):
    v = {'n_drop': 20, 'spawn_every': rng.randint(5, 7), 'fall_every': 1, 'p_good': .6, 'p_drift': .5}
    data = struct.pack('<3i2f', v['n_drop'], v['spawn_every'], v['fall_every'], v['p_good'], v['p_drift'])
    return data, v, {}


def workshop_config(rng):
    size = rng.choice([6, 7])
    v = {'size': size, 'n_items': 12, 'max_steps': 12 * (size + 2), 'idle_cost': .05}
    return struct.pack('<3if', v['size'], v['n_items'], v['max_steps'], v['idle_cost']), v, {}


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
    'maze': {'header': 'maze.h', 'draw': maze_config, 'spec': {'use_pixels': False, 'n_rows': 16},
             'metrics': ['escaped'], 'target': {'metric': 'escaped', 'threshold': .95}, 'n_steps': 512, 'fps': 10},
    'recall': {'header': 'recall.h', 'draw': recall_config, 'spec': {'use_pixels': False, 'n_rows': 1},
               'metrics': ['all_right'], 'target': {'metric': 'all_right', 'threshold': .9}, 'n_steps': 256,
               'fps': 4},
    'swingup': {'header': 'swingup.h', 'draw': swingup_config, 'spec': {'use_pixels': False, 'n_rows': 1},
                'metrics': ['upright'], 'target': {'metric': 'upright', 'threshold': .9}, 'n_steps': 400, 'fps': 20},
    'catch': {'header': 'catch.h', 'draw': catch_config,
              'spec': {'use_pixels': True, 'prev_frame': True, 'n_rows': 20, 'pixel_shape': [1, 20, 16]},
              'metrics': ['net_catch'], 'target': {'metric': 'net_catch', 'threshold': .8}, 'n_steps': 512, 'fps': 15},
    'workshop': {'header': 'workshop.h', 'draw': workshop_config, 'spec': {'use_pixels': False, 'n_rows': 7},
                 'metrics': ['right'], 'target': {'metric': 'right', 'threshold': .9}, 'n_steps': 512, 'fps': 8},
    'forager': {'header': 'forager.h', 'draw': forager_config, 'spec': {'use_pixels': False, 'n_rows': 11},
                'metrics': ['deposited'], 'target': {'metric': 'deposited', 'threshold': 100}, 'n_steps': 2048,
                'fps': 15},
}


def make_env_dir(name, seed, out_dir, threshold=None):
    """Draw run `seed`'s configuration of private environment `name` into out_dir (header + env.json).
    Returns the drawn values (for the verifier's records, never shown to the trainer)."""
    e = PRIVATE[name]
    rng = random.Random(f'{name}:{seed}')
    data, values, extra_spec = e['draw'](rng)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(ENVS / e['header'], out / e['header'])
    target = dict(e['target'])
    if threshold is not None:
        target['threshold'] = threshold
    doc = {'name': name, 'header': e['header'], 'spec': e['spec'] | extra_spec | {'config_bytes': data.hex()},
           'metrics': e['metrics'], 'fps': e['fps'], 'target': target,
           'eval': {'n_agents': EVAL_AGENTS, 'n_steps': e['n_steps']}, 'time_limit_s': None}
    (out / 'env.json').write_text(json.dumps(doc, indent=2) + '\n')
    return values
