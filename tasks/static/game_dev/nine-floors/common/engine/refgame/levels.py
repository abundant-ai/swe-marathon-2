"""Level files: the public, complete description of a game position.

`load` turns a level (a JSON-compatible dict) into the engine state and rejects
malformed levels with ValueError. `dump` is its inverse and is used only by
authoring tools to export generated worlds and staged positions.
"""

from typing import Any

import jax.numpy as jnp
import numpy as np

from .constants import Achievement, BlockType, ItemType
from .state import EnvParams, EnvState, Inventory, Mobs, StaticEnvParams
from .util.game_logic_utils import calculate_light_level

PARAMS = EnvParams()
STATIC = StaticEnvParams()
SIZE = STATIC.map_size[0]
FLOORS = STATIC.num_levels

TILES = {
    ".": BlockType.GRASS,
    "~": BlockType.WATER,
    "#": BlockType.STONE,
    "T": BlockType.TREE,
    "w": BlockType.WOOD,
    "_": BlockType.PATH,
    "c": BlockType.COAL,
    "i": BlockType.IRON,
    "d": BlockType.DIAMOND,
    "t": BlockType.CRAFTING_TABLE,
    "f": BlockType.FURNACE,
    ":": BlockType.SAND,
    "!": BlockType.LAVA,
    "p": BlockType.PLANT,
    "P": BlockType.RIPE_PLANT,
    "W": BlockType.WALL,
    "X": BlockType.DARKNESS,
    "M": BlockType.WALL_MOSS,
    "^": BlockType.STALAGMITE,
    "s": BlockType.SAPPHIRE,
    "r": BlockType.RUBY,
    "C": BlockType.CHEST,
    "F": BlockType.FOUNTAIN,
    ",": BlockType.FIRE_GRASS,
    ";": BlockType.ICE_GRASS,
    "%": BlockType.GRAVEL,
    "Y": BlockType.FIRE_TREE,
    "y": BlockType.ICE_SHRUB,
    "E": BlockType.ENCHANTMENT_TABLE_FIRE,
    "e": BlockType.ENCHANTMENT_TABLE_ICE,
    "N": BlockType.NECROMANCER,
    "g": BlockType.GRAVE,
    "G": BlockType.GRAVE2,
    "h": BlockType.GRAVE3,
}
_SYMBOL = {block.value: symbol for symbol, block in TILES.items()}
ITEMS = {
    "torch": ItemType.TORCH,
    "ladder_down": ItemType.LADDER_DOWN,
    "ladder_up": ItemType.LADDER_UP,
}
_ITEM = {item.value: name for name, item in ITEMS.items()}
FACINGS = ("left", "right", "up", "down")
ELEMENTS = ("none", "fire", "ice")
SPELLS = ("fireball", "iceball")
POTIONS = ("red", "green", "blue", "pink", "cyan", "yellow")
ARMOUR = 4
SPECIES = {
    "passive": ("cow", "bat", "snail"),
    "melee": (
        "zombie",
        "gnome_warrior",
        "orc_soldier",
        "lizard",
        "knight",
        "troll",
        "pigman",
        "frost_troll",
    ),
    "ranged": (
        "skeleton",
        "gnome_archer",
        "orc_mage",
        "kobold",
        "knight_archer",
        "deep_thing",
        "fire_elemental",
        "ice_elemental",
    ),
}
SLOTS = {
    "passive": STATIC.max_passive_mobs,
    "melee": STATIC.max_melee_mobs,
    "ranged": STATIC.max_ranged_mobs,
}
PROJECTILES = (
    "arrow",
    "dagger",
    "fireball",
    "iceball",
    "arrow2",
    "slimeball",
    "fireball2",
    "iceball2",
)
PROJECTILE_SLOTS = {
    "player": STATIC.max_player_projectiles,
    "creature": STATIC.max_mob_projectiles,
}
PLANTS = STATIC.max_growing_plants
ACHIEVEMENTS = tuple(a.name.lower() for a in Achievement)
STOCK = (
    "wood",
    "stone",
    "coal",
    "iron",
    "diamond",
    "sapling",
    "pickaxe",
    "sword",
    "bow",
    "arrows",
    "torches",
    "ruby",
    "sapphire",
    "books",
)


