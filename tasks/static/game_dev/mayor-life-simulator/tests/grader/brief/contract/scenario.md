# Scenario overrides

Some sessions start with `-GameScenario=<file.json>`, e.g. `{"start_money": 3000, "start_x": 19800, "start_y": -10425, "start_z": 150, "start_yaw": 180}`.
Read the values with `UGameObserveSubsystem::GetScenarioNumber(Key, Default)`; keys that are absent return the default and change nothing.
Apply them **when `/Game/CityStreets/Maps/CityStreets3` has loaded**, at about these times (after any autosave has been restored, so the
override wins over saved state; the teleport comes last):

| Key | Meaning | When | Milestone |
|---|---|---|---|
| `start_taxi` | 1 = the player already owns the taxi (as if bought); it is parked at the taxi stand ~10 s after the city loads | ~5 s after load | 2 |
| `start_shop_owned` | 1 = the player already owns the gun-shop property (the shop barrier is gone) | ~5 s after load | 3 |
| `start_money` | wallet value | ~5 s after load | 1 |
| `start_time` | clock, in hours (e.g. 20.9 = 20:54) | ~5 s after load | 1 |
| `start_rod_owned` | 1 = the player already owns a fishing rod (as if bought) | ~5 s after load | 4 |
| `start_bait_worm`, `start_bait_crab`, `start_bait_sardine`, `start_bait_squid` | number of baits of that kind owned (as if bought) | ~5 s after load | 4 |
| `taxi_passenger_x`, `taxi_passenger_y` | every taxi passenger appears at the walkable (navmesh) point nearest to (x, y) instead of a random spot | ~3 s after load (before the first passenger appears) | 2 |
| `taxi_destination_x`, `taxi_destination_y` | every ride's destination marker is placed at the walkable (navmesh) point nearest to (x, y) instead of a random spot | ~3 s after load | 2 |
| `start_x`, `start_y`, `start_z`, `start_yaw` | teleport the player (on foot) here, facing `start_yaw` (all of x/y/z must be present) | ~6 s after load, once | 2 |

Other values may be used, so do not special-case the examples. After the overrides everything behaves normally
(spending, earning, autosave).

## Starting at the capital mission

The city supports these additional numeric scenario keys after restoring saved state and before applying any position override:

| Key | Meaning |
|---|---|
| `start_mg1` | Set the initial mission-1 flag to the supplied value (0 or 1). |
| `start_mg6` | Set the mission-6 flag to the supplied value (0 or 1). |

For example, `start_mg1: 0` together with `start_mg6: 1` starts a separate chapter at the capital mission. These are start-state flags, not reporting keys. Keep reporting the active ordinal as `mission` rather than adding separate `mg6` or `mg7` report keys. The existing wallet, clock, property and position overrides also apply to this chapter. A position-only override preserves the saved wallet, ownership and mission state. With no scenario supplied, Continue uses only the game's saved state.

## Starting a later chapter or a separate activity

Some sessions start a later chapter or a single activity directly. They use the additional numeric keys below together with the existing wallet, ownership and position keys. Apply them once, at the same time as the existing wallet override (about 5 s after `/Game/CityStreets/Maps/CityStreets3` has loaded, or after the activity map has loaded when a session starts directly in one), after any saved state has been restored and before the position override. Apply them after `start_mg1` and `start_mg6`, which keep their meaning. They are not reapplied on later map changes; carry the resulting state through your own saving and loading as in normal play. Absent keys change nothing.

| Key | Meaning |
|---|---|
| `start_mission` | 1 to 14: make exactly that mayor mission the active one and clear every other active mission flag, then refresh the mission panel. Missions are active objectives, not a list of completed ones: `start_mission: 14` gives an active, not yet completed mission 14. |
| `start_gang_unlocked_1` … `start_gang_unlocked_4` | 1 = the four gun-shop sales tasks of that gang (1 Malvera, 2 LaverdaCrusa, 3 Bloodrica, 4 Krojin) are already satisfied, so the gang's access opens through the game's own unlock check. It records no sales, changes no money and does not win the encounter. |
| `start_gang_won_1` … `start_gang_won_4` | 1 = that gang's encounter was won earlier (numbering as above). Used to start the town-hall and assassination chapters; a gang played in the session starts unwon. |
| `start_assassination_done_1` … `start_assassination_done_4` | 1 = that DarkWeb assignment (in the order of the mission 12 table) was completed earlier. Only assignments before the one being played are supplied. |
| `start_elected_mayor` | 1 = the player was already elected and has access to the mayor's office. It does not complete mission 14 or open the office laptop. |
| `start_weapon_pistol`, `start_weapon_rifle`, `start_weapon_shotgun` | 1 = the player already owns that weapon (as if bought), in its usual slot (1, 2 and 3), unequipped. |
| `start_institution_park`, `start_institution_parking` | 1 = the city already has its public park or public parking institution. They are prerequisites for a council factory proposal, not an approval. |
| `start_invited_court` | 1 = the player has an active court summons. It provides access to the hearing, without choosing an answer, charging a fine or resolving the case. |
| `start_invited_wedding` | 1 = an active invitation to officiate a wedding. It does not choose a response or complete the ceremony. |

