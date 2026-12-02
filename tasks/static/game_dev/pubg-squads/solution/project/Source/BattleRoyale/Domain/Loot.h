#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

namespace Dinner
{
enum class Item : std::uint8_t
{
    AK47,
    M16,
    SCAR,
    RPG,
    HeavyBox,
    LightBox,
    Rocket,
    HelmetI, HelmetII, HelmetIII,
    VestI, VestII, VestIII,
    RedDot, Scope2x, Scope4x
};
struct Stack
{
    Item Kind = Item::AK47;
    int Quantity = 0; // Rounds in a weapon, or reserve rounds at the source.
    bool FullAuto = false;
    int Sight = -1; // The attachment stays on the rifle in a slot or a loot source.
};
struct LootSource
{
    std::uint64_t Revision = 0;
    std::vector<Stack> Stacks;
};
struct Inventory
{
    std::array<std::optional<Stack>, 2> Weapons{};
    std::array<int, 3> Reserve{};
    int Helmet = 0;
    int Vest = 0;
    int Active = 0;
};
enum class TakeResult
{
    Taken,
    Missing,
    ChooseSlot,
    InvalidSlot,
    NeedsRifle
};

/** Return the shared reserve index associated with a world item or a weapon. */
int ReserveType(Item Kind);
/** Return true for the four items that occupy weapon slots. */
bool IsWeapon(Item Kind);
/** Return whether this game item accepts a sight and a fire selector. */
bool IsRifle(Item Kind);
/** Get the camera magnification for a sight item ID, or zero for bare equipment. */
int SightPower(int Kind);
/** Switch the selected rifle's trigger mode. Empty slots and the RPG have no selector. */
bool ToggleFireMode(Inventory &Player);
/** Decide whether a held trigger can repeat using the active gun and its remaining rounds. */
bool RepeatsWhileHeld(const Inventory &Player);
/** Return the worn level for a gear item, or zero for weapons and supplies. */
int GearLevel(Item Kind);
/** Apply the equipped level to a game damage event on that piece of clothing. */
int ProtectedDamage(int BaseDamage, int Level);
/** Claim one source entry by index. A full inventory needs an explicit slot selection. */
TakeResult Take(Inventory &Player, LootSource &Source, std::uint64_t SeenRevision, int Index,
                std::optional<int> Replace);
/** Return the exact remaining inventory on elimination and clear the player's active loadout. */
std::vector<Stack> DropAll(Inventory &Player);
/** Move available reserve into the active weapon when its reload completes on the server. */
int FinishReload(Inventory &Player, int Capacity);
/** Test the foot-to-ground-anchor segment in world centimetres, including the 2 m boundary. */
bool CanReach(const std::array<double, 3> &Foot, const std::array<double, 3> &Ground, bool OnFoot,
              bool ClearPath);
} // namespace Dinner
