# What each player can see

| View | Information available during a round |
| --- | --- |
| My HUD | My health, two weapon slots, selected weapon and fire mode, loaded and reserve counts, squad roster, living player and squad counts, and the zone timer. |
| My map | Named landmarks, my position, my living squadmates, the current blue edge, and the next white circle. |
| Another player nearby | Their position, stance, held weapon, visible actions, and vehicle occupancy as seen from my location. An opponent behind opaque cover stays hidden. |
| A body or loose item | An interaction prompt in reach. Opening the list shows its current contents. Only players in reach can act on that list. |
| Result or waiting lobby | The settled winning squad and its roster, or a draw. A member who left active play earlier can read the result when the match ends. |

Keep other players’ private inventories out of the playing HUD. A squad marker can identify a teammate behind a building. It must not disclose an opponent on the other side. If an enemy takes the SCAR out of a bag, the SCAR disappears from the bag for everyone looking, but its new owner’s reserve count stays private.

World state must agree across connected clients. If a local animation or pickup prediction gets ahead of the server, reconcile it. A rejected action leaves the player with the inventory, health, or seat the server actually assigned.
