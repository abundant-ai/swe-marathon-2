# 1. Rooms and squads

The game boots to a main menu with the title **HOLDOUT** and three choices: **HOST ROOM**, **JOIN ROOM** with an address field, and **QUIT**. Hosting opens a room on the arena map with the host as its first player. Joining connects to a host by address. A failed connection returns to the main menu with a message that says why. The [network contract](contract/network.md) gives the command-line form of both.

## The room

A room shows ten squad cards, **SQUAD 01** to **SQUAD 10**, each with four seats, and the name of every connected player. A player picks a squad by clicking its card or pressing its number key, and takes the first free seat in it. Friends pick the same squad. If two people claim a squad's last seat at once, one gets it and the other stays unseated and is told the squad is full. Changing squad clears that player's ready state.

A seated player presses **READY** or Enter. The button then reads **CANCEL READY**. Each seat shows whether its player is ready.

The room holds 40 connected players, including anyone waiting for the next round. The next connection is turned away with **ROOM FULL (40 PLAYERS)** and the players already inside keep their seats.

## Starting

The countdown starts when at least two squads are occupied, every occupied squad has four seated players, and everyone seated is ready. The room shows **STARTING IN 5** and counts down to zero. If someone leaves, changes squad or cancels ready during the countdown, it stops and the room shows which seat or ready signal is missing. Eight ready players can start a round. So can 40.

Squad membership locks when play begins. A player who connects during a round waits in the room for the next one and never replaces someone in the round under way.

## Authority

The host owns the match. One client's actions cannot give another player a seat, an input or an item. If a client predicts something the host then rejects, the client ends up with what the host decided.

## Leaving and rejoining

A player who disconnects during play is out of that round. What they carried stays where they were, as it would after an elimination, and their squad plays on. If they reconnect they wait in the room. The round continues for everyone else. If the host itself closes, each remaining client returns to the main menu with a message.
