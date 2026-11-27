"""Seeded game states and ordinary player inputs used by the private replay suite."""

from dataclasses import dataclass
from functools import lru_cache

import jax
import jax.numpy as jnp
import numpy as np
from expedition.api import reset
from expedition.constants import LEVEL_ACHIEVEMENT_MAP
from expedition.constants import Action as A
from expedition.constants import BlockType as B
from expedition.constants import ItemType as I
from expedition.constants import ProjectileType as P
from expedition.state import EnvState

CENTER = (24, 24)


@dataclass(frozen=True)
class Case:
    """One reproducible encounter and the state fields that show its outcome."""

    family: str
    feature: str
    name: str
    initial: EnvState
    actions: tuple[int, ...]
    fields: tuple[str, ...]
    record: tuple[str, ...] = ()


@lru_cache(maxsize=12)
def world(seed: int) -> EnvState:
    """Create a real seeded episode for tests that use or specialize its terrain.

    Args:
        seed: Public generator seed.

    Returns:
        A seeded nine-floor state with all persistent progress initialized.
    """
    return reset(jax.random.PRNGKey(seed))


def entered(state: EnvState, level: int) -> EnvState:
    """Restore the permanent floor-entry flags, earlier kill gates and unspent XP.

    Args:
        state: Existing nine-floor episode.
        level: Furthest reached floor in this restored game.

    Returns:
        Checkpoint with matching entry flags, earlier kill gates and unspent XP.
    """
    flags = state.achievements.at[LEVEL_ACHIEVEMENT_MAP[1 : level + 1]].set(True)
    kills = state.monsters_killed.at[1:level].set(8)
    return state.replace(
        player_level=jnp.int32(level),
        player_xp=jnp.int32(level),
        achievements=flags,
        monsters_killed=kills,
    )


def arena(seed: int, level: int = 0) -> EnvState:
    """Set up a small accessible area within a generated world for a staged playtest.

    Args:
        seed: World seed.
        level: Active floor for the encounter.

    Returns:
        A world with the player facing right in a five-by-five clearing.
    """
    state = entered(world(seed), level)
    terrain = (
        state.map.at[level]
        .set(B.WALL.value)
        .at[level, 22:27, 22:27]
        .set(B.GRASS.value if level == 0 else B.PATH.value)
    )
    return state.replace(
        map=terrain,
        item_map=state.item_map.at[level].set(0),
        player_position=jnp.array(CENTER),
        player_level=jnp.int32(level),
        player_direction=jnp.int32(A.RIGHT.value),
    )


def edit(state: EnvState, **values: object) -> EnvState:
    """Replace scalar or shaped values while preserving the public leaf dtypes.

    Args:
        state: Starting state.
        **values: Fields of the state, or inventory fields prefixed with inv_.

    Returns:
        Updated state with unchanged array shapes and scalar types.
    """
    attrs = {}
    inventory = {}
    for name, value in values.items():
        if name.startswith("inv_"):
            key = name[4:]
            inventory[key] = jnp.asarray(
                value, dtype=jnp.asarray(getattr(state.inventory, key)).dtype
            )
        else:
            attrs[name] = jnp.asarray(
                value, dtype=jnp.asarray(getattr(state, name)).dtype
            )
    return state.replace(inventory=state.inventory.replace(**inventory), **attrs)


def tile(state: EnvState, block: B, offset: tuple[int, int] = (0, 1)) -> EnvState:
    """Place a terrain tile at an offset from the player.

    Args:
        state: Starting checkpoint.
        block: Terrain to place.
        offset: Row and column displacement from the player.

    Returns:
        The state with that terrain cell replaced on the active floor.
    """
    r, c = map(int, state.player_position)
    return state.replace(
        map=state.map.at[int(state.player_level), r + offset[0], c + offset[1]].set(
            block.value
        )
    )


