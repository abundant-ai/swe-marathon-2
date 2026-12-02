#pragma once

namespace Dinner
{
/** Animation state in radians and normalized weights. It never changes the collision capsule. */
struct Locomotion
{
    double Stride = 0.0;
    double AirWeight = 0.0;
    double LandingWeight = 0.0;
    bool WasFalling = false;

    /** Advance a single rendered frame from actual movement.
     * @param Seconds Elapsed simulation time in seconds.
     * @param Speed Horizontal character speed in centimetres per second.
     * @param Falling Whether the character movement component reports free flight.
     * @param Seated Whether the player is driving or eating.
     */
    void Advance(double Seconds, double Speed, bool Falling, bool Seated);

    /** Return the walk-to-sprint blend for a horizontal speed in centimetres per second. */
    static double RunWeight(double Speed);

    /** Return ground travelled in one complete left-to-left cycle at the current speed. */
    static double StrideLength(double Speed);
};
}
