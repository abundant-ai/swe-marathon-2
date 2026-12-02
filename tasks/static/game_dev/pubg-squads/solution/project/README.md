# Dinner at the Ridge

Dinner at the Ridge is a LAN squad game for Linux Unreal Engine 5.8.4. One player hosts. As many as 39 others can join from separate clients. Click a squad card or one of its open seats, then choose Ready. The four squadmates wear olive, slate, sage and clay field gear so you can recognize each other across the road. A round begins when every occupied squad has four ready players and at least two squads are occupied.

## Build and join

From this directory, run `UE_ROOT=/opt/unreal ./build.sh`. The script builds the editor module, imports the character and trees and creates the game materials and sound assets, then cooks a Linux client into `build/Linux`.

Run `./play.sh -windowed -ResX=1280 -ResY=720 -PlayerName=Rowan` and choose **Host a room**. Give your friends the host machine's LAN address and UDP port 7777. On each other machine, start the same build with `./play.sh`, enter that address in the main menu, and choose **Join room**. For two clients on the same machine, open a second terminal and run `./play.sh -windowed -ResX=1280 -ResY=720 -PlayerName=Morgan`. Join `127.0.0.1:7777`.

For a full room, leave the host running and join 39 separate clients. Choose four players per squad. Try a forty-first client before readying the room. Once the lobby is full, ready all ten squads to start the countdown. Players who join an active match with space available wait for the next round.

## Arena

The road runs across the arena from the Farm to the Depot. Coordinates in the map below are metres relative to the middle of the road.

```text
                       Y −
             Farm house                 Depot yard
                  |                     and warehouse
 west sedan ======+======= road ========+========== east sedan
          Farm cottages        Ridge
                                (33, 47)
                       Y +
```

The three Farm houses stand at (−90, 23), (−70, 26), and (−65, −28). The Depot warehouse is at (70, −22). Six more houses line the east road from 218 to 333 metres. Two have an outside staircase leading to a balcony and an upper room with windows on both sides. The highest ridge rises beyond them to the east. The map shades the same hills you can climb on foot and marks each house on its own side of the road. The ten shelters circle these landmarks in 36-degree steps, at alternating distances of 194 and 244 metres from the centre. Each shelter has one of each weapon, two ammunition types and a spare rocket. At the Squad 01 shelter, the spare rocket is on the ground at (208, 0.7) metres, just east of where the squad starts. If two people want to search it together, stand on opposite sides and use the nearby interaction prompt on each screen.

## Playing a round

Move with WASD. Hold Shift to sprint, press C to crouch, and press Space to jump. E opens the named interaction. Q selects another when prompts overlap. Press 1 or 2 to switch slots, R to reload, Tab for inventory and M for the map. Click an item in a loot panel to take it. If both slots are full, choose which weapon to put down. Items and bodies are within reach at 2 metres on foot when the path is clear.

The arena starts with a 400-metre safe radius. The five holds last 60, 50, 40, 30 and 20 seconds. The contractions last 30, 25, 20, 15 and 10 seconds and end at radii of 300, 205, 120, 50 and 0 metres. Health loss outside the wall rises from 1 to 2, 4, 8 and 12 per second. At five minutes even the centre becomes unsafe. A squad wins when everyone still alive belongs to it. If the last squads go out together, the round ends in a draw.

The virtual AK-47 holds 24 rounds, the M16 holds 21, the SCAR holds 26, and the RPG carries one loaded rocket. Each rifle starts on SEMI. Press B to switch the rifle in your hands to AUTO. Holding left mouse spends one round in SEMI and keeps firing in AUTO until you release it or run out. Each rifle remembers its mode. The RPG fires once per press. A reload takes 1.3 seconds. Switching slots or entering a sedan cancels it. The two rifles chambered for the same in-game ammunition draw from the same reserve.

## Camera, equipment and impacts

Press V to move from the shoulder camera to eye level. Press V again to return. Right mouse aims in either view. Tab shows both worn pieces beside the two weapon slots. Choose a helmet or vest from Nearby loot to wear it. An exchange leaves the old piece in the list. Each starting shelter has three helmets and three vests on the other side of the ammo row. The next row holds a Red Dot Sight, a 2x Scope and a 4x Scope, in that order. At Squad 01 their map coordinates are (198.8, 12), (201.8, 12) and (204.8, 12). Select a rifle, press E by a sight and click its name. Find the attached sight beside the rifle in Tab. A swap leaves the previous sight on the ground. Hold right mouse to look through the glass from either camera. Release to return to the view you chose. The Red Dot shows the street at its original size, the 2x has a green ring and the 4x has a fine crosshair. A sight stays attached when the rifle changes hands.