def creature(
    state: EnvState,
    group: str,
    kind: int,
    offset: tuple[int, int],
    health: float = 4.0,
    cooldown: int = 0,
) -> EnvState:
    """Insert a live creature in the first slot, keeping collision occupancy in sync.

    Args:
        state: World for the encounter.
        group: Public entity array to populate.
        kind: Species-table row.
        offset: Position relative to the player.
        health: Starting health.
        cooldown: Starting attack timer.

    Returns:
        World with the creature active on the current floor.
    """
    level = int(state.player_level)
    pos = state.player_position + jnp.array(offset)
    mobs = getattr(state, group)
    mobs = mobs.replace(
        position=mobs.position.at[level, 0].set(pos),
        mask=mobs.mask.at[level, 0].set(True),
        type_id=mobs.type_id.at[level, 0].set(kind),
        health=mobs.health.at[level, 0].set(health),
        attack_cooldown=mobs.attack_cooldown.at[level, 0].set(cooldown),
    )
    return state.replace(
        **{group: mobs}, mob_map=state.mob_map.at[level, pos[0], pos[1]].set(True)
    )


def cases(seed: int) -> list[Case]:
    """Cover successful actions, blocked controls, boundaries and connected game journeys.

    Args:
        seed: Private, versioned scenario seed.

    Returns:
        Registered encounters grouped by gameplay feature, with frame checks on journeys.
    """
    out = []

    def add(
        family: str,
        feature: str,
        label: str,
        state: EnvState,
        actions: list[A | int],
        fields: str,
        record: str = "",
    ) -> None:
        """Attach the exact player controls and observable fields for one encounter.

        Args:
            family: Scoring dimension.
            feature: Within-dimension feature that groups equivalent controls.
            label: Unique encounter name.
            state: Starting checkpoint.
            actions: Ordinary inputs in playback order.
            fields: Space-separated outcome names.
            record: Optional space-separated visual criteria.
        """
        inputs = tuple(a.value if isinstance(a, A) else a for a in actions)
        out.append(
            Case(
                family,
                feature,
                label,
                state,
                inputs,
                tuple(fields.split()),
                tuple(record.split()),
            )
        )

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
    for a in (A.LEFT, A.RIGHT, A.UP, A.DOWN):
        d = {1: (0, -1), 2: (0, 1), 3: (-1, 0), 4: (1, 0)}[a.value]
        for b in (B.GRASS, B.WATER, B.LAVA, B.TREE, B.ICE_SHRUB):
            add(
                "world",
                "walk",
                f"{a.name}-{b.name}",
                tile(plain, b, d),
                [a],
                "player_position player_direction",
            )
    edge = edit(plain, player_position=[0, 0])
    add(
        "world",
        "walk",
        "north-west-boundary",
        edge,
        [A.UP, A.DO, A.LEFT, A.PLACE_STONE],
        "player_position player_direction map inventory",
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
            add(
                "economy",
                "harvest",
                f"{b.name}-tier{tool}",
                s,
                [A.DO],
                "map inventory player_drink player_thirst achievements",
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
            add(
                "economy",
                "recipes",
                f"{a.name}-{mode}",
                s,
                [a, a],
                "inventory achievements",
            )
    add(
        "economy",
        "recipes",
        "stack-ceilings",
        edit(station, inv_arrows=98, inv_torches=98),
        [A.MAKE_ARROW, A.MAKE_TORCH, A.MAKE_ARROW, A.MAKE_TORCH],
        "inventory",
    )
    for a in (
        A.PLACE_STONE,
        A.PLACE_TABLE,
        A.PLACE_FURNACE,
        A.PLACE_PLANT,
        A.PLACE_TORCH,
    ):
        for block in (B.GRASS, B.WATER, B.STONE):
            add(
                "world",
                "construction",
                f"{a.name}-{block.name}",
                tile(rich, block),
                [a, a],
                "map item_map inventory light_map achievements growing_plants_mask",
                "torch light" if a == A.PLACE_TORCH and block == B.GRASS else "",
            )
        occupied = rich.replace(item_map=rich.item_map.at[0, 24, 25].set(I.TORCH.value))
        add(
            "world",
            "construction",
            f"{a.name}-occupied",
            occupied,
            [a],
            "map item_map inventory",
        )
    planted = tile(plain, B.PLANT).replace(
        growing_plants_positions=plain.growing_plants_positions.at[0].set(
            jnp.array([24, 25])
        ),
        growing_plants_mask=plain.growing_plants_mask.at[0].set(True),
        growing_plants_age=plain.growing_plants_age.at[0].set(599),
    )
    add(
        "world",
        "farming",
        "ripen-eat-regrow",
        edit(planted, player_food=3),
        [A.NOOP, A.DO, A.NOOP],
        "map player_food player_hunger growing_plants_age achievements",
        "plant",
    )
    add(
        "world",
        "farming",
        "away-from-farm",
        edit(planted, player_level=2),
        [A.NOOP],
        "map growing_plants_age",
    )
    for level in (0, 1, 3, 4, 6):
        s = tile(arena(seed, level), B.CHEST)
        for opened in (False, True):
            add(
                "economy",
                "loot",
                f"chest-{level}-{opened}",
                s.replace(chests_opened=s.chests_opened.at[level].set(opened)),
                [A.DO, A.DO],
                "inventory map achievements chests_opened",
            )
    for color in range(6):
        s = edit(
            plain, inv_potions=[2] * 6, player_health=6, player_mana=2, player_energy=4
        )
        add(
            "magic",
            "potions",
            f"colour-{color}",
            s,
            [29 + color, 29 + color, 29 + color],
            "inventory player_health player_mana player_energy achievements",
        )
    for a in (A.ENCHANT_BOW, A.ENCHANT_SWORD, A.ENCHANT_ARMOUR):
        for b in (B.ENCHANTMENT_TABLE_FIRE, B.ENCHANTMENT_TABLE_ICE):
            s = tile(
                edit(
                    rich,
                    inv_sword=2,
                    inv_armour=[1, 0, 0, 0],
                    inv_ruby=2,
                    inv_sapphire=2,
                ),
                b,
            )
            add(
                "magic",
                "enchant",
                f"{a.name}-{b.name}",
                s,
                [a, a],
                "sword_enchantment bow_enchantment armour_enchantments inventory player_mana achievements",
            )
    add(
        "magic",
        "books",
        "read-cast-spend",
        edit(plain, inv_books=2),
        [A.READ_BOOK, A.READ_BOOK, A.CAST_FIREBALL, A.CAST_ICEBALL, A.READ_BOOK],
        "learned_spells achievements inventory player_mana player_projectiles",
    )
    for a in (A.SHOOT_ARROW, A.CAST_FIREBALL, A.CAST_ICEBALL):
        for good in (False, True):
            s = edit(
                rich,
                learned_spells=[good, good],
                inv_bow=int(good),
                player_mana=2,
                inv_arrows=1,
            )
            add(
                "magic",
                "missiles",
                f"{a.name}-{good}",
                s,
                [a, a, A.NOOP],
                "inventory player_projectiles player_projectile_directions player_mana achievements",
            )
    for att in (A.LEVEL_UP_DEXTERITY, A.LEVEL_UP_STRENGTH, A.LEVEL_UP_INTELLIGENCE):
        s = edit(
            plain,
            player_xp=3,
            player_strength=4,
            player_dexterity=4,
            player_intelligence=4,
        )
        add(
            "campaign",
            "attributes",
            att.name,
            s,
            [att, att],
            "player_xp player_strength player_dexterity player_intelligence",
        )
    for variant, changes in (
        ("hunger", {"player_hunger": 24, "player_thirst": 20, "player_fatigue": 30}),
        (
            "regen",
            {
                "player_recover": 25,
                "player_health": 4,
                "player_recover_mana": 30,
                "player_mana": 5,
            },
        ),
        ("starve", {"player_food": 0, "player_recover": -15, "player_health": 1}),
        ("sleep", {"player_energy": 8, "player_fatigue": -10}),
        ("rest", {"player_health": 8, "player_recover": 24}),
        (
            "dex",
            {
                "player_dexterity": 5,
                "player_intelligence": 4,
                "player_hunger": 24,
                "player_mana": 1,
            },
        ),
        ("cap", {"timestep": 99999}),
        ("grave", {"player_level": 8, "player_food": 0, "player_recover": -15}),
    ):
        s = edit(plain, **changes)
        actions = (
            [A.SLEEP, A.RIGHT, A.NOOP]
            if variant == "sleep"
            else [A.REST, A.RIGHT, A.NOOP]
            if variant == "rest"
            else [A.NOOP] * 3
        )
        add(
            "survival",
            "vitals",
            variant,
            s,
            actions,
            "player_health player_food player_drink player_energy player_mana player_recover player_hunger player_thirst player_fatigue player_recover_mana is_sleeping is_resting achievements done reward",
            "sleep" if variant == "sleep" else "",
        )
    for group in ("melee_mobs", "passive_mobs", "ranged_mobs"):
        for kind in range(3 if group == "passive_mobs" else 8):
            s = creature(
                edit(
                    plain,
                    inv_sword=3,
                    player_food=2,
                    player_strength=3,
                    sword_enchantment=1,
                ),
                group,
                kind,
                (0, 1),
                3,
            )
            add(
                "combat",
                "melee",
                f"{group}-{kind}",
                s,
                [A.DO, A.DO],
                f"{group} mob_map player_food monsters_killed achievements player_health reward",
            )
    for level in range(9):
        s = entered(world(seed), level).replace(
            player_position=(
                jnp.array(CENTER) if level == 0 else world(seed).up_ladders[level]
            )
        )
        add(
            "combat",
            "ecology",
            f"spawn-floor-{level}",
            s,
            [A.NOOP] * 16,
            "melee_mobs passive_mobs ranged_mobs mob_map",
        )
    for group, offset, kind in (
        ("melee_mobs", (0, 1), 3),
        ("passive_mobs", (2, 1), 1),
        ("ranged_mobs", (0, 4), 4),
    ):
        s = creature(edit(rich, is_sleeping=True, player_energy=3), group, kind, offset)
        add(
            "combat",
            "enemy-turns",
            group,
            s,
            [A.NOOP] * 8,
            f"{group} mob_map mob_projectiles player_health is_sleeping is_resting achievements",
        )
    for projectile in (P.ARROW2, P.FIREBALL, P.ICEBALL):
        act = {
            P.ARROW2: A.SHOOT_ARROW,
            P.FIREBALL: A.CAST_FIREBALL,
            P.ICEBALL: A.CAST_ICEBALL,
        }[projectile]
        s = creature(
            edit(
                rich,
                learned_spells=[True, True],
                bow_enchantment=2,
                player_dexterity=3,
                player_intelligence=3,
            ),
            "melee_mobs",
            2,
            (0, 2),
        )
        add(
            "combat",
            "ranged-damage",
            projectile.name,
            s,
            [act, A.NOOP, A.NOOP],
            "melee_mobs mob_map inventory player_mana player_projectiles monsters_killed achievements",
            "projectile creature",
        )
    for level in range(8):
        s = arena(seed, level)
        s = s.replace(
            item_map=s.item_map.at[level, 24, 24].set(I.LADDER_DOWN.value),
            down_ladders=s.down_ladders.at[level].set(jnp.array(CENTER)),
        )
        for kills in (7, 8):
            add(
                "campaign",
                "ladders",
                f"descent-{level}-{kills}",
                s.replace(monsters_killed=s.monsters_killed.at[level].set(kills)),
                [A.DESCEND, A.ASCEND, A.DESCEND],
                "player_position player_level player_xp achievements",
            )
    boss = tile(arena(seed, 8), B.NECROMANCER)
    for progress, waves, guard in (
        (0, 0, False),
        (0, 2, False),
        (7, 0, False),
        (7, 0, True),
        (0, 1, False),
    ):
        s = edit(boss, boss_progress=progress, boss_timesteps_to_spawn_this_round=waves)
        if guard:
            s = creature(s, "ranged_mobs", 4, (1, 1))
        add(
            "campaign",
            "boss",
            f"wave-{progress}-{waves}-{guard}",
            s,
            [A.DO, A.DO, A.NOOP],
            "boss_progress boss_timesteps_to_spawn_this_round achievements done reward",
            "boss",
        )
    forest = tile(tile(tile(plain, B.TREE), B.TREE, (-1, 0)), B.TREE, (0, -1))
    add(
        "journeys",
        "workshop",
        "three-trees-to-pick",
        forest,
        [A.DO, A.UP, A.DO, A.LEFT, A.DO, A.PLACE_TABLE, A.MAKE_WOOD_PICKAXE],
        "map player_position player_direction inventory achievements reward",
        "harvest bench equipment facing",
    )
    s = arena(seed, 1)
    s = s.replace(
        monsters_killed=s.monsters_killed.at[1].set(7),
        down_ladders=s.down_ladders.at[1].set(jnp.array(CENTER)),
        item_map=s.item_map.at[1, 24, 24].set(I.LADDER_DOWN.value),
    )
    s = creature(s, "melee_mobs", 1, (0, 1), 0.5)
    add(
        "journeys",
        "descent",
        "eighth-kill-return-revisit",
        s,
        [A.DO, A.DESCEND, A.LEVEL_UP_STRENGTH, A.ASCEND, A.DESCEND],
        "monsters_killed player_level player_position player_xp player_strength achievements reward",
        "creature ladder floor health",
    )
    s = edit(tile(arena(seed, 3), B.CHEST), player_mana=9)
    add(
        "journeys",
        "magic",
        "chest-book-both-cast-buttons",
        s,
        [A.DO, A.READ_BOOK, A.CAST_FIREBALL, A.CAST_ICEBALL],
        "inventory learned_spells player_mana player_projectiles achievements reward",
        "equipment projectile",
    )
    s = edit(boss, boss_progress=7, boss_timesteps_to_spawn_this_round=1)
    add(
        "journeys",
        "victory",
        "last-wave-last-hit",
        s,
        [A.DO, A.DO],
        "boss_progress boss_timesteps_to_spawn_this_round achievements done reward",
        "boss terrain",
    )
    # A single adjacent grave fits one summon. It occupies the source tile until defeated.
    # The initial attempted strike triggers a real final-wave spawn at the end of that turn.
    s = tile(tile(arena(seed, 8), B.NECROMANCER), B.GRAVE, (-1, 0))
    s = edit(
        s,
        boss_progress=7,
        boss_timesteps_to_spawn_this_round=2,
        inv_sword=4,
        sword_enchantment=1,
        player_strength=5,
        player_intelligence=5,
        player_health=13,
        inv_armour=[2, 2, 2, 2],
        armour_enchantments=[2, 2, 2, 2],
    )
    from expedition.constants import Achievement

    established = [
        Achievement.MAKE_WOOD_SWORD.value,
        Achievement.MAKE_STONE_SWORD.value,
        Achievement.MAKE_IRON_SWORD.value,
        Achievement.MAKE_DIAMOND_SWORD.value,
        Achievement.MAKE_DIAMOND_ARMOUR.value,
        Achievement.ENCHANT_SWORD.value,
        Achievement.ENCHANT_ARMOUR.value,
        Achievement.DAMAGE_NECROMANCER.value,
    ]
    s = s.replace(achievements=s.achievements.at[jnp.asarray(established)].set(True))
    add(
        "journeys",
        "victory",
        "summon-defend-strike",
        s,
        [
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
        ],
        "boss_progress boss_timesteps_to_spawn_this_round melee_mobs ranged_mobs monsters_killed player_health achievements done reward",
        "boss creature",
    )
    for index in range(4):
        actions = np.random.default_rng(seed + index).integers(0, 43, 24).tolist()
        add(
            "journeys",
            "free-play",
            f"generated-{index}",
            world(seed + index),
            actions,
            "full reward done",
        )
    return out
