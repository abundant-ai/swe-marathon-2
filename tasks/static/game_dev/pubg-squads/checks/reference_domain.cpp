// Exercise the actual reference rules outside Unreal so failures can be diagnosed before cooking.
#include "../solution/project/Source/BattleRoyale/Domain/BlueZone.h"
#include "../solution/project/Source/BattleRoyale/Domain/Compass.h"
#include "../solution/project/Source/BattleRoyale/Domain/Loot.h"
#include "../solution/project/Source/BattleRoyale/Domain/Locomotion.h"
#include "../solution/project/Source/BattleRoyale/Domain/SquadRoom.h"

#include "../solution/project/Source/BattleRoyale/Domain/Flight.h"
#include <cassert>
#include <cmath>
#include <string>

using namespace Dinner;

/** Run a complete full-room admission, two rounds, a contested pickup and all wall phases. */
int main()
{
    assert(CompassBearing(-90.) == 0. && CompassBearing(0.) == 90.);
    assert(CompassBearing(90.) == 180. && CompassBearing(180.) == 270.);
    assert(CompassBearing(-810.5) == 359.5 && CompassBearing(630.5) == .5);
    assert(FlightPosition(3., 5., 0., 2.) == 13.);
    assert(FlightPosition(3., 0., -2., 0.) == 3.);
    assert(FlightPosition(3., 0., -2., 1.) == 2.);
    assert(FlightPosition(3., 0., -2., 2.) == -1.);
    assert(FlightPosition(2., 6., -2., 3.) == FlightPosition(FlightPosition(2., 6., -2., 1.), 4., -2., 2.));

    // A delayed initial packet must still draw its first streak from the model tip.
    const auto Opening = SampleStreak(.09, 0., .008);
    assert(Opening.Tail == 0. && Opening.Head == .008);
    const auto Immediate = SampleStreak(.003, 0., .008);
    assert(Immediate.Tail == 0. && Immediate.Head == .003);
    for (const int FramesPerSecond : {15, 30, 60, 120})
    {
        double LastHead = Opening.Head;
        for (int Frame = 1; Frame <= FramesPerSecond; ++Frame)
        {
            const double Elapsed = double(Frame) / FramesPerSecond;
            const double Age = .09 + Elapsed;
            const auto Streak = SampleStreak(Age, Elapsed, .008);
            assert(Streak.Head >= LastHead && Streak.Head <= Age);
            assert(Streak.Tail >= 0. && Streak.Tail < Streak.Head);
            if (Elapsed >= .075) assert(std::abs(Streak.Head - Age) < 1.e-9);
            LastHead = Streak.Head;
        }
    }
    Inventory Equipped;
    for (const Item Rifle : {Item::AK47, Item::M16, Item::SCAR})
    {
        Inventory Carrier, Other;
        Carrier.Weapons[0] = Stack{Rifle, 11};
        Carrier.Weapons[1] = Stack{Item::RPG, 1};
        assert(!RepeatsWhileHeld(Carrier) && ToggleFireMode(Carrier) && RepeatsWhileHeld(Carrier));
        int LastSight = -1;
        for (const Item Sight : {Item::RedDot, Item::Scope2x, Item::Scope4x})
        {
            LootSource Loose{7, {{Sight, 1}}};
            Carrier.Active = 1;
            assert(!ToggleFireMode(Carrier) && !RepeatsWhileHeld(Carrier));
            assert(Take(Carrier, Loose, 7, 0, {}) == TakeResult::NeedsRifle);
            assert(Loose.Stacks.size() == 1 && Loose.Revision == 7);
            assert(Take(Other, Loose, 7, 0, {}) == TakeResult::NeedsRifle);
            Carrier.Active = 0;
            assert(Take(Carrier, Loose, 7, 0, {}) == TakeResult::Taken);
            assert(Take(Other, Loose, 7, 0, {}) == TakeResult::Missing);
            if (LastSight >= 0)
                assert(Loose.Stacks.size() == 1 && static_cast<int>(Loose.Stacks[0].Kind) == LastSight);
            else
                assert(Loose.Stacks.empty());
            LastSight = static_cast<int>(Sight);
            assert(Carrier.Weapons[0]->Sight == LastSight && Carrier.Weapons[0]->Quantity == 11);
            assert(RepeatsWhileHeld(Carrier) && Carrier.Weapons[1]->Sight == -1);
        }
        LootSource Bag{0, DropAll(Carrier)};
        assert(Take(Other, Bag, 0, 0, {}) == TakeResult::Taken);
        assert(Other.Weapons[0]->Sight == LastSight && RepeatsWhileHeld(Other));
        Other.Weapons[0]->Quantity = 0;
        assert(!RepeatsWhileHeld(Other) && ToggleFireMode(Other) && !Other.Weapons[0]->FullAuto);
    }
    assert(SightPower(-1) == 0 && SightPower(static_cast<int>(Item::RedDot)) == 1 &&
           SightPower(static_cast<int>(Item::Scope2x)) == 2 && SightPower(static_cast<int>(Item::Scope4x)) == 4);
    Equipped.Weapons[0] = Stack{Item::M16, 7};
    for (int Tier = 1; Tier <= 3; ++Tier)
    {
        const auto Head = static_cast<Item>(static_cast<int>(Item::HelmetI) + Tier - 1);
        const auto Chest = static_cast<Item>(static_cast<int>(Item::VestI) + Tier - 1);
        LootSource HeadSource{0, {{Head, 1}}}, ChestSource{0, {{Chest, 1}}};
        assert(Take(Equipped, HeadSource, 0, 0, {}) == TakeResult::Taken);
        assert(Take(Equipped, ChestSource, 0, 0, {}) == TakeResult::Taken);
        assert(Equipped.Helmet == Tier && Equipped.Vest == Tier && Equipped.Weapons[0]->Quantity == 7);
        assert(HeadSource.Stacks.size() == (Tier == 1 ? 0u : 1u));
        if (Tier > 1)
        {
            assert(GearLevel(HeadSource.Stacks[0].Kind) == Tier - 1);
            assert(GearLevel(ChestSource.Stacks[0].Kind) == Tier - 1);
        }
        assert(Take(Equipped, HeadSource, 0, 0, {}) == TakeResult::Missing);
        assert(ProtectedDamage(100, Tier) < ProtectedDamage(100, Tier - 1));
    }
    const auto Fallen = DropAll(Equipped);
    assert(Fallen.size() == 3 && Fallen[1].Kind == Item::HelmetIII && Fallen[2].Kind == Item::VestIII);
    assert(Equipped.Helmet == 0 && Equipped.Vest == 0);
    SquadRoom Room;
    for (int I = 0; I < 40; ++I)
    {
        const auto Id = "player-" + std::to_string(I);
        assert(Room.Join(Id) == Admission::Seated);
        assert(Room.SetReady(Id, true));
    }
    assert(Room.Join("overflow") == Admission::RoomFull);
    Room.Update(0);
    assert(Room.State == Phase::Countdown);
    Room.SetReady("player-1", false);
    Room.Update(5);
    assert(Room.State == Phase::Lobby);
    Room.SetReady("player-1", true);
    Room.Update(6);
    Room.Update(10.99);
    assert(Room.State == Phase::Countdown);
    Room.Update(11);
    assert(Room.State == Phase::Playing && Room.RoundRoster.size() == 40);
    Room.Disconnect("player-0");
    assert(Room.Join("player-0") == Admission::Waiting);
    std::set<PlayerId> Losses;
    for (int I = 1; I < 39; ++I)
        if (I != 3)
            Losses.insert("player-" + std::to_string(I));
    Room.SettleEliminations(Losses);
    assert(Room.State == Phase::Playing);
    Room.SettleEliminations({"player-39"});
    assert(Room.Winner == 0 && Room.RoundRoster["player-0"] == 0);
    assert(Room.NextRound());
    assert(!Room.Winner && !Room.Connected["player-0"].Alive);
    for (const auto &Entry : Room.Connected)
        Room.SetReady(Entry.first, true);
    Room.Update(25);
    Room.Update(30);
    assert(Room.State == Phase::Playing && Room.RoundNumber == 2);
    for (const auto &Entry : Room.Connected)
        Losses.insert(Entry.first);
    Room.SettleEliminations(Losses);
    assert(Room.State == Phase::Result && !Room.Winner);

    // The same running jump must reach the same pose on clients rendering at different rates.
    Locomotion Fast, Slow;
    for (bool Falling : {false, true, false})
    {
        for (int Frame = 0; Frame < 60; ++Frame)
            Fast.Advance(1.0 / 60.0, 560.0, Falling, false);
        for (int Frame = 0; Frame < 20; ++Frame)
            Slow.Advance(1.0 / 20.0, 560.0, Falling, false);
        assert(std::abs(Fast.Stride - Slow.Stride) < 1e-9);
        assert(std::abs(Fast.AirWeight - Slow.AirWeight) < 1e-9);
        assert(std::abs(Fast.LandingWeight - Slow.LandingWeight) < 1e-9);
        assert(Falling ? Fast.AirWeight > .99 : Fast.AirWeight < .01);
    }
    Fast.Advance(.6, 435.0, true, false);
    const double Flight = Fast.Stride;
    Fast.Advance(.1, 435.0, true, false);
    assert(std::abs(Fast.Stride - Flight) < .001);
    Fast.Advance(.016, 435.0, false, false);
    assert(Fast.LandingWeight > .75);
    Fast.Advance(.5, 0., false, false);
    assert(Fast.LandingWeight < .02);
    const double Rest = Fast.Stride;
    Fast.Advance(1.0, 0., false, false);
    assert(Fast.Stride == Rest);
    Fast.Advance(.5, 640., false, true);
    assert(Fast.Stride == Rest);

    Inventory A, B;
    LootSource Source{0, {{Item::Rocket, 1}, {Item::LightBox, 4}, {Item::M16, 3}}};
    assert(Take(A, Source, 0, 0, {}) == TakeResult::Taken);
    assert(Take(B, Source, 0, 0, {}) == TakeResult::Missing);
    assert(A.Reserve[2] == 1 && B.Reserve[1] == 0);
    A.Weapons = {Stack{Item::AK47, 7}, Stack{Item::SCAR, 2}};
    assert(Take(A, Source, 1, 1, {}) == TakeResult::ChooseSlot);
    assert(Take(A, Source, 1, 1, 0) == TakeResult::Taken);
    assert(Source.Stacks[1].Kind == Item::AK47 && Source.Stacks[1].Quantity == 7);
    assert(Take(A, Source, 2, 0, {}) == TakeResult::Taken);
    assert(FinishReload(A, 25) == 4 && A.Reserve[1] == 0 && A.Weapons[0]->Quantity == 7);
    const auto Body = DropAll(A);
    assert(Body.size() == 3 && !A.Weapons[0] && A.Reserve[2] == 0);
    assert(CanReach({0, 0, 0}, {120, 0, 160}, true, true));
    assert(!CanReach({0, 0, 0}, {120, 0, 160.01}, true, true));
    assert(!CanReach({0, 0, 0}, {0, 0, 0}, true, false));

    constexpr double Radii[] = {400, 300, 205, 120, 50, 0};
    constexpr int Starts[] = {0, 90, 165, 225, 270};
    constexpr int Moves[] = {60, 140, 205, 255, 290};
    constexpr int Ends[] = {90, 165, 225, 270, 300};
    constexpr int Rates[] = {1, 2, 4, 8, 12};
    double PreviousFastEdge = 0.;
    for (int Phase = 0; Phase < 5; ++Phase)
    {
        const auto Hold = WallAt(Starts[Phase]);
        const auto Mid = WallAt((Moves[Phase] + Ends[Phase]) * 0.5);
        assert(!Hold.Closing && Hold.Current.Radius == Radii[Phase]);
        assert(Hold.Phase == Phase + 1 && Hold.SecondsLeft == Moves[Phase] - Starts[Phase]);
        assert(WallAt(Moves[Phase]).Closing && !WallAt(Moves[Phase] - .01).Closing);
        assert(Mid.Closing && Mid.Current.Radius == (Radii[Phase] + Radii[Phase + 1]) * 0.5);
        const double Duration = Ends[Phase] - Moves[Phase];
        const double Speed = (Hold.Current.Radius - Hold.Destination.Radius) / Duration;
        const double Drift = std::hypot(Hold.Current.X - Hold.Destination.X,
                                        Hold.Current.Y - Hold.Destination.Y) / Duration;
        assert(Speed - Drift > PreviousFastEdge);
        PreviousFastEdge = Speed + Drift;
        assert(Mid.Damage == Rates[Phase]);
        assert(!IsExposed(Mid, Mid.Current.X + Mid.Current.Radius, Mid.Current.Y));
    }
    const auto Closed = WallAt(300);
    assert(Closed.Closed && Closed.Damage == 12 &&
           IsExposed(Closed, Closed.Current.X, Closed.Current.Y));
}
