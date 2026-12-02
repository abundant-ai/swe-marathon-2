"""Private sessions: staged positions, generated worlds and interface probes.

Every session is a list of levels and a list of runner operations. The recorder plays
each one on the reference game to obtain the expected frames, rewards and endings.
"""

from dataclasses import dataclass, field

import jax.numpy as jnp
import numpy as np
from refgame import authoring, levels
from refgame.constants import (
    BOSS_HITS_TO_WIN,
    LEVEL_ACHIEVEMENT_MAP,
    MONSTERS_KILLED_TO_CLEAR_LEVEL,
    Achievement,
)
from refgame.constants import Action as A
from refgame.constants import BlockType as B
from refgame.constants import ItemType as I
from refgame.constants import ProjectileType as P
from refgame.game import ACTIONS, ROLLS
from refgame.state import EnvState

CENTER = (24, 24)
SEED = 613_000
CLEAR = MONSTERS_KILLED_TO_CLEAR_LEVEL


@dataclass(frozen=True)
class Session:
    """One private case: what to load and which calls to make."""

    family: str
    name: str
    levels: list[dict]
    ops: list[list]


@dataclass
class Suite:
    """Sessions collected under unique names, with a rolling seed for their rolls."""

    sessions: list[Session] = field(default_factory=list)
    count: int = 0

    def rolls(self, turns: int, pattern: str = "random") -> list[list[float]]:
        """Produce the random numbers for a run of turns.

        Args:
            turns: Number of turns.
            pattern: random, low, high or checker.

        Returns:
            One list of ROLLS numbers per turn.
        """
        self.count += 1
        if pattern == "low":
            return [[0.0] * ROLLS for _ in range(turns)]
        if pattern == "high":
            return [[0.999] * ROLLS for _ in range(turns)]
        if pattern == "checker":
            return [
                [0.999 if (i + t) % 2 else 0.0 for i in range(ROLLS)]
                for t in range(turns)
            ]
        rng = np.random.default_rng(SEED + self.count)
        return rng.random((turns, ROLLS), dtype=np.float32).astype(float).tolist()

    def play(
        self,
        family: str,
        name: str,
        state: EnvState,
        actions: list[A | int],
        wait: int = 1,
        pattern: str = "random",
    ) -> None:
        """Add a session that loads a position, plays actions and reads every frame.

        Args:
            family: Reporting group.
            name: Unique name within the suite.
            state: Starting position.
            actions: Inputs in order.
            wait: Extra waiting turns appended after the inputs.
            pattern: Roll pattern for every turn.
        """
        inputs = [a.value if isinstance(a, A) else int(a) for a in actions] + [
            A.NOOP.value
        ] * wait
        ops: list[list] = [["new", 0, 0], ["frame", 0]]
        for action, rolls in zip(inputs, self.rolls(len(inputs), pattern), strict=True):
            ops += [["step", 0, action, rolls], ["frame", 0]]
        self.add(family, name, [levels.dump(state)], ops)

    def add(
        self, family: str, name: str, level_list: list[dict], ops: list[list]
    ) -> None:
        """Register a session.

        Args:
            family: Reporting group.
            name: Unique name within the suite.
            level_list: Levels the operations refer to.
            ops: Runner operations.

        Raises:
            ValueError: The name is already taken.
        """
        if any(s.name == name for s in self.sessions):
            raise ValueError(f"duplicate session {name}")
        self.sessions.append(Session(family, name, level_list, ops))


def entered(state: EnvState, level: int) -> EnvState:
    """Mark every floor down to `level` as reached and cleared, with its XP unspent."""
    flags = state.achievements.at[LEVEL_ACHIEVEMENT_MAP[1 : level + 1]].set(True)
    kills = state.monsters_killed.at[1:level].set(CLEAR)
    return state.replace(
        player_level=jnp.int32(level),
        player_xp=jnp.int32(level),
        achievements=flags,
        monsters_killed=kills,
    )


def arena(seed: int, level: int = 0, lit: bool = True) -> EnvState:
    """A walled five-by-five clearing on a generated floor, player in the middle facing right."""
    state = entered(authoring.world(seed), level)
    ground = B.GRASS.value if level == 0 else B.PATH.value
    terrain = state.map.at[level].set(B.WALL.value).at[level, 22:27, 22:27].set(ground)
    light = state.light_map.at[level].set(1.0 if lit else 0.0)
    return state.replace(
        map=terrain,
        light_map=light,
        item_map=state.item_map.at[level].set(0),
        player_position=jnp.array(CENTER),
        player_direction=jnp.int32(A.RIGHT.value),
    )


