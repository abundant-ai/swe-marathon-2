# Demo traces (provided by you)

Some UI flows depend on your widget layout. For these you provide a **demo trace**: a JSON array of input steps in the
`ue-playtest` trace format (`key` press/release, `click` [x,y] in 1280×720 coordinates, `click_text` regex over on-screen UMG text,
`wait`/`frame`, `mark`, `shot`), saved in `/workspace/exports/project/Demos/<name>.json`. It is played from a fresh boot of your game
(default map, no `--map`) and must show the steps below, which do not depend on your layout. `camera`/`quit` steps are ignored.
Try your demos with `ue-playtest --project /workspace/exports/project/UEGame.uproject --trace /workspace/exports/project/Demos/<name>.json`.

| Demo | Starts at | Must end with |
|---|---|---|
| `select_chapter` | boot (Intro → main menu), no save game | the player in **Map_01** with its mission HUD (`It Comes…`, timer) visible, reached by opening SELECT CHAPTER and clicking the chapter **It Comes…** (not NEW GAME) |

What the replay must show: the main menu was shown (CONTINUE / NEW GAME / SELECT CHAPTER / QUIT), the chapter list was
shown (e.g. `Beast From Beast` visible), the map became `Map_01`, the Map_01 mission title is on screen and the player pawn exists.
