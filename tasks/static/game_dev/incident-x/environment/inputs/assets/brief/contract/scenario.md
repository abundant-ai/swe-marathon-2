# Scenario overrides

The game may be launched with `-GameScenario=<file.json>`. Read values with
`UGameObserveSubsystem::GetScenarioNumber(Key, Default)` (Blueprint: **Get Scenario Number**). When a key is absent, the
function returns your default and the game must behave exactly as specified in the brief.

| Key | Meaning | When to apply |
|---|---|---|
| `mission_seconds` | Replace the current map's mission timer with `0 : <mission_seconds>` (e.g. 45 → the HUD shows `00 : 45''` and counts down from there). Values are ≤ 59. | Every time a campaign map starts (also after a transition or a reload), before the first timer tick (within the first second). |
| `map_overrides` | Optional object keyed by exact map name, containing per-key overrides. A numeric value replaces that scenario key on that map; null makes GetScenarioNumber return its native default for that map. For example, `{"mission_seconds":59,"map_overrides":{"Map3":{"mission_seconds":null}}}` shortens other campaign maps while Map3 retains its real 20-minute timer. | GetScenarioNumber resolves it on each map, including transitions and reloads. Existing scenarios without this object keep their behavior, including shortened direct Map3 starts. |
| `start_health` | Set the player's current health to this value (max health stays 2000). | Once, when the first campaign map of the run starts. |
| `start_kills` | `enemies_killed` (and the on-screen kill counter of Map4 / Map7) starts at this value instead of 0; the kill threshold and everything else stay the same (e.g. 290 on Map4: ten more kills complete the mission). | Every time a campaign map starts, within its first 5 seconds (before the first round spawns). |
| `start_saved` | `civilians_saved` on Map5 starts at this value instead of 0 (e.g. 490: one rescue of 10 reaches 500 and wins the mission). | Once, when the first campaign map of the run starts, within its first 5 seconds. |
| `start_clock` | The map's kaiju clock (the seconds counted against `MonsterActivateTime` / `MonsterDeactivateTime`, 02_combat.md) starts at this value instead of 0, e.g. 225 on Map2: the kaiju appears about 15 s after the map starts. The mission timer is not affected. | Every time a campaign map starts, within its first second. |
| `start_x`, `start_y`, `start_z`, `start_yaw` | Optional finite numeric start position (cm) and facing (degrees). Supply all three position values together; if any is absent, keep the native start. With a complete position and absent yaw, use 0 degrees. The Map_01 southern grenade approach site is (18430, 22550, 538), yaw 90; it begins outside combat contact range. | Apply once on the first campaign map after possession and within its first 5 seconds, before the first wave. Do not reapply on reload or transition, and do not move actors during play. |
| `start_base_health` | Optional positive numeric starting health of the defended base on Map6 or Map8, at most 300; absent means 300. This changes only starting health; enemies still have to attack and defenders still have to fall to deplete it. | Once when the first campaign map starts, within its first second. Reloads restore the native 300. |

Sessions may also start directly on a map (`<game> /Game/Maps/Map3`): every campaign map must be playable when it is the
first map loaded (no menu in between), with its mission, HUD and enemies exactly as when reached through the campaign.

For `start_health`, the supplied value is the current health value, including values above `health_max`; apply it without clamping. Maximum health remains 2000.
