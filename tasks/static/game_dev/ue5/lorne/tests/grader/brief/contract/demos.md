# Demo traces (provided by you)

Some UI flows depend on widget layout that only your build defines. For these you provide a **demo trace**: a JSON array of
`ue-playtest` trace steps stored in your project at `/workspace/exports/project/Demos/<name>.json`. It is replayed on a fresh launch of your
game (input steps only: `key`, `click`, `click_text`, `look_at`, `goto`, `wait`, `frame`, `mark`, `shot`; camera and quit steps are
dropped; at most 60 minutes); the invariants below must hold during that replay, whatever exact steps your trace uses.

| Demo | Must show | Invariants that must hold during the replay |
|---|---|---|
| `inventory_tabs` | From the title screen: start a New Game, open the inventory with **I** and visit every tab (INVENTORY, TALENTS, MAP, QUESTS, TECH TREE) by clicking the tab titles, then close it. | the five tab titles and `WORLD MAP` (MAP page), `Ability Points` (TALENTS page), `Crafting Stations` (TECH TREE page) are shown; `paused`/movement rules hold; afterwards the tab titles are gone; no crash |

The trace must start from the boot map (the title and menu are not skipped). Use `{"wait": N}` steps generously: the world needs
~15 s to stream in after New Game.
