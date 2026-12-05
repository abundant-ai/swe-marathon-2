# Controls contract (keyboard + mouse)

The game is played by pressing exactly these keys (injected through the player controller, legacy input or Enhanced
Input both work). Gamepad support is optional.

## Boot and menus
| Key / input | Action |
|---|---|
| any key | Skip a cutscene (allowed only after its 12 s minimum, see 01_foundation.md) |
| Left Mouse | Click menu buttons (a click lands on the button **text**: labels must be exactly as specified, each in a plain UMG Text widget (`UTextBlock`), not Rich Text) |
| Arrow keys + Enter | Navigate / accept menu entries (optional) |

## On foot (campaign maps)
| Key | Action |
|---|---|
| W / A / S / D | Move relative to the camera |
| Mouse | Look / orbit the third-person camera (the camera follows the control rotation) |
| Left Shift (hold) | Sprint |
| Space Bar | Jump |
| Left Ctrl | Crouch / slide |
| Right Mouse (hold) | Aim (over-the-shoulder zoom) (report `aiming`) |
| Left Mouse | Shoot (hold = full-auto) (report `shots_fired`) |
| I (hold) + mouse | Radial weapon wheel: point right / below / left / above (revolver / rifle / SMG / holster), release I to choose |
| R | Reload |
| Middle Mouse | Throw grenade (report `grenades`) |
| Q | Melee attack (report `melee_toggles`) |
| C | Roll-cover |
| E | Interact (e.g. release captives on Map5) |
| Tab | Show the quest panel again |
| N | Toggle night/thermal vision (in aim-down-sight view) |
| Escape (or P) | Pause menu |

