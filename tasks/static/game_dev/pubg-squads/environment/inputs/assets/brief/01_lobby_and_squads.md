# 1. Lobby and squads

From the main menu, let players host a room or join by address. Show who has connected, the four seats in each squad, and who is ready. Friends can pick the same squad before the round. A full squad stays full if two people try to claim its last seat at once. Changing squads clears that player’s ready state.

Start a five-second countdown once at least two squads are occupied, every occupied squad has four people, and everyone is ready. If someone leaves or changes their mind during the countdown, go back to the lobby and show which seat or ready signal is missing. A room with eight ready players can start. A room with 40 players must turn the next connection away with a clear room-full message.

Lock squad membership when play begins. A player arriving during a round waits for the next one. On the HUD, show the names and living status of the other three squadmates. Everyone sees the same remaining player and squad counts. Use a server-owned match state so actions on one client cannot assign someone else a seat, input, or inventory.

A disconnect during play removes that player from the round. Their possessions become available at their last valid position and their squadmates keep playing. Someone who reconnects waits in the lobby. Keep the round running for the other clients when an ordinary player disconnects. If the server itself closes, give the remaining players a clear route back to the main menu.