def edit(state: EnvState, **values: object) -> EnvState:
    """Replace state fields, or inventory fields prefixed with inv_, keeping their dtypes."""
    attrs, stock = {}, {}
    for name, value in values.items():
        if name.startswith("inv_"):
            key = name[4:]
            stock[key] = jnp.asarray(
                value, dtype=jnp.asarray(getattr(state.inventory, key)).dtype
            )
        else:
            attrs[name] = jnp.asarray(
                value, dtype=jnp.asarray(getattr(state, name)).dtype
            )
    return state.replace(inventory=state.inventory.replace(**stock), **attrs)


def tile(state: EnvState, block: B, offset: tuple[int, int] = (0, 1)) -> EnvState:
    """Put a terrain tile at an offset from the player on the active floor."""
    r, c = (int(v) for v in state.player_position)
    level = int(state.player_level)
    return state.replace(
        map=state.map.at[level, r + offset[0], c + offset[1]].set(block.value)
    )


def creature(
    state: EnvState,
    group: str,
    kind: int,
    offset: tuple[int, int],
    health: float = 4.0,
    cooldown: int = 0,
    slot: int = 0,
) -> EnvState:
    """Add a live creature in a slot of the active floor, keeping occupancy in step."""
    level = int(state.player_level)
    pos = state.player_position + jnp.array(offset)
    mobs = getattr(state, group)
    mobs = mobs.replace(
        position=mobs.position.at[level, slot].set(pos),
        mask=mobs.mask.at[level, slot].set(True),
        type_id=mobs.type_id.at[level, slot].set(kind),
        health=mobs.health.at[level, slot].set(health),
        attack_cooldown=mobs.attack_cooldown.at[level, slot].set(cooldown),
    )
    return state.replace(
        **{group: mobs}, mob_map=state.mob_map.at[level, pos[0], pos[1]].set(True)
    )


def field_of(seed: int, level: int) -> EnvState:
    """An open, lit 15 by 15 room for creatures to move in, player in the middle."""
    state = entered(authoring.world(seed), level)
    ground = B.GRASS.value if level == 0 else B.PATH.value
    terrain = state.map.at[level].set(B.WALL.value).at[level, 17:32, 17:32].set(ground)
    return state.replace(
        map=terrain,
        light_map=state.light_map.at[level].set(1.0),
        item_map=state.item_map.at[level].set(0),
        player_position=jnp.array(CENTER),
        player_direction=jnp.int32(A.RIGHT.value),
    )


