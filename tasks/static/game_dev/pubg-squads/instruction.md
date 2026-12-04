# Build a PUBG-style squad battle royale in Unreal Engine 5

Build a 3D multiplayer game that a group of friends can play from the lobby to a chicken dinner. Up to 40 people enter a round in squads of four. Everyone starts empty-handed. Players search a rural map for weapons, move as a visible blue wall closes around the safe area, and try to keep their squad alive. The last squad with a living member wins.

## Starting project and delivery

Create an editable Linux UE5 project at `/app/pubg/BattleRoyale.uproject`. The [design brief](environment/inputs/assets/brief/00_overview.md) and [reference images](environment/inputs/assets/brief/reference/keyframes/index.md) describe the game. Supply the playable maps, characters, animations, sounds, and menus in the project. Use C++, Blueprints, or both. I’d prefer the HUD to read the same zone schedule the match uses. You can organize the project however you like.

Keep the source, assets, README and demo media under `/app/pubg`. Put recorded videos in `Demos/`. Unreal replays can also stay in `Saved/Demos/`. Keep editable source and assets outside the top-level `build/` folder. That folder, generated binaries, intermediate files and caches are left out when the project is transferred.

Include `build.sh` and `play.sh` in `/app/pubg`. The first builds and cooks the Linux game from source. The second opens a packaged client at the main menu and passes its arguments through to Unreal. It should run from a read-only installation. Put player settings and saves in the user profile, and let two people on the same computer launch separate windows with their own profiles. In the project README, give the exact commands for hosting a room, joining from another machine, and running two independent clients locally. Record the UE version and credit the assets you use. Friends on the same network should be able to play without an online account.

## What to build

Read the [five chapters and supporting contracts](environment/inputs/assets/brief/index.md). Deliver them together as one game. Start with a working squad lobby, then build the map and loot, movement and combat, the blue zone, and the end of the round.

Players can loot an AK-47, M16, SCAR, or RPG and carry up to two weapons at once. If both slots are full, let the player choose which weapon to leave behind. The three rifles take a Red Dot Sight, a 2x Scope or a 4x Scope. Let the player switch a rifle between semi-auto and full-auto and see which mode they picked. Helmets and vests come in levels I, II and III. Each has its own worn slot. A squadmate watching you take a helmet should see you put it on. When a player dies, they leave active play immediately. A living player within 2 metres of the body can take what the dead player was actually carrying. The surviving members of the winning squad sit down and eat chicken on screen.

## How it should feel

Use the [reference frames](environment/inputs/assets/brief/reference/keyframes/index.md) for character scale, cover, terrain, and the way information sits on the screen. Let each player switch between first person and third person during a match. Give the player a believable sense of weight. Boots should meet the slope. Watch the equipped survivor from both sides as they stand, crouch, take a step and fire. On screen, the right hand should hold the rear grip and its index finger should reach the model’s trigger as it fires. The stock should rest against the right shoulder, with the other hand farther forward. Fingers should wrap around the item and the wrists should turn naturally with the forearms. A nearby teammate should see the same action the player hears. Watch a shot cross the road. It takes time to get there and drops on the way. A wall strike should throw off dust or chips. A hit on another player should give a brief green splash and leave a small puncture mark that follows their body. Give each player a compass across the top of the screen that follows their own camera. A player standing at the edge of town should be able to watch the blue wall pass a building without opening the map. Each time it closes, it should travel faster and take more health from anyone caught outside.

## When the game is ready

Friends can join, finish a match, and play another without restarting their clients. A small match works with two full squads. A full one supports ten. Each person has their own controls and view of the same world. If two people reach for the last item in a body’s inventory, one gets it and both see it disappear. A squad can still win after losing three members. Deliver the [playthroughs](environment/inputs/assets/brief/contract/demos.md) with the project so someone else can try these situations.