A chapter's start state supplies access and resources, never the result the chapter asks the player to produce: a gang chapter starts with access and a weapon, but its encounter unwon, its kill count at zero and its enemies alive; an election chapter starts unelected; a purchase starts without the purchased item. Applying a value never awards money, records a transaction or shows a completion message.

| `start_item_pistol_ammo` | Finite initial reserve rounds for the owned pistol in slot1. |
| `start_item_shotgun_ammo` | Finite initial reserve rounds for the owned shotgun in slot3; assassination scenes2/3 instead use the declared sniper reserve for their slot3 sniper. |

### Gang encounter prerequisite starts

start_mission = 10 activates only mayor mission 10, clearing all other active main-mission flags. start_gang_unlocked_1 supplies the four actual access prerequisites, without setting Malvera completion or sales display counters. start_weapon_pistol/rifle/shotgun supply actual owned weapons. start_player_health supplies finite initial health and capacity in the authoritative gameplay health state once after initial loading and once after destination-map restoration, before combat; no immunity, death reset or healing during combat. start_item_slot3_ammo supplies finite slot3 reserve ammunition at the same initial/destination setup, not after shots. Normal equip, reload, aiming, damage and death still operate. start_time supplies the initial clock.

### Direct first-scene setup

The first scene supports declared active mission12, owned pistol/rifle/sniper and sniper ammunition100, shop ownership, wallet10000 and four earlier gang victories. These provide access/resources only, not assassination_completed_1 or sequence outcome. All supplied keys must be applied/read back before the real aiming/E/Shoot sequence. No start assassination-completion outcome is supplied for this scene.

### Finite owned-loadout combat starts

start_weapon_pistol/rifle/shotgun grant ownership only. start_mission10 selects the active objective, and start_gang_unlocked_4=1 supplies access prerequisites without any kills or victory. start_item_rifle_ammo300 supplies rifle ammunition; start_player_health20000 applies to the player’s health and maximum capacity, in gameplay hit points. Apply these finite starts after initial restoration, before play, preserving normal live/death logic. Existing position/yaw/time overrides retain their meaning. No enemy health, damage, kill or won outcome is preset.

start_residence_owned initializes ownership of the starting apartment (0 or 1). The declared apartment starting site is x=-800, y=12600, z=6200, yaw=90, supplied by start_x/start_y/start_z/start_yaw. These values supply an owned-home prerequisite and initial pose; they do not purchase, acquire or move furniture.

For a police-response start, `start_equipped_weapon_slot` selects an already owned and coherently equipped weapon in slot 1–3 before player input. `start_weapon_controls_enabled` supplies whether normal weapon controls are usable at that initial state. `start_item_rifle_ammo` supplies finite rifle reserve ammunition. Ownership, initial currency/time, active mission and position use the existing start keys. 

An already-equipped start restores the usable inventory, current weapon and notification/control prerequisites together. It does not count as number-key equipping, aiming, firing or any played outcome. Wanted stars, chasing vehicles, arrest, a fine and a wallet debit are never initialized as outcomes by this start.

### Bank-account access prerequisite

`start_bank_authenticated` is a numeric Boolean prerequisite. When present, apply it after the initial state load at the same setup time as existing wallet overrides. A value of1 grants access to the existing authenticated game account; absent values change nothing. It does not supply receiver/amount fields, transaction history, transfer success or a debit. Existing `start_money` retains its meaning.

### Additional finite start resources

Apply the following numeric values once after initial saved-state and inventory restoration, when the corresponding player or interface exists and before accepting input. A new encounter map may restore its declared finite loadout before combat begins; do not refill health or ammunition after combat input, a shot, damage or a kill. Absent values leave the ordinary state unchanged.

