// Round membership, readiness, and settlement on the authoritative game host.
#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string>

namespace Dinner
{
using PlayerId = std::string;
constexpr int SquadSize = 4;
constexpr int SquadCount = 10;
constexpr int Capacity = SquadCount * SquadSize;

enum class Phase
{
    Lobby,
    Countdown,
    Playing,
    Result
};
enum class Admission
{
    Seated,
    Waiting,
    RoomFull,
    AlreadyConnected
};

struct Member
{
    int Squad = -1;
    bool Ready = false;
    bool Alive = false;
};

class SquadRoom
{
  public:
    /** Admit one independent connection. A midround arrival waits until the next lobby. */
    Admission Join(const PlayerId &Id);
    /** Move a connected player to a free seat before play. A move clears ready state. */
    bool PickSquad(const PlayerId &Id, int Squad);
    /** Change one seated player's ready state during the lobby or countdown. */
    bool SetReady(const PlayerId &Id, bool Ready);
    /** Release a connection's room seat. Active matches retain its original roster for results. */
    void Disconnect(const PlayerId &Id);
    /** Advance the host clock. A cancelled countdown must run a fresh five seconds. */
    void Update(double Now);
    /** Apply all eliminations from the same game update together. This also settles disconnects. */
    void SettleEliminations(const std::set<PlayerId> &Eliminated);
    /** Open a new lobby from the settled result, retaining connected players and resetting ready state.
     */
    bool NextRound();
    /** Return how many current connections have selected the given squad. */
    int SeatedIn(int Squad) const;
    /** Return whether two to ten occupied squads have four ready players apiece. */
    bool AllReady() const;

    Phase State = Phase::Lobby;
    std::map<PlayerId, Member> Connected;
    std::map<PlayerId, int> RoundRoster;
    std::optional<int> Winner;
    double CountdownEnds = 0.0;
    double RoundStarted = 0.0;
    std::uint64_t RoundNumber = 0;

  private:
    /** Choose the earliest available four-person squad for a newly seated player. */
    int FreeSquad() const;
    /** Cancel a countdown after a seat or ready change. The next update may start a new one. */
    void CancelCountdown();
};
} // namespace Dinner
