# Hosting and joining

A room lives on one player's machine. That player's game is the host and also plays. Everyone else connects to it over UDP, port 7777 unless another is given. No account or online service is involved.

Besides the main menu, a room can be hosted and joined straight from the command line with Unreal's own arguments. This is how several clients are started on one machine.

| To | Start the game with |
| --- | --- |
| Open the main menu | no map or address |
| Host a room | `/Game/Maps/Arena?listen?PlayerName=<name>` and optionally `-port=<port>` |
| Join a room | `<address>:<port>?PlayerName=<name>` |

Hosting this way opens the room on the arena map with the host inside it, unseated. Joining this way goes straight into the room, unseated. `PlayerName` is an option the game reads itself from the travel address; Unreal's own `Name` option is overwritten by the machine's user name and cannot be used for this. It is the player's name in the room, up to 16 characters, and a name already in use gets a number added. Without it the game picks a name.

The game must run correctly when started with `-nullrhi`, which turns rendering off, both as host and as a joining client. Such a process draws nothing but plays the same game: it takes a seat, readies up, moves, fires and is seen by the others like any other player.

Each client keeps its own settings. Several clients on one machine do not share or overwrite each other's files.
