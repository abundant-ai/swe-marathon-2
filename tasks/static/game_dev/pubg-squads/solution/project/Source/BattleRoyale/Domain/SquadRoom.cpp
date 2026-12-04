#include "SquadRoom.h"

#include <array>
#include <cmath>

namespace Dinner
{
int SquadRoom::SeatedIn(int Squad) const
{
    int Count = 0;
    for (const auto &Entry : Connected)
        if (Entry.second.Squad == Squad)
            ++Count;
    return Count;
}

int SquadRoom::FreeSquad() const
{
    for (int Squad = 0; Squad < SquadCount; ++Squad)
        if (SeatedIn(Squad) < SquadSize)
            return Squad;
    return -1;
}

void SquadRoom::CancelCountdown()
{
    if (State == Phase::Countdown)
        State = Phase::Lobby;
    CountdownEnds = 0.0;
}

Admission SquadRoom::Join(const PlayerId &Id)
{
    if (Connected.count(Id))
        return Admission::AlreadyConnected;
    if (Connected.size() >= Capacity)
        return Admission::RoomFull;
    if (State == Phase::Playing || State == Phase::Result)
    {
        Connected.emplace(Id, Member{});
        return Admission::Waiting;
    }
    const int Squad = FreeSquad();
    Connected.emplace(Id, Member{Squad, false, false});
    CancelCountdown();
    return Admission::Seated;
}

bool SquadRoom::PickSquad(const PlayerId &Id, int Squad)
{
    const auto It = Connected.find(Id);
    if (It == Connected.end() || Squad < 0 || Squad >= SquadCount)
        return false;
    if (State != Phase::Lobby && State != Phase::Countdown)
        return false;
    if (It->second.Squad == Squad)
        return true;
    if (SeatedIn(Squad) >= SquadSize)
        return false;
    It->second.Squad = Squad;
    It->second.Ready = false;
    CancelCountdown();
    return true;
}

bool SquadRoom::SetReady(const PlayerId &Id, bool Ready)
{
    const auto It = Connected.find(Id);
    if (It == Connected.end() || It->second.Squad < 0)
        return false;
    if (State != Phase::Lobby && State != Phase::Countdown)
        return false;
    if (!Ready)
        CancelCountdown();
    It->second.Ready = Ready;
    return true;
}

void SquadRoom::Disconnect(const PlayerId &Id)
{
    if (!Connected.erase(Id))
        return;
    if (State == Phase::Countdown)
        CancelCountdown();
}

bool SquadRoom::AllReady() const
{
    if (Connected.size() < 2 * SquadSize || Connected.size() > Capacity)
        return false;
    std::array<int, SquadCount> Seats{};
    for (const auto &Entry : Connected)
    {
        const Member &Player = Entry.second;
        if (!Player.Ready || Player.Squad < 0 || Player.Squad >= SquadCount)
            return false;
        ++Seats[Player.Squad];
    }
    for (const int Count : Seats)
        if (Count != 0 && Count != SquadSize)
            return false;
    return true;
}

void SquadRoom::Update(double Now)
{
    if (!std::isfinite(Now) || (State != Phase::Lobby && State != Phase::Countdown))
        return;
    if (!AllReady())
    {
        CancelCountdown();
        return;
    }
    if (State == Phase::Lobby)
    {
        State = Phase::Countdown;
        CountdownEnds = Now + 5.0;
        return;
    }
    if (Now < CountdownEnds)
        return;
    State = Phase::Playing;
    RoundStarted = Now;
    ++RoundNumber;
    RoundRoster.clear();
    for (auto &Entry : Connected)
    {
        Entry.second.Alive = true;
        RoundRoster.emplace(Entry.first, Entry.second.Squad);
    }
}

void SquadRoom::SettleEliminations(const std::set<PlayerId> &Eliminated)
{
    if (State != Phase::Playing)
        return;
    std::set<int> LivingSquads;
    for (auto &Entry : Connected)
    {
        if (Eliminated.count(Entry.first))
            Entry.second.Alive = false;
        if (Entry.second.Alive)
            LivingSquads.insert(Entry.second.Squad);
    }
    if (LivingSquads.size() > 1)
        return;
    Winner = LivingSquads.empty() ? std::nullopt : std::optional<int>(*LivingSquads.begin());
    State = Phase::Result;
}

bool SquadRoom::NextRound()
{
    if (State != Phase::Result)
        return false;
    State = Phase::Lobby;
    Winner.reset();
    RoundRoster.clear();
    CountdownEnds = RoundStarted = 0.0;
    for (auto &Entry : Connected)
    {
        Member &Player = Entry.second;
        Player.Ready = Player.Alive = false;
        if (Player.Squad < 0)
            Player.Squad = FreeSquad();
    }
    return true;
}
} // namespace Dinner