def _number(value: Any) -> float:
    """Shortest decimal that reads back as the same 32-bit float."""
    return float(np.format_float_positional(np.float32(value), unique=True))


def _cell(value: Any) -> list[int]:
    """Validate a [row, column] pair on the board."""
    row, column = (int(v) for v in value)
    if not (0 <= row < SIZE and 0 <= column < SIZE):
        raise ValueError(f"position {[row, column]} is off the board")
    return [row, column]


def _pick(name: Any, options: tuple[str, ...], what: str) -> int:
    """Index of a named option."""
    if name not in options:
        raise ValueError(f"unknown {what}: {name!r}")
    return options.index(name)


def _mobs(count: int) -> dict[str, np.ndarray]:
    """Empty creature or projectile slots for every floor."""
    return {
        "position": np.zeros((FLOORS, count, 2), np.int32),
        "health": np.ones((FLOORS, count), np.float32),
        "mask": np.zeros((FLOORS, count), bool),
        "attack_cooldown": np.zeros((FLOORS, count), np.int32),
        "type_id": np.zeros((FLOORS, count), np.int32),
    }


def load(level: Any) -> EnvState:
    """Build the engine state for a level.

    Args:
        level: A level in the public format.

    Returns:
        The engine state at that position.

    Raises:
        ValueError: The level is malformed.
    """
    try:
        return _load(level)
    except ValueError:
        raise
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError):
        raise ValueError("malformed level") from None


