# Mayor progression: capital, gun shop, computer and password note

This page extends the earlier missions section. The earlier sentence limiting the scope to missions 1–5 is superseded by this progression extension. Keep the fresh, unmodified opening sequence and all earlier systems working.

## Missions 6–9

| Mission | Player action and original behavior |
|---|---|
|6 — Build Your Capital | The mission panel says to save $5,000 as a taxi driver. In the original the completion gate actually checks wallet ≥ $2,500. Preserve that original behavior: once mission6 is active and the wallet reaches 2500, the next mission starts after a short delay. A mission does not itself award money. |
|7 — Gun-shop property | At the existing real-estate sign, open the purchase prompt with E and confirm Yes. With enough money, the property costs $5,000: wallet decreases 5000, ownership becomes true, the shop barrier is removed and the interior is accessible. The original may display mission 8 before confirmation; that display alone does not mean the property was purchased. |
|8 — Explore the Systems | Inside the owned gun shop, approach the computer and press E. It enters the computer interaction/desktop, and mission 9 starts. Pressing E again can leave the interaction. The focused computer desktop should be visible and readable. The business interactions are described in `08_campaign_and_subsystems.md`. |
|9 — Gain Access to the Dark Web | Find the password note inside the gun shop and press E. It opens the note, showing the password, and mission 10 becomes active. The visible task also mentions logging in and buying a weapon; the applicable later actions are described in `08_campaign_and_subsystems.md`. The required note is an actual readable view, not just a mission-number change. |

The original game has 14 main mayor missions. This page describes progression through the readable note in mission 9; continue with the later chapters and city activities described in `08_campaign_and_subsystems.md`. The current scope is stated in `00_overview.md`.

## Saving progression

Progress belongs to the game's autosave, together with money and ownership. Autosave runs periodically (about 5 s in the city), so after a mission changes allow the next save to finish before leaving. A subsequent load restores the progress actually written, not an unsaved final mission display. Opening the password note and allowing a later autosave restores mission 10 on the next process; exiting before that save can restore mission 9 instead.

## Reference views

The original [password note](reference/keyframes/51_darkweb_password_note.png) shows the readable interface after the real interaction.

The original [focused gun-shop desktop](reference/keyframes/52_gunshop_computer_desktop.png) shows the view after using E on the computer.

The owned gun shop has a usable computer desktop and a readable password note. These original screens show the computer approach, focused desktop and note presentation.

![Gun-shop computer approach](reference/keyframes/progression_m7_shop_access.jpg)

![Focused gun-shop desktop](reference/keyframes/progression_m8_native_desktop.jpg)

![Readable gun-shop password note](reference/keyframes/progression_m9_password_note.jpg)

## Progression labels

The mission titles are **Build Your Capital** (6), **Purchase the Gun Store** (7), **Explore the Systems** (8), **Gain Access to the Dark Web** (9) and **Liberate the City** (10). The gun-shop purchase prompt is **Do you want to buy the gun shop?**, with **Yes** and **No**. The wallet displays dollars: for example, a declared wallet of 10000 shows $10,000, and purchasing the $5,000 property leaves $5,000. Ordinary dollar/decimal formatting may follow the HUD style.
