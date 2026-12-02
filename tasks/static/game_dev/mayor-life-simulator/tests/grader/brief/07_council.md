# Council proposal and vote

Inside the council map `/Game/OperaHouse/Maps/Meclis`, show the factory proposal menu, including **FLOUR AND BREAD**. Selecting it starts the council speech and a visible 15-second countdown. Show the vote totals when it ends.

When the necessary institutions have not been opened, the flour-and-bread proposal is rejected. Display: **Your request to open the flour and bread factory was rejected because you did not open the necessary institutions.** The rejected proposal does not charge the wallet or open the factory. Do not award factory income for a rejection.

The view shows **You can press E to exit.** Pressing E returns to `/Game/CityStreets/Maps/CityStreets3`.

An isolated council start may open Meclis directly, with `start_money` set and the institutions unopened. This page describes the rejection branch. The approval branch and factory activation are described in `08_campaign_and_subsystems.md`; see `00_overview.md` for the current scope. Supporting institutions can be supplied as declared prerequisites. Factory income requires a separate operating contract and is not implied by approval.

See the original [vote countdown](reference/keyframes/54_council_vote.png) and [rejected proposal](reference/keyframes/55_council_rejected.png). The displayed vote totals can vary; the required result here is the prerequisite rejection.

## Council labels

The factory menu heading is **FACTORIES**, and the proposal button is **FLOUR AND BREAD**. Selecting it displays **Dear council members, greetings to you, today we will vote on the opening of the Flour and Bread factory.** The countdown shows the remaining seconds from 15 down to 0.

A successful vote displays **Since you have met all the conditions, it has been decided by majority vote to open the factory.** The prerequisite rejection displays **Your request to open the flour and bread factory was rejected because you did not open the necessary institutions.** The exit prompt is **You can press E to exit.**
