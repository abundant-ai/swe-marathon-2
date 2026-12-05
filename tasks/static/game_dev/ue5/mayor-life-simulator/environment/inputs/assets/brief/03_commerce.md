# 3. Commerce: owning the gun shop

Every rule below is what the original game does. Sites: contract/locations.md; scenario overrides: contract/scenario.md.

## The gun-shop property (real-estate sign)
- A real-estate sign stands just north of spawn (contract/locations.md): a board titled **SHOP** with a photo, **Price: 5000$**,
  **Size: 210m²**, **Type: Gun Shop** and **BUY**. Walk up to it (within ~2 m) and press **E**.
- If the property is not owned yet, a dialog asks **Do you want to buy the gun shop?** with **Yes** and **No** (mouse cursor shown).
  - **Yes** and **No** are on-screen text buttons labelled exactly so, clicked with the left mouse button.
  - **Yes** with at least 5000: the wallet drops by **exactly 5000**, the property is owned (`shop_owned` = 1) and the dialog closes.
  - **Yes** with less than 5000: nothing is bought, the wallet is unchanged (`shop_owned` stays 0).
  - **No** closes the dialog.
- Once owned, pressing E at the sign does nothing more.

## The gun shop "Mayorica"
- The gun shop is a fenced block in the north-east of the city (contract/locations.md). **Until the property is owned, an invisible wall
  at x ≈ 27,900 (running y 32,200 → 43,700) blocks the whole block**: the player cannot walk east past it. As soon as the property is
  owned the wall (and the "for sale" board next to the shop) disappears and the shop can be walked into. The wall is a real blocking
  collision for characters (Pawn collision channel) while the property is for sale, and it is gone in the same play session as soon as
  the purchase completes (no reload needed).
- Inside: a glass front door with an **OPEN / CLOSED** sign (shows CLOSED on a new game; report `shop_open` = 0 while closed), gun
  display counters and wall racks, a checkout desk with a POS keypad, and a back room with a computer desk and the delivery spot.