| Key | Meaning, units and timing |
|---|---|
| `start_casino_stake` | Optional casino content with no reference view: positive initial wager in wallet dollars, applied once when the slot-machine interface first initializes, before SPIN is accepted. It selects a wager only and creates no spin, debit, payout or result. The $100 example is not a random-outcome requirement. |
| `start_weapon_sniper` | 0 or 1 for an already owned sniper rifle in weapon slot 3. It is an alternative to the slot-3 shotgun, not a fourth slot. In a sniper start, select the sniper for slot 3 and leave the shotgun alternative absent. |
| `start_item_sniper_ammo` | Nonnegative integer sniper reserve rounds, used by the slot-3 sniper. Reserve ammunition can be loaded by ordinary R reload; it does not fire, damage or complete the scene. |
| `start_item_slot3_ammo` | Nonnegative integer reserve rounds for the owned weapon selected for slot 3, such as the shotgun. Do not add a second reserve pool when a weapon-specific key supplies the same rounds. |
| `start_item_rifle_ammo` | Nonnegative integer rifle reserve rounds for slot 2; ordinary reload and ammunition consumption still apply. |
| `start_player_health` | Finite positive initial player health and maximum capacity, in gameplay hit points. All player damage/death logic uses this coherent state. For example, 20000 is 20000 damageable hit points, not immunity or a health percentage. It does not reset death or heal during combat. |

`start_equipped_weapon_slot` is 0 for holstered or 1–3 for a coherently equipped owned weapon before input. `start_weapon_controls_enabled` is a 0/1 initial availability flag for ordinary weapon controls; it cannot supply equip-key input, a shot or damage. In a weapon-key activity, start unequipped and use keys 1, 2 and 3 in that order.

## Merchandise and customer-service starting state

Apply the following numeric values once after saved game state and shop inventory have finished restoring, when the shop's actors exist, before accepting player input. In the city these follow the existing wallet/ownership initialization; complete any delayed inventory restoration before applying these values. Initialize a coherent physical inventory and carried-crate state before applying the player's existing position override. Do not reapply the values when a customer takes stock or a later payment occurs. Missing keys leave the normal initial/restored state unchanged.

| Key | Meaning and units |
|---|---|
| `start_stock_grenade` | Nonnegative integer total of already owned, unsold grenade merchandise. Create ordinary stock crates for the unshelved portion. This initial stock does not charge the wallet, record a purchase or increment sales. |
| `start_carried_grenade` | Nonnegative integer number of these products in a real crate already held by the player, initially with its lid closed. This is a subset of `start_stock_grenade`, not additional merchandise. It prepares carrying only; it neither opens the lid nor transfers a product to a shelf. |
| `start_shelf_grenade` | Nonnegative integer number of the owned products already placed in compatible reachable retail slots. This is a subset of `start_stock_grenade`. Carried plus shelved quantities cannot exceed total owned stock. This does not perform a transfer or sale. |
| `start_cashier_owned` | 1 means the shop already employs a cashier, present at its service position; 0 means it does not. This does not provide a queued customer, payment or sales. |
| `start_daylight` | 1 initializes daytime availability of the open/closed sign; 0 initializes nighttime availability. Use consistently with the existing `start_time` clock value. It does not open the shop. |
| `start_customer_spawn_x`, `start_customer_spawn_y`, `start_customer_spawn_z`, `start_customer_spawn_yaw` | Coordinates in Unreal world units and facing in degrees for the ordinary customer approach spawn point. All x/y/z must be present; yaw is optional. Apply before the shop schedules its first customer. This changes the starting approach point only: it does not create or move a customer pawn, choose merchandise, begin checkout or grant payment. |

The shelving chapter may begin at (29306, 35000, 100), yaw −90°, with an owned shop at 11:00, $99,000, ten owned unshelved grenade products and the closed ten-product crate held. The service chapter may begin at (29127, 36100, 100), yaw 90°, with the same stock and one product already shelved, an already hired cashier and the shop closed. For the customer approach use (29127, 36700, 100), yaw −90°, on walkable ground outside the entrance. These are additions to the existing shop locations. Walkable approaches connect the spawn point, entrance, retail slots and checkout.

A chapter's supplied prerequisites never perform the chapter's action: initial carried stock earns no pickup, initial shelved stock earns no shelving, and neither starts a sale. A service chapter starts without a customer purchase, with its initial sales counter at zero and wallet unchanged until actual customer payment.