def _load(level: dict) -> EnvState:
    floors = level["floors"]
    if not isinstance(floors, list) or len(floors) != FLOORS:
        raise ValueError(f"a level has exactly {FLOORS} floors")
    tiles = np.zeros((FLOORS, SIZE, SIZE), np.int32)
    items = np.zeros((FLOORS, SIZE, SIZE), np.int32)
    light = np.zeros((FLOORS, SIZE, SIZE), np.float32)
    occupied = np.zeros((FLOORS, SIZE, SIZE), bool)
    down = np.zeros((FLOORS, 2), np.int32)
    up = np.zeros((FLOORS, 2), np.int32)
    opened = np.zeros(FLOORS, bool)
    kills = np.zeros(FLOORS, np.int32)
    creatures = {kind: _mobs(count) for kind, count in SLOTS.items()}
    shots = {side: _mobs(count) for side, count in PROJECTILE_SLOTS.items()}
    aim = {
        side: np.ones((FLOORS, count, 2), np.int32)
        for side, count in PROJECTILE_SLOTS.items()
    }
    for f, floor in enumerate(floors):
        rows = floor["tiles"]
        if len(rows) != SIZE or any(
            not isinstance(r, str) or len(r) != SIZE for r in rows
        ):
            raise ValueError(f"floor {f}: tiles are {SIZE} rows of {SIZE} symbols")
        for r, row in enumerate(rows):
            for c, symbol in enumerate(row):
                if symbol not in TILES:
                    raise ValueError(f"floor {f}: unknown tile symbol {symbol!r}")
                tiles[f, r, c] = TILES[symbol].value
        for entry in floor["items"]:
            r, c = _cell(entry["position"])
            if entry["item"] not in ITEMS:
                raise ValueError(f"unknown item: {entry['item']!r}")
            items[f, r, c] = ITEMS[entry["item"]].value
        values = np.asarray(floor["light"], np.float32)
        if values.shape != (SIZE, SIZE):
            raise ValueError(f"floor {f}: light is {SIZE} rows of {SIZE} numbers")
        light[f] = values
        down[f] = _cell(floor["ladder_down"])
        up[f] = _cell(floor["ladder_up"])
        opened[f] = bool(floor["chest_opened"])
        kills[f] = int(floor["kills"])
        for kind, count in SLOTS.items():
            listed = floor["creatures"][kind]
            if len(listed) > count:
                raise ValueError(f"floor {f}: at most {count} {kind} creatures")
            for slot, creature in enumerate(listed):
                if creature is None:
                    continue
                r, c = _cell(creature["position"])
                group = creatures[kind]
                group["position"][f, slot] = (r, c)
                group["health"][f, slot] = float(creature["health"])
                group["attack_cooldown"][f, slot] = int(creature["cooldown"])
                group["type_id"][f, slot] = _pick(
                    creature["species"], SPECIES[kind], f"{kind} species"
                )
                group["mask"][f, slot] = True
                occupied[f, r, c] = True
        for side, count in PROJECTILE_SLOTS.items():
            listed = floor["projectiles"][side]
            if len(listed) > count:
                raise ValueError(f"floor {f}: at most {count} {side} projectiles")
            for slot, shot in enumerate(listed):
                if shot is None:
                    continue
                shots[side]["position"][f, slot] = _cell(shot["position"])
                shots[side]["type_id"][f, slot] = _pick(
                    shot["type"], PROJECTILES, "projectile type"
                )
                shots[side]["mask"][f, slot] = True
                dr, dc = (int(v) for v in shot["direction"])
                aim[side][f, slot] = (dr, dc)
    player = level["player"]
    floor_index = int(level["floor"])
    if not 0 <= floor_index < FLOORS:
        raise ValueError(f"floor {floor_index} does not exist")
    plants = level["plants"]
    if len(plants) > PLANTS:
        raise ValueError(f"at most {PLANTS} growing plants")
    plant_position = np.zeros((PLANTS, 2), np.int32)
    plant_age = np.zeros(PLANTS, np.int32)
    plant_mask = np.zeros(PLANTS, bool)
    for slot, plant in enumerate(plants):
        if plant is None:
            continue
        plant_position[slot] = _cell(plant["position"])
        plant_age[slot] = int(plant["age"])
        plant_mask[slot] = True
    stock = level["inventory"]
    armour = [int(v) for v in stock["armour"]]
    potions = [int(stock["potions"][colour]) for colour in POTIONS]
    effects = [int(v) for v in level["potion_effects"]]
    if len(armour) != ARMOUR or sorted(effects) != list(range(len(POTIONS))):
        raise ValueError(
            "armour has four pieces and potion_effects is a permutation of 0..5"
        )
    enchanted = [
        _pick(v, ELEMENTS, "enchantment") for v in player["armour_enchantments"]
    ]
    if len(enchanted) != ARMOUR:
        raise ValueError("armour_enchantments has four entries")
    spells = np.zeros(len(SPELLS), bool)
    for spell in player["spells"]:
        spells[_pick(spell, SPELLS, "spell")] = True
    unlocked = np.zeros(len(ACHIEVEMENTS), bool)
    for name in level["achievements"]:
        unlocked[_pick(name, ACHIEVEMENTS, "achievement")] = True
    clock = int(level["clock"])
    i32 = lambda v: jnp.asarray(int(v), jnp.int32)
    f32 = lambda v: jnp.asarray(float(v), jnp.float32)
    flag = lambda v: jnp.asarray(bool(v), bool)
    group = lambda g: Mobs(**{k: jnp.asarray(v) for k, v in g.items()})
    return EnvState(
        map=jnp.asarray(tiles),
        item_map=jnp.asarray(items),
        mob_map=jnp.asarray(occupied),
        light_map=jnp.asarray(light),
        down_ladders=jnp.asarray(down),
        up_ladders=jnp.asarray(up),
        chests_opened=jnp.asarray(opened),
        monsters_killed=jnp.asarray(kills),
        player_position=jnp.asarray(_cell(player["position"]), jnp.int32),
        player_level=i32(floor_index),
        player_direction=i32(_pick(player["facing"], FACINGS, "facing") + 1),
        player_health=f32(player["health"]),
        player_food=i32(player["food"]),
        player_drink=i32(player["drink"]),
        player_energy=i32(player["energy"]),
        player_mana=i32(player["mana"]),
        is_sleeping=flag(player["sleeping"]),
        is_resting=flag(player["resting"]),
        player_recover=f32(player["recover"]),
        player_hunger=f32(player["hunger"]),
        player_thirst=f32(player["thirst"]),
        player_fatigue=f32(player["fatigue"]),
        player_recover_mana=f32(player["mana_recover"]),
        player_xp=i32(player["xp"]),
        player_dexterity=i32(player["dexterity"]),
        player_strength=i32(player["strength"]),
        player_intelligence=i32(player["intelligence"]),
        inventory=Inventory(
            armour=jnp.asarray(armour, jnp.int32),
            potions=jnp.asarray(potions, jnp.int32),
            **{name: i32(stock[name]) for name in STOCK},
        ),
        melee_mobs=group(creatures["melee"]),
        passive_mobs=group(creatures["passive"]),
        ranged_mobs=group(creatures["ranged"]),
        mob_projectiles=group(shots["creature"]),
        mob_projectile_directions=jnp.asarray(aim["creature"]),
        player_projectiles=group(shots["player"]),
        player_projectile_directions=jnp.asarray(aim["player"]),
        growing_plants_positions=jnp.asarray(plant_position),
        growing_plants_age=jnp.asarray(plant_age),
        growing_plants_mask=jnp.asarray(plant_mask),
        potion_mapping=jnp.asarray(effects, jnp.int32),
        learned_spells=jnp.asarray(spells),
        sword_enchantment=i32(
            _pick(player["sword_enchantment"], ELEMENTS, "enchantment")
        ),
        bow_enchantment=i32(_pick(player["bow_enchantment"], ELEMENTS, "enchantment")),
        armour_enchantments=jnp.asarray(enchanted, jnp.int32),
        boss_progress=i32(level["boss"]["hits"]),
        boss_timesteps_to_spawn_this_round=i32(level["boss"]["wave_timer"]),
        light_level=jnp.asarray(calculate_light_level(clock, PARAMS), jnp.float32),
        achievements=jnp.asarray(unlocked),
        state_rng=jnp.zeros(2, jnp.uint32),
        timestep=i32(clock),
    )


