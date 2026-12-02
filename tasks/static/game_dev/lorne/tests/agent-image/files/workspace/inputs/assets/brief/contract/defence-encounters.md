The existing native-observation contract applies to real actors, projectiles, contacts and damage. The defence/encounter additions use these semantic roles:

| Role | Meaning |
|---|---|
| WatchTower, SpikeTrap, WoodWall | Visible completed defences of these types; previews do not carry the completed role |
| DefenceProjectile | A projectile fired by a completed tower |
| RangedEnemy, MageEnemy | Ranged bandit / undead frost-mage combat roles |
| EnemyProjectile | An enemy-fired arrow |
| Stumpling, Plantling, Bear, ExplodingEnt, IronWoodStumpling, Boar, ForestGuardian | The corresponding visible enemy types; Invader identifies members of an invasion |
| SiegeExpert | Home's invasion-dialogue NPC |

Base, Building, Enemy, Invader and Arty retain their existing meanings. Report completed states tower_built, spike_built, wall_built, building_mode, placement_valid and inventory_weight. Each Wood unit contributes 4.2 to inventory_weight; consuming Wood removes that weight. The existing wave_number/wave_active and player health reports apply.

When a Frost Mage is present, report its actual mage_mana (current mana) and mage_casting (0/1). Emit mage_cast_started for a real 0→1 casting transition and mage_mana_spent when its mana decreases. Existing player_damaged describes an actual player HP decrease. These observations do not activate abilities or apply damage.

Use the declared start_items map for declared Wood preparation, alongside existing Home start site/yaw and wave_seconds. Setup must finish before play. No invader HP, earned damage, kills, material debit, construction completion, wave clearance or attack event is supplied by these scenario values. A survival scenario may declare prebuilt support and gear; the measured waves still spawn and clear through play.

Invader is a live combat role: remove it when the invader dies, or let normal actor destruction remove it during corpse cleanup. Native role-loss observations accept either route. No APawn inheritance is required for enemy actors. The Power Core must remain a live Base actor with positive durability at a wave-clear milestone.


Home has an open core approach site at (8230, 35035, -3855 cm), adjoining the safe construction area. It is accessible on foot.


The Wood Wall menu entry exposes the title `Wood Wall`; its selected construction prompt reads `Build Wood Wall`. The menu header is `Building Menu`.
