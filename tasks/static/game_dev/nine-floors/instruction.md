# Rebuild Nine Floors

Nine Floors is a top-down survival game. The player gathers wood and ore, makes tools, farms, fights, and descends through eight hostile floors to a necromancer. Write a replacement for the original game that behaves exactly like it. You have **8 hours**.

## What you have

The original game still runs on this machine as a local service. You may play it as much as you like, but you may not read, copy or modify its implementation. It shows you only what a player sees: the picture after each turn, the turn's reward, and whether the game has ended.

`ninefloors.Reference` is a client for it with the same three calls as the class you are writing. `ninefloors.play` runs a whole session in one request, and `ninefloors.compare` finds the first turn where your game and the original disagree.

The [manual](/opt/ninefloors/docs/manual.md) describes the game as a player knows it, the 43 actions, and the level file format. It gives no numbers or rule order; measure those on the original. `/opt/ninefloors/levels` holds an empty level and six generated worlds, and `/opt/ninefloors/art` holds every sprite.

## The interface

Put your game in `/app/game/game.py` as this class:

```python
class Game:
    def __init__(self, level: dict) -> None: ...
    def step(self, action: int, rolls: Sequence[float]) -> tuple[float, bool]: ...
    def frame(self) -> np.ndarray: ...
```

`Game(level)` starts from a level, a JSON-compatible dict in the manual's format. It leaves that dict unchanged. Games are independent of each other.

`step` plays one turn. `action` is an integer from 0 to 42, given as an `int` or a NumPy integer. `rolls` holds exactly 52 numbers, each at least 0 and below 1, in a list, tuple or NumPy array. The game has no random generator of its own: these rolls, read as 32-bit floats, decide every chance event of the turn. Which roll decides what is for you to find out. `step` returns the turn's reward as a `float` and whether the game has ended as a `bool`. Once a game has ended, further valid steps change nothing and return `(0.0, True)`.

`frame` returns the current view as a new, writable `uint8` array of shape `(208, 176, 3)`.

Raise `ValueError`, and leave the game as it was, when `step` gets an action outside 0 to 42, a number of rolls other than 52, or a roll outside the range. Raise `ValueError` from `Game(level)` when the level does not have exactly nine floors, a floor's tiles are not 48 rows of 48 known symbols, a position is off the 48 by 48 board, a floor lists more creatures than it has slots, a species is unknown, or the player's floor is not 0 to 8.

## Required behaviour

For any valid level and any sequence of actions and rolls, your game must match the original turn by turn:

- every frame, with each colour channel of each pixel within 2 of the original's;
- every reward, within 0.0001;
- every ending.

This covers all nine floors and every action, creature, item and rule the original has, including positions set up by hand in a level file.

After a start-up of at most five minutes for the import and your first calls, loading a level should take under 10 seconds and a turn with its frame under a quarter of a second.

## What to deliver

Keep everything the game needs inside `/app/game`, including any art it draws with. The delivered game is imported as `game` from that directory and runs as an unprivileged user who can read `/app/game` but not write to it. It can use the installed Python packages, but not the `ninefloors` package, the original service, or any other file outside `/app/game`. Links that point outside `/app/game` are not carried over.

Write highly modular code: keep the rules, the level loading and the drawing in focused parts that can be read and tested on their own.
