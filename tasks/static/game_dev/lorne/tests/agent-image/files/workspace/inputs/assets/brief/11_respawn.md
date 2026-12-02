Player death and revival

Invaders attack the heroine when she is within melee range. Hostile attacks reduce the heroine's actual health. At zero health she falls into her death animation or ragdoll. When the Power Core is still alive, she automatically returns within 18 m (1800 cm) of it and revives with positive health after the death sequence (about 13 seconds in the original). Ordinary walking is usable again after revival. This is distinct from destruction of the Power Core, which ends the attempt.

Continue reporting `health` throughout death and revival, including zero or negative health. Keep `Base` on the living completed Power Core, report its actual `core_durability`, and remove the actor normally when it is destroyed. Enemy attacks use their actual damage source so native player damage observations identify an `Enemy` attacker. Heroine death and revival must be enacted by the character and camera, rather than implemented only as changed counters.
