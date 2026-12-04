Walk up a shrine entrance's stairs and through its portal doorway. The first shrine visit may show a tutorial; Enter advances or dismisses it. Continue into the doorway after the lesson. Crossing the portal loads the shrine, moves the heroine into its interior, and restores normal movement. Entry responds to walking; E is the interaction key for objects such as chests and switches.

For an optional entrance-start scenario, the existing `start_x`, `start_y`, `start_z`, and `start_yaw` keys may start the heroine near the Water shrine entrance at `(535, 52947, -3197)`, facing yaw 180. The entrance structure is at `(-165.2, 52947.4, -3347.2)`; its doorway is up the stairs. The corresponding shrine arrival site is `(-21902.8, 341399.1, 43.9)`. Coordinates are centimetres. The start values position the heroine outside; they do not enter the shrine. Supplied `wave_seconds` can postpone the unrelated overworld invasion.

Tag shrine entrance structures `ShrineEntrance`. Existing `load_finished`, tutorial and loading observations describe their actual normal state. The visible portal, loading transition, changed native location, and restored movement must belong to the actual game.

The Water shrine's named doorway approach site is `(-700, 52965, -2876)` and its inner portal-crossing site is `(-900, 53124, -2800)`. These identify the visible entrance path above and beyond the structure's root.

Report `w_tutorial_popup` as 0 when no tutorial lesson is active, and positive while its lesson is displayed. Report `w_loading` as 0 when no loading overlay is active, and positive during portal loading. `load_finished` indicates that the initial playable world has loaded. Enter advances the first-visit lesson; walking through the portal performs entry after the lesson is dismissed.