def staged(suite: Suite, seed: int) -> None:
    """Add the staged positions: one rule or boundary at a time."""
    plain = arena(seed)
    rich = edit(
        plain,
        inv_wood=20,
        inv_stone=20,
        inv_coal=20,
        inv_iron=20,
        inv_diamond=20,
        inv_sapling=3,
        inv_torches=8,
        inv_arrows=12,
        inv_bow=1,
    )
    station = tile(tile(rich, B.CRAFTING_TABLE, (-1, -1)), B.FURNACE, (1, -1))
    offsets = {A.LEFT: (0, -1), A.RIGHT: (0, 1), A.UP: (-1, 0), A.DOWN: (1, 0)}
    for a, d in offsets.items():
        for b in (B.GRASS, B.WATER, B.LAVA, B.TREE, B.ICE_SHRUB, B.SAND, B.STONE):
            suite.play("world", f"walk-{a.name}-{b.name}", tile(plain, b, d), [a, a])
    suite.play(
        "world",
        "walk-corner",
        edit(
            plain.replace(map=plain.map.at[0].set(B.GRASS.value)),
            player_position=[0, 0],
        ),
        [A.UP, A.DO, A.LEFT, A.PLACE_STONE, A.DOWN, A.RIGHT],
    )
    for group, kind in (("melee_mobs", 0), ("passive_mobs", 0), ("ranged_mobs", 0)):
        suite.play(
            "world",
            f"walk-into-{group}",
            creature(plain, group, kind, (0, 1), 9),
            [A.RIGHT, A.RIGHT],
        )
    for b, tier in (
        (B.TREE, 0),
        (B.FIRE_TREE, 0),
        (B.ICE_SHRUB, 0),
        (B.STONE, 1),
        (B.STALAGMITE, 1),
        (B.COAL, 1),
        (B.IRON, 2),
        (B.DIAMOND, 3),
        (B.SAPPHIRE, 4),
        (B.RUBY, 4),
        (B.CRAFTING_TABLE, 0),
        (B.FURNACE, 0),
        (B.GRASS, 0),
        (B.WATER, 0),
        (B.FOUNTAIN, 0),
    ):
        for tool in sorted({tier, max(0, tier - 1)}):
            s = tile(edit(plain, inv_pickaxe=tool, player_drink=5, player_thirst=17), b)
            suite.play("economy", f"harvest-{b.name}-tier{tool}", s, [A.DO, A.DO])
    for pattern in ("low", "high"):
        suite.play(
            "economy",
            f"harvest-grass-{pattern}",
            tile(plain, B.GRASS),
            [A.DO, A.DO],
            pattern=pattern,
        )
    for a in (
        A.MAKE_WOOD_PICKAXE,
        A.MAKE_STONE_PICKAXE,
        A.MAKE_IRON_PICKAXE,
        A.MAKE_DIAMOND_PICKAXE,
        A.MAKE_WOOD_SWORD,
        A.MAKE_STONE_SWORD,
        A.MAKE_IRON_SWORD,
        A.MAKE_DIAMOND_SWORD,
        A.MAKE_IRON_ARMOUR,
        A.MAKE_DIAMOND_ARMOUR,
        A.MAKE_ARROW,
        A.MAKE_TORCH,
    ):
        for mode, s in (
            ("supplied", station),
            ("no-station", rich),
            ("missing-wood", edit(station, inv_wood=0)),
            ("no-furnace", tile(station, B.GRASS, (1, -1))),
        ):
            suite.play("economy", f"recipe-{a.name}-{mode}", s, [a, a])
    for stock in (1, 2, 3):
        scarce = edit(
            station,
            inv_wood=stock,
            inv_stone=stock,
            inv_diamond=stock,
            inv_iron=stock,
            inv_coal=stock,
        )
        suite.play(
            "economy",
            f"recipe-scarce-{stock}",
            scarce,
            [
                A.MAKE_WOOD_PICKAXE,
                A.MAKE_STONE_PICKAXE,
                A.MAKE_DIAMOND_PICKAXE,
                A.MAKE_DIAMOND_SWORD,
            ],
        )
    suite.play(
        "economy",
        "recipe-ladder",
        station,
        [
            A.MAKE_WOOD_PICKAXE,
            A.MAKE_STONE_PICKAXE,
            A.MAKE_IRON_PICKAXE,
            A.MAKE_DIAMOND_PICKAXE,
            A.MAKE_WOOD_SWORD,
            A.MAKE_STONE_SWORD,
            A.MAKE_IRON_SWORD,
            A.MAKE_DIAMOND_SWORD,
            A.MAKE_IRON_ARMOUR,
            A.MAKE_IRON_ARMOUR,
            A.MAKE_DIAMOND_ARMOUR,
            A.MAKE_DIAMOND_ARMOUR,
        ],
    )
    suite.play(
        "economy",
        "recipe-stack-ceilings",
        edit(station, inv_arrows=97, inv_torches=97),
        [A.MAKE_ARROW, A.MAKE_TORCH, A.MAKE_ARROW, A.MAKE_TORCH],
    )
    for a in (
        A.PLACE_STONE,
        A.PLACE_TABLE,
        A.PLACE_FURNACE,
        A.PLACE_PLANT,
        A.PLACE_TORCH,
    ):
        for block in (B.GRASS, B.WATER, B.STONE, B.LAVA):
            suite.play(
                "world", f"place-{a.name}-{block.name}", tile(rich, block), [a, a]
            )
        taken = rich.replace(item_map=rich.item_map.at[0, 24, 25].set(I.TORCH.value))
        suite.play("world", f"place-{a.name}-taken", taken, [a])
        suite.play(
            "world",
            f"place-{a.name}-short",
            edit(rich, inv_wood=2, inv_stone=0, inv_sapling=0, inv_torches=0),
            [a],
        )
    for level in (1, 3, 6):
        dark = edit(arena(seed, level, lit=False), inv_torches=3)
        suite.play(
            "world",
            f"torch-dark-{level}",
            dark,
            [A.PLACE_TORCH, A.LEFT, A.LEFT, A.PLACE_TORCH, A.DO],
        )
    planted = tile(plain, B.PLANT).replace(
        growing_plants_positions=plain.growing_plants_positions.at[0].set(
            jnp.array([24, 25])
        ),
        growing_plants_mask=plain.growing_plants_mask.at[0].set(True),
        growing_plants_age=plain.growing_plants_age.at[0].set(397),
    )
    suite.play(
        "world",
        "farm-ripen-eat",
        edit(planted, player_food=3),
        [A.NOOP, A.DO, A.NOOP, A.NOOP, A.DO, A.DO],
    )
    suite.play("world", "farm-below-ground", edit(planted, player_food=3), [A.NOOP] * 4)
    suite.play(
        "world",
        "farm-from-sapling",
        edit(plain, inv_sapling=2),
        [A.PLACE_PLANT],
        wait=404,
    )
    for level in (0, 1, 3, 4, 6):
        s = tile(arena(seed, level), B.CHEST)
        for opened in (False, True):
            start = s.replace(chests_opened=s.chests_opened.at[level].set(opened))
            for pattern in ("random", "random", "low", "high"):
                index = sum(
                    1
                    for x in suite.sessions
                    if x.name.startswith(f"chest-{level}-{opened}")
                )
                suite.play(
                    "economy",
                    f"chest-{level}-{opened}-{index}",
                    start,
                    [A.DO, A.DO],
                    pattern=pattern,
                )
    orders = ([0, 1, 2, 3, 4, 5], [3, 5, 0, 2, 1, 4])
    drinks = (
        A.DRINK_POTION_RED,
        A.DRINK_POTION_GREEN,
        A.DRINK_POTION_BLUE,
        A.DRINK_POTION_PINK,
        A.DRINK_POTION_CYAN,
        A.DRINK_POTION_YELLOW,
    )
    for which, order in enumerate(orders):
        for a in drinks:
            s = edit(
                plain,
                inv_potions=[2] * 6,
                player_health=6,
                player_mana=4,
                player_energy=4,
                potion_mapping=order,
            )
            suite.play("magic", f"potion-{a.name}-{which}", s, [a, a, a])
    for a in (A.ENCHANT_BOW, A.ENCHANT_SWORD, A.ENCHANT_ARMOUR):
        for b in (B.ENCHANTMENT_TABLE_FIRE, B.ENCHANTMENT_TABLE_ICE):
            for pattern in ("low", "high"):
                s = tile(
                    edit(
                        rich,
                        inv_sword=2,
                        inv_armour=[1, 1, 0, 1],
                        inv_ruby=2,
                        inv_sapphire=2,
                    ),
                    b,
                )
                suite.play(
                    "magic",
                    f"enchant-{a.name}-{b.name}-{pattern}",
                    s,
                    [a, a],
                    pattern=pattern,
                )
    for pattern in ("low", "high", "random"):
        suite.play(
            "magic",
            f"books-{pattern}",
            edit(plain, inv_books=2),
            [
                A.READ_BOOK,
                A.CAST_FIREBALL,
                A.CAST_ICEBALL,
                A.READ_BOOK,
                A.CAST_FIREBALL,
                A.CAST_ICEBALL,
                A.READ_BOOK,
            ],
            pattern=pattern,
        )
    for a in (A.SHOOT_ARROW, A.CAST_FIREBALL, A.CAST_ICEBALL):
        for good in (False, True):
            s = edit(
                rich,
                learned_spells=[good, good],
                inv_bow=int(good),
                player_mana=7,
                inv_arrows=2,
            )
            suite.play("magic", f"missile-{a.name}-{good}", s, [a, a, a, a], wait=3)
    for att in (A.LEVEL_UP_DEXTERITY, A.LEVEL_UP_STRENGTH, A.LEVEL_UP_INTELLIGENCE):
        for start in (1, 4):
            s = edit(
                plain,
                player_xp=3,
                player_strength=start,
                player_dexterity=start,
                player_intelligence=start,
                player_health=3,
                player_mana=2,
            )
            suite.play("campaign", f"attribute-{att.name}-{start}", s, [att, att])
    vitals = {
        "hunger": {"player_hunger": 29, "player_thirst": 23, "player_fatigue": 35},
        "regen": {
            "player_recover": 19,
            "player_health": 4,
            "player_recover_mana": 23,
            "player_mana": 5,
        },
        "starve": {"player_food": 0, "player_recover": -11, "player_health": 1},
        "parched": {"player_drink": 0, "player_recover": -9, "player_health": 2},
        "dex": {
            "player_dexterity": 5,
            "player_intelligence": 4,
            "player_hunger": 29,
            "player_mana": 1,
        },
        "clock": {"timestep": levels.PARAMS.max_timesteps - 2},
        "grave": {"player_level": 8, "player_food": 0, "player_recover": -11},
    }
    for name, changes in vitals.items():
        suite.play("survival", f"vitals-{name}", edit(plain, **changes), [A.NOOP] * 5)
    suite.play(
        "survival",
        "vitals-sleep",
        edit(plain, player_energy=7, player_fatigue=-7),
        [A.SLEEP, A.RIGHT],
        wait=20,
    )
    suite.play(
        "survival",
        "vitals-rest",
        edit(plain, player_health=7, player_recover=18),
        [A.REST, A.RIGHT],
        wait=6,
    )
    suite.play("survival", "vitals-long-day", plain, [A.NOOP], wait=130)
    suite.play(
        "survival",
        "vitals-long-sleep",
        edit(plain, player_energy=2),
        [A.SLEEP],
        wait=90,
    )
    suite.play("survival", "vitals-night", edit(plain, timestep=60), [A.NOOP], wait=70)
    for group in ("melee_mobs", "passive_mobs", "ranged_mobs"):
        for kind in range(3 if group == "passive_mobs" else 8):
            s = edit(
                plain,
                inv_sword=3,
                player_food=2,
                player_strength=3,
                sword_enchantment=1,
            )
            suite.play(
                "combat",
                f"strike-{group}-{kind}",
                creature(s, group, kind, (0, 1), 9),
                [A.DO] * 4,
            )
    for sword in range(5):
        s = creature(
            edit(plain, inv_sword=sword), "melee_mobs", 0, (0, 1), 9, cooldown=9
        )
        suite.play("combat", f"strike-sword-{sword}", s, [A.DO] * 6)
    for kind in range(8):
        floor = [0, 2, 1, 3, 4, 5, 6, 7][kind]
        room = field_of(seed, floor)
        suite.play(
            "combat",
            f"melee-turns-{kind}",
            creature(room, "melee_mobs", kind, (0, 2), 30),
            [A.NOOP] * 14,
        )
        suite.play(
            "combat",
            f"ranged-turns-{kind}",
            creature(room, "ranged_mobs", kind, (0, 4), 30),
            [A.NOOP] * 18,
        )
    for kind in range(3):
        suite.play(
            "combat",
            f"passive-turns-{kind}",
            creature(field_of(seed, 0), "passive_mobs", kind, (2, 1), 9),
            [A.NOOP] * 12,
        )
    asleep = edit(
        field_of(seed, 0), is_sleeping=True, player_energy=3, inv_armour=[1, 2, 0, 1]
    )
    suite.play(
        "combat",
        "ambush-asleep",
        creature(asleep, "melee_mobs", 0, (0, 2), 9),
        [A.NOOP] * 10,
    )
    for projectile in (P.ARROW2, P.FIREBALL, P.ICEBALL):
        act = {
            P.ARROW2: A.SHOOT_ARROW,
            P.FIREBALL: A.CAST_FIREBALL,
            P.ICEBALL: A.CAST_ICEBALL,
        }[projectile]
        s = edit(
            rich,
            learned_spells=[True, True],
            bow_enchantment=2,
            player_dexterity=3,
            player_intelligence=3,
        )
        suite.play(
            "combat",
            f"shot-{projectile.name}",
            creature(s, "melee_mobs", 2, (0, 2), 9, cooldown=9),
            [act, A.NOOP, act, A.NOOP],
        )
    for level in range(9):
        world = authoring.world(seed + 1)
        s = entered(world, level).replace(
            player_position=jnp.array(CENTER)
            if level == 0
            else world.up_ladders[level],
            light_map=world.light_map.at[level].set(1.0),
        )
        suite.play("combat", f"arrivals-floor-{level}", s, [A.NOOP] * 40)
    for level in range(8):
        s = arena(seed, level)
        s = s.replace(
            item_map=s.item_map.at[level, 24, 24].set(I.LADDER_DOWN.value),
            down_ladders=s.down_ladders.at[level].set(jnp.array(CENTER)),
        )
        for kills in (CLEAR - 1, CLEAR):
            start = s.replace(monsters_killed=s.monsters_killed.at[level].set(kills))
            suite.play(
                "campaign",
                f"ladder-{level}-{kills}",
                start,
                [A.DESCEND, A.ASCEND, A.DESCEND],
            )
    boss = tile(arena(seed, 8), B.NECROMANCER)
    last = BOSS_HITS_TO_WIN - 1
    for progress, waves, guard in (
        (0, 0, False),
        (0, 2, False),
        (last, 0, False),
        (last, 0, True),
        (0, 1, False),
        (2, 0, False),
    ):
        s = edit(boss, boss_progress=progress, boss_timesteps_to_spawn_this_round=waves)
        if guard:
            s = creature(s, "ranged_mobs", 4, (1, 1))
        suite.play(
            "campaign",
            f"boss-{progress}-{waves}-{guard}",
            s,
            [A.DO, A.DO, A.NOOP, A.DO],
        )


