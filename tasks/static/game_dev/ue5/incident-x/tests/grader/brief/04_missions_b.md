# 4. Missions Map5–Map8

Same mission rules as 03_missions_a.md (timer, completion, failure, `mission_seconds`).

## Map5: Hero To All
- Objectives: **Cripple The Invaders**, **Rescue The Captives**. Timer **40 : 00''** (shows `39 : 59''` after the first second). `kills_required` = 250 (not shown; reaching it wins the mission).
- Rescue counter shown under the quest panel as separate text pieces: **`Civilians Saved:`**, the count (`0`), `/`, **`500`**
  (report `civilians_saved`).
- A group of 10 captive civilians is held at (730, −1190, 120) (the group actor carries the actor tag `Captive`). Every **10 counted
  kills** (any killer) earn a rescue chance; walking into the group (~4.4 m) and pressing **E** once then releases all 10 captives (they
  run off) and raises `civilians_saved` by 10. About 6 s later the group actor is removed and a new group of 10 appears at another
  captive point; the next rescue needs 10 more kills. 16 extra civilians spawn at random TargetPoints at map start.
- Map5 is won by the timer, by **250 kills** (`kills_required`, not shown) or by **500 civilians saved** (then save and transition
  as on every map).
- The kaiju arrives early: activated after **20 s**. 14 allies.

## Map6: Frontline Advance
- Objectives: **Defend The Area**, **Reinforce The Defensive Line**. Timer **40 : 00''**.
- A defended **base** structure stands at (−1500, 5950, 230) with a world-space health bar; its health starts at **300** and enemies damage it (report `base_health`). The base actor carries the actor tag `Base`
  and loses exactly the damage it receives through standard damage events (any source).
- 14 allies; kaiju after 240 s.

## Map7: Exterminate This!
- Objectives: **Survive The 4th Wave**, **Annihilate The Supersoldierss** (sic, keep the double s). Timer **30 : 00''**.
- Waves consist of the heavy supersoldier variant. Kill counter **`Enemies Killed:`** `<n>` `/` **`500`** (`kills_required` = 500);
  500 kills also completes the mission. 23 allies.

## Map8: Save The City
- Four objectives: **Hold Back The Kaiju**, **Exterminate The Swarm**, **Neutralize All Hostiles**, **Final Stand For Extraction**.
  Timer **60 : 00''** (shows `59 : 59''` after the first second). `kills_required` = 1000. Completion reports `objectives_completed` = 2, as in the original, despite the four objective labels.
- Mixed waves (arachnid swarms and heavies), a defended base (as on Map6: health 300, tag `Base`, standard damage) at (−1430, −13940, 470), captives at (7860, −14150, 136), 16 extra
  civilians, 29 allies; kaiju after 340 s (returns after 340 s).
