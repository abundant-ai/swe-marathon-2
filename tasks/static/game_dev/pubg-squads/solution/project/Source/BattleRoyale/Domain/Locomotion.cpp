#include "Locomotion.h"

#include <algorithm>
#include <cmath>

double Dinner::Locomotion::RunWeight(double Speed)
{
    return std::clamp((Speed - 320.0) / 320.0, 0.0, 1.0);
}

double Dinner::Locomotion::StrideLength(double Speed)
{
    if (Speed < 350.)
        return 130. + 92. * std::clamp((Speed - 110.) / 240., 0., 1.);
    return 222. + 84. * std::clamp((Speed - 350.) / 290., 0., 1.);
}

void Dinner::Locomotion::Advance(double Seconds, double Speed, bool Falling, bool Seated)
{
    const bool InAir = Falling && !Seated;
    const double Target = InAir ? 1.0 : 0.0;
    // Integrate the fading foot cycle over the frame so a slow desktop shows the same gait.
    const double Blend = -std::expm1(-14.0 * Seconds);
    const double GroundSeconds = Seconds * (1.0 - Target) + (Target - AirWeight) * Blend / 14.0;
    AirWeight += (Target - AirWeight) * Blend;
    if (WasFalling && !InAir && !Seated)
        LandingWeight = 1.0;
    WasFalling = InAir;
    LandingWeight *= std::exp(-9.0 * Seconds);

    constexpr double FullTurn = 6.283185307179586;
    if (!Seated)
        Stride = std::fmod(Stride + FullTurn * Speed * GroundSeconds / StrideLength(Speed), FullTurn);
}