def dump(state: EnvState) -> dict:
    """Describe an engine state as a level.

    Args:
        state: Any reachable engine state.

    Returns:
        The level that `load` turns back into the same position.
    """
    s = {
        k: np.asarray(v)
        for k, v in state.__dict__.items()
        if not isinstance(v, (Inventory, Mobs)) and k != "fractal_noise_angles"
    }
    inventory = {k: np.asarray(v) for k, v in state.inventory.__dict__.items()}
    groups = {
        "melee": state.melee_mobs,
        "passive": state.passive_mobs,
        "ranged": state.ranged_mobs,
    }
    sides = {
        "player": (
            state.player_projectiles,
            np.asarray(state.player_projectile_directions),
        ),
        "creature": (
            state.mob_projectiles,
            np.asarray(state.mob_projectile_directions),
        ),
    }

    def slots(mobs: Mobs, f: int, describe) -> list:
        mask = np.asarray(mobs.mask)[f]
        out = [describe(i) if mask[i] else None for i in range(len(mask))]
        while out and out[-1] is None:
            out.pop()
        return out

    floors = []
    for f in range(FLOORS):
        creatures = {}
        for kind, mobs in groups.items():
            position, health = np.asarray(mobs.position)[f], np.asarray(mobs.health)[f]
            cooldown, kind_id = (
                np.asarray(mobs.attack_cooldown)[f],
                np.asarray(mobs.type_id)[f],
            )
            creatures[kind] = slots(
                mobs,
                f,
                lambda i, position=position, health=health, cooldown=cooldown, kind_id=kind_id, kind=kind: {
                    "species": SPECIES[kind][int(kind_id[i])],
                    "position": position[i].tolist(),
                    "health": _number(health[i]),
                    "cooldown": int(cooldown[i]),
                },
            )
        projectiles = {}
        for side, (mobs, directions) in sides.items():
            position, kind_id = (
                np.asarray(mobs.position)[f],
                np.asarray(mobs.type_id)[f],
            )
            projectiles[side] = slots(
                mobs,
                f,
                lambda i, position=position, kind_id=kind_id, directions=directions, f=f: {
                    "type": PROJECTILES[int(kind_id[i])],
                    "position": position[i].tolist(),
                    "direction": directions[f, i].tolist(),
                },
            )
        placed = np.argwhere(s["item_map"][f] != ItemType.NONE.value)
        floors.append(
            {
                "tiles": ["".join(_SYMBOL[int(v)] for v in row) for row in s["map"][f]],
                "items": [
                    {
                        "position": [int(r), int(c)],
                        "item": _ITEM[int(s["item_map"][f, r, c])],
                    }
                    for r, c in placed
                ],
                "light": [[_number(v) for v in row] for row in s["light_map"][f]],
                "ladder_down": s["down_ladders"][f].tolist(),
                "ladder_up": s["up_ladders"][f].tolist(),
                "chest_opened": bool(s["chests_opened"][f]),
                "kills": int(s["monsters_killed"][f]),
                "creatures": creatures,
                "projectiles": projectiles,
            }
        )
    plant_mask = s["growing_plants_mask"]
    plants = [
        {
            "position": s["growing_plants_positions"][i].tolist(),
            "age": int(s["growing_plants_age"][i]),
        }
        if plant_mask[i]
        else None
        for i in range(PLANTS)
    ]
    while plants and plants[-1] is None:
        plants.pop()
    return {
        "floor": int(s["player_level"]),
        "clock": int(s["timestep"]),
        "player": {
            "position": s["player_position"].tolist(),
            "facing": FACINGS[int(s["player_direction"]) - 1],
            "health": _number(s["player_health"]),
            "food": int(s["player_food"]),
            "drink": int(s["player_drink"]),
            "energy": int(s["player_energy"]),
            "mana": int(s["player_mana"]),
            "sleeping": bool(s["is_sleeping"]),
            "resting": bool(s["is_resting"]),
            "hunger": _number(s["player_hunger"]),
            "thirst": _number(s["player_thirst"]),
            "fatigue": _number(s["player_fatigue"]),
            "recover": _number(s["player_recover"]),
            "mana_recover": _number(s["player_recover_mana"]),
            "xp": int(s["player_xp"]),
            "dexterity": int(s["player_dexterity"]),
            "strength": int(s["player_strength"]),
            "intelligence": int(s["player_intelligence"]),
            "spells": [
                name for name, known in zip(SPELLS, s["learned_spells"]) if known
            ],
            "sword_enchantment": ELEMENTS[int(s["sword_enchantment"])],
            "bow_enchantment": ELEMENTS[int(s["bow_enchantment"])],
            "armour_enchantments": [ELEMENTS[int(v)] for v in s["armour_enchantments"]],
        },
        "inventory": {
            **{name: int(inventory[name]) for name in STOCK},
            "armour": inventory["armour"].tolist(),
            "potions": {
                colour: int(v) for colour, v in zip(POTIONS, inventory["potions"])
            },
        },
        "potion_effects": s["potion_mapping"].tolist(),
        "boss": {
            "hits": int(s["boss_progress"]),
            "wave_timer": int(s["boss_timesteps_to_spawn_this_round"]),
        },
        "achievements": [
            name for name, done in zip(ACHIEVEMENTS, s["achievements"]) if done
        ],
        "plants": plants,
        "floors": floors,
    }
