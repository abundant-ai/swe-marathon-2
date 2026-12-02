#pragma once

#include <cmath>

namespace Dinner
{
/** Convert a camera yaw to the bearing on the arena's north-up map.
 * @param Yaw Unreal view yaw in degrees. The map draws +X east and +Y south.
 * @return Clockwise degrees from north in the half-open interval [0, 360).
 */
inline double CompassBearing(double Yaw)
{
    const double Bearing = std::fmod(Yaw + 90., 360.);
    return Bearing < 0. ? Bearing + 360. : Bearing;
}
} // namespace Dinner
