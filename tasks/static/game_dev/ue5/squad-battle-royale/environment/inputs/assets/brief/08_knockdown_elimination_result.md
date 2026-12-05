# 8. Knock-down, elimination and result

## Knocked down

A player whose health reaches zero while a squadmate is still on their feet is knocked down, not eliminated. They drop to the ground, show **KNOCKED** and can only crawl. They cannot fire, reload, use items, loot or enter a vehicle. They have 30 seconds. If nobody revives them in that time, or they take 30 more damage while down, they are eliminated.

A player with no squadmate on their feet is eliminated at zero health. If the last squad member standing goes down, every knocked-down member of that squad is eliminated with them.

## Revive

A squadmate on foot within 2.0 metres holds **F** for 6 seconds. Both players see **REVIVING** with its progress. Letting go, moving more than half a metre, taking damage or the downed player crawling out of reach cancels it, and the next attempt starts from zero. The 30-second clock does not run during a revive. A revived player stands up with 30 health and can be knocked down and revived again.

## Eliminated

Elimination ends that player's part in the round. Their character falls as a body with weight, by a death animation or a ragdoll, and stays where it fell as a searchable body for the rest of the round. It never simply vanishes or freezes upright.

The body holds exactly what the player had: both guns with their loaded rounds, scopes and fire-mode settings, the ammunition reserves in their exact quantities, the helmet and vest at their levels, and the first-aid kits. Any living player on foot within the 2.0-metre reach of [chapter 4](04_loot_and_equipment.md) can open it and take items one at a time until it is empty. Two players can search the same body. If both choose its last item, one gets it and both lists update. Stepping out of reach closes the list.

## Watching

An eliminated player whose squad is still alive watches a living squadmate from that squadmate's camera, with the squadmate's name shown, and can switch squadmate with the left and right mouse buttons. When the squad is gone they see **ELIMINATED** with the squad's place, for example **SQUAD 04 PLACED 7 OF 10**, and a **RETURN TO ROOM** button.

## Result

After every update, the host counts the squads with a living member. A knocked-down player counts as living until eliminated. When one squad remains, the round ends and that squad wins, once. If the last squads lose their final members in the same update, the round is a draw.

Every client then shows the result: **WINNER SQUAD 03** with the names of all four members, including those eliminated earlier, or **DRAW**. Nobody takes damage or picks anything up after the result. **RETURN TO ROOM** takes each player back to the room, where the result stays readable until the next round starts.

## Another round

Everyone still connected can sit, change squad and ready up again without restarting their client. A new round starts with full health, empty hands, the map's original loot, no bodies or dropped items, the vehicles at their parking spots and the zone at its opening circle.