The game uses one downward acceleration and a single flight speed for the three rifles. The visible flight and the server collision sample the same curve. Contact with scenery produces chips. Contact with an opponent produces a green puff and a small mark on their clothes. Each gear level reduces game damage to its covered area by 15 percentage points, rounded up to the next whole health point. The blue zone still applies its scheduled damage.

## Assets

The four squad members use the MakeHuman Community’s CC0 adult rig and fitted boots. Each has a separate skin, hairstyle and top. The default survivor wears a rolled-sleeve shirt and tie. The others wear a field jacket, an olive crew shirt and a dark collared work shirt. Each outfit has matching first-person sleeves and a seated version for dinner. The three original helmet models fit this head. The separate vest meshes use parts of DanlyVostok’s *Military tactical suit*, converted by Operation Steel Tide and refitted for this character. [MakeHuman system assets](https://www.makehumancommunity.org/assets/assetpacks/makehuman_system_assets.html) · [MakeHuman asset license](https://github.com/makehumancommunity/makehuman/blob/master/LICENSE.md) · [Vest source](https://sketchfab.com/3d-models/military-tactical-suit-lowpolygameready-ef698ce36b1545a78ce592dd3db4c7ed) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [Vest conversion](https://github.com/cktang88/3d-fps)

Osmic made the textured M16, supplied here with its original diffuse and normal detail, resized for the player rig. [M16 rifle](https://opengameart.org/content/m16-rifle) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

Lamoot sculpted the AK-47 exterior. Lucian Pavel made and painted the RPG. Both artists released their props under CC0. AdamKokrito made *ScarL* under CC BY 3.0. This project adapted the three models for the player's hands and for loot on the ground. The finish palette for the AK-47 uses colour placements from Byzmod3d's CC0 game prop. [Lamoot](https://opengameart.org/content/high-poly-ak-47) · [Lucian Pavel](https://opengameart.org/content/low-poly-rpg7) · [ScarL](https://poly.pizza/m/ab1V8RlPDc) · [ScarL license](https://creativecommons.org/licenses/by/3.0/) · [Byzmod3d](https://opengameart.org/content/ak-47-low-poly-weapon-pack-wip)

Quaternius made the birch and maple meshes. Poly Haven supplied the photographs used for the settlement, fields and sky, all under CC0. [Birches](https://poly.pizza/m/R7qMWzb7nk) · [Maples](https://poly.pizza/m/iGFtQd0PJO) · [Grass](https://polyhaven.com/a/leafy_grass) · [Meadow](https://polyhaven.com/a/aerial_grass_rock) · [Asphalt](https://polyhaven.com/a/aerial_asphalt_01) · [Clouds](https://polyhaven.com/a/kloppenheim_06_puresky) · [Clay tiles](https://polyhaven.com/a/clay_roof_tiles_02) · [Plaster](https://polyhaven.com/a/plaster_stone_wall_02) · [Brick](https://polyhaven.com/a/red_brick_03) · [Rock](https://polyhaven.com/a/rock_face_03)

The walk, jog, sprint and forward jump use motion recorded from performer 16, retargeted to the survivor. The animation keeps each planted boot on the terrain and fits both hands to the equipped model. The data used in this project was obtained from mocap.cs.cmu.edu. The database was created with funding from NSF EIA-0196217. [Carnegie Mellon motion captures](https://mocap.cs.cmu.edu/search.php?subjectnumber=16)

The dinner furniture uses Poly Haven’s worn tabletop photographs for colour, normal detail and roughness. The roast uses daidaiaoko’s *Roast chicken*, resized and grounded on an enamel platter. The hand-held portion uses a cropped patch of the same skin texture. We made the chairs, planked table, dishes and the seated arm motion for this game. [Wood Table Worn, CC0](https://polyhaven.com/a/wood_table_worn) · [Roast chicken by daidaiaoko](https://sketchfab.com/3d-models/004fb4d72f6c4e55a15b9025a868d1a3) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

The BattleRoyale source module builds the settlement, room, road and HUD. The roadside grass uses an original blade mesh and leaf texture. It also animates the characters and dinner props. The Unreal editor scripts in `Tools/` create the wall, foliage and paint materials and six original sound effects.

The map shows your position in metres and your heading. The water tower beside the east road at X 320, Y 8 is visible from the first blue boundary. The two documented routes use it to match the wall on foot with the moving edge on the map. The recorder writes two synchronized player tracks per route to `Demos/`. [Playthrough guide](Demos/README.md)
