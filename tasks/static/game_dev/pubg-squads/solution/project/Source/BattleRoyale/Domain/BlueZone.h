#pragma once

#include <array>

namespace Dinner
{
struct Circle
{
    double X = 0.0, Y = 0.0, Radius = 0.0;
};
struct Zone
{
    Circle Current, Destination;
    int Phase = 1, Damage = 1;
    double SecondsLeft = 60.0;
    bool Closing = false, Closed = false;
};
/** Sample the arena wall and its next destination in horizontal metres.
 * @param Seconds Shared server time since the round opened to players.
 * @return Current circle, phase damage and seconds until movement or arrival.
 */
Zone WallAt(double Seconds);
/** Determine zone exposure in metres at an independently replicated player location. */
bool IsExposed(const Zone &Wall, double X, double Y);
} // namespace Dinner