def journeys(suite: Suite, seed: int) -> None:
    """Add connected sequences and play on whole generated worlds."""
    plain = arena(seed)
    forest = tile(tile(tile(plain, B.TREE), B.TREE, (-1, 0)), B.TREE, (0, -1))
    forest = tile(tile(forest, B.TREE, (1, 0)), B.TREE, (1, 1))
    suite.play(
        "journeys",
        "trees-to-tools",
        forest,
        [
            A.DO,
            A.UP,
            A.DO,
            A.LEFT,
            A.DO,
            A.DOWN,
            A.DO,
            A.DOWN,
            A.RIGHT,
            A.DO,
            A.PLACE_TABLE,
            A.MAKE_WOOD_PICKAXE,
            A.MAKE_WOOD_SWORD,
        ],
    )
    s = arena(seed, 1)
    s = s.replace(
        monsters_killed=s.monsters_killed.at[1].set(CLEAR - 1),
        down_ladders=s.down_ladders.at[1].set(jnp.array(CENTER)),
        item_map=s.item_map.at[1, 24, 24].set(I.LADDER_DOWN.value),
    )
    suite.play(
        "journeys",
        "last-kill-descend-return",
        creature(s, "melee_mobs", 1, (0, 1), 0.5),
        [A.DO, A.DESCEND, A.LEVEL_UP_STRENGTH, A.ASCEND, A.DESCEND],
    )
    s = edit(tile(arena(seed, 3), B.CHEST), player_mana=9)
    suite.play(
        "journeys",
        "chest-book-cast",
        s,
        [A.DO, A.READ_BOOK, A.CAST_FIREBALL, A.CAST_ICEBALL],
        wait=3,
    )
    boss = tile(arena(seed, 8), B.NECROMANCER)
    suite.play(
        "journeys",
        "final-hit",
        edit(
            boss,
            boss_progress=BOSS_HITS_TO_WIN - 1,
            boss_timesteps_to_spawn_this_round=1,
        ),
        [A.DO, A.DO, A.DO, A.NOOP],
    )
    s = tile(tile(arena(seed, 8), B.NECROMANCER), B.GRAVE, (-1, 0))
    s = edit(
        s,
        boss_progress=BOSS_HITS_TO_WIN - 1,
        boss_timesteps_to_spawn_this_round=2,
        inv_sword=4,
        sword_enchantment=1,
        player_strength=5,
        player_intelligence=5,
        player_health=13,
        inv_armour=[2, 2, 2, 2],
        armour_enchantments=[2, 2, 2, 2],
    )
    unlocked = [
        Achievement.MAKE_WOOD_SWORD.value,
        Achievement.MAKE_STONE_SWORD.value,
        Achievement.MAKE_IRON_SWORD.value,
        Achievement.MAKE_DIAMOND_SWORD.value,
        Achievement.DAMAGE_NECROMANCER.value,
    ]
    s = s.replace(achievements=s.achievements.at[jnp.asarray(unlocked)].set(True))
    fight = [
        A.DO,
        A.UP,
        A.DO,
        A.DO,
        A.UP,
        A.LEFT,
        A.DOWN,
        A.LEFT,
        A.DO,
        A.LEFT,
        A.DO,
        A.UP,
        A.RIGHT,
        A.DO,
        A.DO,
        A.DO,
    ]
    suite.play("journeys", "summon-defend-strike", s, fight)
    for index in range(6):
        actions = (
            np.random.default_rng(SEED + 50 + index).integers(0, ACTIONS, 80).tolist()
        )
        suite.play(
            "journeys",
            f"free-play-{index}",
            authoring.world(seed + 10 + index),
            actions,
            wait=0,
        )
    moves = [A.LEFT.value, A.RIGHT.value, A.UP.value, A.DOWN.value]
    for level in range(9):
        for run in range(2):
            rng = np.random.default_rng(SEED + 100 + level * 10 + run)
            world = authoring.world(seed + 20 + run)
            s = entered(world, level).replace(
                player_position=jnp.array(CENTER)
                if level == 0
                else world.up_ladders[level],
            )
            s = edit(
                s,
                inv_sword=2,
                inv_pickaxe=2,
                inv_torches=6,
                inv_bow=1,
                inv_arrows=12,
                inv_wood=6,
                inv_stone=6,
                inv_sapling=1,
            )
            actions = [
                int(rng.choice(moves))
                if (u := rng.random()) < 0.55
                else A.DO.value
                if u < 0.8
                else int(rng.integers(0, ACTIONS))
                for _ in range(100)
            ]
            suite.play("journeys", f"expedition-{level}-{run}", s, actions, wait=0)


