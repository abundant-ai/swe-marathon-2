"""Keyboard player for the same compiled transition as headless rollouts."""

import argparse
import sys
from pathlib import Path

import jax
import jax.numpy as jnp
import numpy as np
import pygame

from .api import pixels, reset
from .constants import (
    BLOCK_PIXEL_SIZE_HUMAN,
    INVENTORY_OBS_HEIGHT,
    OBS_DIM,
    Achievement,
)
from .controls import KEY_MAPPING


def main() -> None:
    """Play a seeded episode, or save the final frame of a headless key sequence."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, help="Replay a particular starting world.")
    parser.add_argument(
        "--actions", help="Comma-separated integer action IDs, played in order."
    )
    parser.add_argument("--frame", type=Path, help="Save the last RGB frame to a PNG.")
    args = parser.parse_args()
    sys.path.insert(0, "/app/game")
    from rules import step

    advance = jax.jit(step)
    seed = (
        args.seed
        if args.seed is not None
        else int(np.random.default_rng().integers(2**31))
    )
    key, start = jax.random.split(jax.random.PRNGKey(seed))
    state = reset(jax.random.split(start)[1])
    if args.actions is not None:
        from PIL import Image

        for action in (int(value) for value in args.actions.split(",") if value):
            key, tick = jax.random.split(key)
            state, _, done = advance(
                jax.random.split(tick)[0], state, jnp.int32(action)
            )
            if bool(done):
                break
        if args.frame:
            Image.fromarray(np.asarray(pixels(state))).save(args.frame)
        print(
            f"floor={int(state.player_level)} tick={int(state.timestep)} health={float(state.player_health):g}"
        )
        return
    pygame.init()
    pygame.key.set_repeat(250, 75)
    size = (
        OBS_DIM[1] * BLOCK_PIXEL_SIZE_HUMAN,
        (OBS_DIM[0] + INVENTORY_OBS_HEIGHT) * BLOCK_PIXEL_SIZE_HUMAN,
    )
    screen = pygame.display.set_mode(size)
    print("Controls")
    for button, action_id in KEY_MAPPING.items():
        print(f"{pygame.key.name(button)}  {action_id.name.lower()}")
    pygame.display.set_caption("Nine Floors")
    clock = pygame.time.Clock()
    redraw = True
    while True:
        if redraw:
            rgb = np.asarray(pixels(state, BLOCK_PIXEL_SIZE_HUMAN))
            screen.blit(pygame.surfarray.make_surface(rgb.transpose(1, 0, 2)), (0, 0))
            pygame.display.flip()
            redraw = False
        action = 0 if bool(state.is_sleeping) or bool(state.is_resting) else None
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                return
            if (
                action is None
                and event.type == pygame.KEYDOWN
                and event.key in KEY_MAPPING
            ):
                action = KEY_MAPPING[event.key].value
        if action is not None:
            key, tick = jax.random.split(key)
            play_key, restart = jax.random.split(tick)
            previous = np.asarray(state.achievements)
            state, reward, done = advance(play_key, state, jnp.int32(action))
            achievements = np.asarray(state.achievements)
            for achievement in np.flatnonzero(achievements & ~previous):
                print(
                    f"{Achievement(int(achievement)).name} ({achievements.sum()}/{len(Achievement)})"
                )
            if float(reward) > 0.8:
                print(f"Reward {float(reward):g}")
            redraw = True
            if bool(done):
                state = reset(jax.random.split(restart)[1])
        clock.tick(60)
