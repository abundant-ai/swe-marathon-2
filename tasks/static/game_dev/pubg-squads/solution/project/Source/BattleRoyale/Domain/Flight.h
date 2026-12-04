#pragma once

#include <algorithm>

namespace Dinner
{
/** Sample a game object's position at elapsed seconds along a constant-acceleration curve.
 *  Vector may be a scalar axis or the engine's world vector. The renderer and collision
 *  sweeps both sample directly from launch, so frame length does not accumulate drift.
 */
template <typename Vector>
Vector FlightPosition(const Vector &Start, const Vector &Velocity, const Vector &Acceleration, double Seconds)
{
    return Start + Velocity * Seconds + Acceleration * (0.5 * Seconds * Seconds);
}

/** Tail and head times along a recorded flight, before clipping to first contact. */
struct StreakTimes { double Tail, Head; };

/** Sample the two ends of the cosmetic streak in seconds along the recorded flight.
 * The first drawn frame starts at the tip. A short catch-up then brings delayed
 * client pictures onto the shared clock. The server's collision clock is independent.
 * @param FlightAge Current elapsed match time for this projectile.
 * @param DisplayAge Seconds since the first picture of this launch on this client.
 * @param TrailSeconds Time represented by the length of the streak.
 * @return Tail and head times before clipping them to the first contact.
 */
inline StreakTimes SampleStreak(double FlightAge, double DisplayAge, double TrailSeconds)
{
    const double CatchUp = std::clamp(DisplayAge / .075, 0., 1.);
    const double Opening = std::min(FlightAge, DisplayAge + TrailSeconds);
    const double Head = Opening + (FlightAge - Opening) * CatchUp;
    return {std::max(0., Head - TrailSeconds), Head};
}
} // namespace Dinner