def chance(suite: Suite, seed: int) -> None:
    """Add positions where chance decides the outcome, under fixed roll patterns."""
    room = field_of(seed, 0)
    crowd = creature(
        creature(
            creature(room, "melee_mobs", 0, (0, 3), 30),
            "melee_mobs",
            0,
            (3, 0),
            30,
            slot=1,
        ),
        "melee_mobs",
        0,
        (-3, -2),
        30,
        slot=2,
    )
    herd = creature(
        creature(
            creature(room, "passive_mobs", 0, (0, 3), 9),
            "passive_mobs",
            0,
            (3, 0),
            9,
            slot=1,
        ),
        "passive_mobs",
        0,
        (-3, -2),
        9,
        slot=2,
    )
    archers = creature(
        creature(room, "ranged_mobs", 0, (0, 5), 30),
        "ranged_mobs",
        0,
        (-5, 1),
        30,
        slot=1,
    )
    gap = creature(room, "melee_mobs", 0, (4, 4), 30, slot=2)
    world = authoring.world(seed + 2)
    night = edit(world, timestep=110)
    setups = {
        "crowd": crowd,
        "herd": herd,
        "archers": archers,
        "third-slot": gap,
        "surface-night": night,
    }
    for name, state in setups.items():
        for pattern in ("low", "high", "checker"):
            suite.play(
                "chance",
                f"{name}-{pattern}",
                state,
                [A.NOOP] * 12,
                wait=0,
                pattern=pattern,
            )


