#include "Loot.h"

#include <algorithm>
#include <cmath>
#include <limits>

namespace Dinner
{
bool IsWeapon(Item Kind)
{
    return IsRifle(Kind) || Kind == Item::RPG;
}

bool IsRifle(Item Kind)
{
    return Kind == Item::AK47 || Kind == Item::M16 || Kind == Item::SCAR;
}

int SightPower(int Kind)
{
    switch (Kind)
    {
    case static_cast<int>(Item::RedDot): return 1;
    case static_cast<int>(Item::Scope2x): return 2;
    case static_cast<int>(Item::Scope4x): return 4;
    default: return 0;
    }
}

int ReserveType(Item Kind)
{
    switch (Kind)
    {
    case Item::AK47:
    case Item::HeavyBox:
        return 0;
    case Item::M16:
    case Item::SCAR:
    case Item::LightBox:
        return 1;
    case Item::RPG:
    case Item::Rocket:
        return 2;
    default:
        return -1;
    }
}

int GearLevel(Item Kind)
{
    const int Offset = static_cast<int>(Kind) - static_cast<int>(Item::HelmetI);
    return Offset >= 0 && Offset < 6 ? 1 + Offset % 3 : 0;
}

bool ToggleFireMode(Inventory &Player)
{
    auto &Gun = Player.Weapons[Player.Active];
    if (!Gun || !IsRifle(Gun->Kind))
        return false;
    Gun->FullAuto = !Gun->FullAuto;
    return true;
}

bool RepeatsWhileHeld(const Inventory &Player)
{
    const auto &Gun = Player.Weapons[Player.Active];
    return Gun && IsRifle(Gun->Kind) && Gun->FullAuto && Gun->Quantity > 0;
}

int ProtectedDamage(int BaseDamage, int Level)
{
    const int Percent = 100 - 15 * std::clamp(Level, 0, 3);
    return static_cast<int>((static_cast<long long>(std::max(0, BaseDamage)) * Percent + 99) / 100);
}

TakeResult Take(Inventory &Player, LootSource &Source, std::uint64_t SeenRevision, int Index,
                std::optional<int> Replace)
{
    if (SeenRevision != Source.Revision || Index < 0 ||
        static_cast<std::size_t>(Index) >= Source.Stacks.size())
        return TakeResult::Missing;
    const Stack Offered = Source.Stacks[Index];
    const int Sight = static_cast<int>(Offered.Kind);
    if (Offered.Quantity < 0 || (!GearLevel(Offered.Kind) && !SightPower(Sight) && ReserveType(Offered.Kind) < 0))
        return TakeResult::Missing;
    if (IsWeapon(Offered.Kind))
    {
        const auto Empty = std::find_if(Player.Weapons.begin(), Player.Weapons.end(),
                                        [](const std::optional<Stack> &Slot) -> bool { return !Slot; });
        if (Empty != Player.Weapons.end())
            *Empty = Offered;
        else
        {
            if (!Replace)
                return TakeResult::ChooseSlot;
            if (*Replace < 0 || *Replace >= 2)
                return TakeResult::InvalidSlot;
            Source.Stacks[Index] = *Player.Weapons[*Replace];
            Player.Weapons[*Replace] = Offered;
            ++Source.Revision;
            return TakeResult::Taken;
        }
    }
    else if (SightPower(Sight))
    {
        if (Offered.Quantity != 1)
            return TakeResult::Missing;
        auto &Gun = Player.Weapons[Player.Active];
        if (!Gun || !IsRifle(Gun->Kind))
            return TakeResult::NeedsRifle;
        const int Previous = Gun->Sight;
        Gun->Sight = Sight;
        if (SightPower(Previous))
        {
            Source.Stacks[Index] = {static_cast<Item>(Previous), 1};
            ++Source.Revision;
            return TakeResult::Taken;
        }
    }
    else if (const int Level = GearLevel(Offered.Kind))
    {
        if (Offered.Quantity != 1)
            return TakeResult::Missing;
        const bool Helmet = Offered.Kind <= Item::HelmetIII;
        int &Worn = Helmet ? Player.Helmet : Player.Vest;
        if (Worn)
        {
            const auto First = Helmet ? Item::HelmetI : Item::VestI;
            Source.Stacks[Index] = {static_cast<Item>(static_cast<int>(First) + Worn - 1), 1};
            Worn = Level;
            ++Source.Revision;
            return TakeResult::Taken;
        }
        Worn = Level;
    }
    else
    {
        int &Reserve = Player.Reserve[ReserveType(Offered.Kind)];
        if (Offered.Quantity == 0 || Offered.Quantity > std::numeric_limits<int>::max() - Reserve)
            return TakeResult::Missing;
        Reserve += Offered.Quantity;
    }
    Source.Stacks.erase(Source.Stacks.begin() + Index);
    ++Source.Revision;
    return TakeResult::Taken;
}

std::vector<Stack> DropAll(Inventory &Player)
{
    std::vector<Stack> Body;
    for (const auto &Weapon : Player.Weapons)
        if (Weapon)
            Body.push_back(*Weapon);
    constexpr Item Types[] = {Item::HeavyBox, Item::LightBox, Item::Rocket};
    for (int Index = 0; Index < 3; ++Index)
        if (Player.Reserve[Index] > 0)
            Body.push_back({Types[Index], Player.Reserve[Index]});
    if (Player.Helmet)
        Body.push_back({static_cast<Item>(static_cast<int>(Item::HelmetI) + Player.Helmet - 1), 1});
    if (Player.Vest)
        Body.push_back({static_cast<Item>(static_cast<int>(Item::VestI) + Player.Vest - 1), 1});
    Player = Inventory{};
    return Body;
}

int FinishReload(Inventory &Player, int Capacity)
{
    if (Player.Active < 0 || Player.Active >= 2 || !Player.Weapons[Player.Active])
        return 0;
    Stack &Selected = *Player.Weapons[Player.Active];
    if (!IsWeapon(Selected.Kind) || Capacity <= Selected.Quantity)
        return 0;
    int &Reserve = Player.Reserve[ReserveType(Selected.Kind)];
    const int Count = std::min(Reserve, Capacity - Selected.Quantity);
    Reserve -= Count;
    Selected.Quantity += Count;
    return Count;
}

bool CanReach(const std::array<double, 3> &Foot, const std::array<double, 3> &Ground, bool OnFoot,
              bool ClearPath)
{
    if (!OnFoot || !ClearPath)
        return false;
    double Squared = 0.0;
    for (int Axis = 0; Axis < 3; ++Axis)
    {
        const double Delta = Foot[Axis] - Ground[Axis];
        Squared += Delta * Delta;
    }
    return std::isfinite(Squared) && Squared <= 200.0 * 200.0;
}
} // namespace Dinner
