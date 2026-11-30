# Build Merrow Bay

## Goal

Merrow Bay is our open-world crime game for PC with online play: a city of three maps joined by
highways and a ferry, people and traffic going about their day, cars and boats, guns and cover,
crimes and a police response, missions, an economy, a day-night clock and weather, a HUD and
menus, saving, and online play for up to eight players. The design is done and the art library is
in the project; what the library lacks, the game makes (the props of chapter 3 and the motorbike
and boats of chapter 6 of the design document, for example). Build the game.

The design document is the specification. It says what the game must do, how it must behave and
how our QA team reads it; where it gives a number, the game stays inside it. Everything it puts in
scope for this milestone is wanted, and nothing more.

## Context

- The design document is `/app/design/GDD.md`. The game builds its maps from the world plans in
  `/app/design/plan/`, whose format is in `/app/design/plan/FORMAT.md`. Only Downtown's plan,
  `downtown.json`, is ready. The Ashby Port and Sable Hills plans, the Sable Hills heightmap and
  `links.json` will come in the same format, so the game builds every map from its plan file;
  until they come, asking for one of those maps may simply report that its plan is missing.
- The game project is in `/app/game`: a Godot 4.7.2 project with the engine settings, the input
  actions and an empty main scene already in place, a `DevConsole` autoload whose commands are
  not implemented yet, and the art library in `assets/vendor/` (CC0 meshes, bodies, hair and
  animations; see `/app/game/README.md`).
- Godot 4.7.2 is in `/opt/godot` and runs as `godot`. Its API documentation is in
  `/opt/godot/docs/classes/` (one XML file per class) and its manual in `/opt/godot/docs/manual/`
  (HTML).
- Our QA team plays every build with bots: they run the game headless, press the same input
  actions a player presses and read what the game exposes for them. Their kit and its playtests
  are in `/app/qa-kit` (see `/app/qa-kit/README.md`); `qa run` plays them against `/app/game`.
  Use it as often as you like. Its playtests exercise part of the design document (`qa list`
  shows which rules); the rest of the document is just as much part of the game.
- Python 3.12, Blender, Mesa and Xvfb are installed. There is no internet access; a server and
  clients on this machine can connect to each other.

## What to deliver

The game, as the Godot project in `/app/game`.

- It is written in GDScript and shaders only, and runs with the command lines in chapter 17 of
  the design document, headless as well as windowed.
- We take the project folder as it is, without its `.godot` folder. From `assets/vendor/` we keep
  only the `.import` and `.tres` files and use the art library as we ship it, so keep the meshes,
  materials and scenes you make outside `assets/vendor/`.
- It is done when the game does what the design document asks.