def interface(suite: Suite, seed: int) -> None:
    """Add sessions that exercise the calling contract around ordinary play."""
    plain = arena(seed)
    rich = edit(plain, inv_wood=9, inv_stone=9, inv_sapling=2, inv_torches=3)
    base = levels.dump(tile(rich, B.TREE))
    other = levels.dump(creature(field_of(seed, 0), "passive_mobs", 0, (0, 2), 9))
    acts = [
        A.DO.value,
        A.LEFT.value,
        A.PLACE_STONE.value,
        A.UP.value,
        A.PLACE_TABLE.value,
        A.NOOP.value,
    ]
    rolls = suite.rolls(40)

    def turn(slot: int, i: int, form: str = "list") -> list[list]:
        return [["step", slot, acts[i % len(acts)], rolls[i], form], ["frame", slot]]

    opening = [["new", 0, 0], ["frame", 0]]
    for form in ("tuple", "array", "array32"):
        ops = list(opening)
        for i in range(6):
            ops += turn(0, i, form)
        suite.add("interface", f"argument-types-{form}", [base], ops)
    ops = [["new", 0, 0], ["new", 1, 1], ["frame", 0], ["frame", 1]]
    for i in range(8):
        ops += turn(i % 2, i)
        ops += [["frame", (i + 1) % 2]]
    suite.add("interface", "independent-games", [base, other], ops)
    ops = [["new", 0, 0], ["new", 1, 0]]
    for i in range(5):
        ops += turn(0, i)
    for i in range(5):
        ops += turn(1, i)
    suite.add("interface", "same-level-twice", [base], ops)
    ops = list(opening)
    for i in range(4):
        ops += (
            [["scribble", 0], ["frame", 0]]
            + turn(0, i)
            + [["scribble", 0], ["frame", 0]]
        )
    suite.add("interface", "frames-are-copies", [base], ops)
    ops = list(opening)
    for i in range(5):
        ops += turn(0, i)
    ops += (
        [["untouched", 0], ["new", 1, 0], ["frame", 1]]
        + turn(1, 0)
        + [["untouched", 1]]
    )
    suite.add("interface", "level-left-alone", [base], ops)
    bad_turns = [
        [-1, rolls[0]],
        [ACTIONS, rolls[0]],
        [A.DO.value, rolls[0][:-1]],
        [A.DO.value, rolls[0] + [0.5]],
        [A.DO.value, [1.0] + rolls[0][1:]],
        [A.DO.value, [-0.25] + rolls[0][1:]],
        [A.DO.value, []],
    ]
    for index, (action, numbers) in enumerate(bad_turns):
        ops = list(opening) + turn(0, 0)
        ops += [["step", 0, action, numbers], ["frame", 0]] + turn(0, 1) + turn(0, 2)
        suite.add("interface", f"rejected-turn-{index}", [base], ops)
    over = edit(tile(plain, B.LAVA), player_health=2)
    ops = list(opening) + [["step", 0, A.RIGHT.value, rolls[0]], ["frame", 0]]
    for i in range(4):
        ops += turn(0, i)
    ops += [["step", 0, ACTIONS, rolls[0]], ["frame", 0]]
    suite.add("interface", "after-the-end", [levels.dump(over)], ops)

    def broken(change) -> dict:
        level = levels.dump(tile(rich, B.TREE))
        change(level)
        return level

    def set_row(level: dict, row: str) -> None:
        level["floors"][0]["tiles"][3] = row

    faults = {
        "eight-floors": lambda lv: lv["floors"].pop(),
        "ten-floors": lambda lv: lv["floors"].append(lv["floors"][0]),
        "short-row": lambda lv: set_row(lv, lv["floors"][0]["tiles"][3][:-1]),
        "missing-row": lambda lv: lv["floors"][2]["tiles"].pop(),
        "unknown-symbol": lambda lv: set_row(lv, "?" + lv["floors"][0]["tiles"][3][1:]),
        "player-off-board": lambda lv: lv["player"].update(position=[48, 3]),
        "creature-off-board": lambda lv: lv["floors"][0]["creatures"]["passive"].append(
            {"species": "cow", "position": [-1, 5], "health": 3, "cooldown": 0}
        ),
        "too-many-creatures": lambda lv: lv["floors"][0]["creatures"]["ranged"].extend(
            [
                {
                    "species": "skeleton",
                    "position": [5 + i, 5],
                    "health": 3,
                    "cooldown": 0,
                }
                for i in range(3)
            ]
        ),
        "unknown-species": lambda lv: lv["floors"][0]["creatures"]["melee"].append(
            {"species": "dragon", "position": [5, 5], "health": 3, "cooldown": 0}
        ),
        "floor-nine": lambda lv: lv.update(floor=9),
    }
    for name, change in faults.items():
        ops = (
            [["new", 0, 1], ["new", 0, 0], ["frame", 0]]
            + turn(0, 0)
            + [["new", 1, 1]]
            + turn(0, 1)
            + turn(0, 2)
        )
        suite.add("interface", f"rejected-level-{name}", [base, broken(change)], ops)


def cases() -> list[Session]:
    """Build the whole private suite.

    Returns:
        Every session in a fixed order.
    """
    suite = Suite()
    seed = SEED % 100_000
    staged(suite, seed)
    journeys(suite, seed)
    chance(suite, seed)
    interface(suite, seed)
    return suite.sessions
