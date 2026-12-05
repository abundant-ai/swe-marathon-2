# Demo traces to deliver

Two flows depend on how you lay out your menus and inventory. For each, deliver an input trace that performs it: a JSON array of steps in the format `ue-playtest --help` describes (key presses, mouse clicks at 1280 × 720 coordinates, clicks on visible text, waits, named screenshots). Save them as `/workspace/exports/project/Demos/<name>.json`.

| Demo | Starts | Must show |
| --- | --- | --- |
| `host_room` | A fresh boot into the main menu | The main menu with **HOST ROOM**, **JOIN ROOM** and **QUIT**; the room after choosing **HOST ROOM**, with its ten squad cards; this player seated in squad 01 and ready |
| `loot_and_swap` | A round hosted from the command line with `allow_partial_squads` set to 1, this player alone in squad 01, at its start site | The inventory opened with the **NEARBY** column listing the site's loot; one gun taken into slot 1 and another into slot 2 by clicking them; then a third gun taken, the exchange prompt shown, slot 1 chosen, and the exchanged gun lying on the ground afterwards |

Each trace is played on a new launch and has to work there, not only on the run you recorded it from. Try them with the tools before you finish.
