#pragma once

#include <algorithm>
#include <cmath>

namespace Dinner
{
// Centimetres in the chair frame. Its origin is on the floor and X points toward the plate.
constexpr double SeatRadius = 119.;
constexpr double SeatPawnHeight = 95.;
constexpr double TableTop = 76.5;
constexpr double SeatRigHeight = 55.79157;
constexpr double SeatSetback = -3.;
constexpr double SeatedThighPitch = 77.28212;
constexpr double MealPeriod = 3.8;

/** Weight of the bite on the shared match clock, offset for each neighbour. */
inline double MealProgress(double Seconds, int Seat)
{
    const double Wave = .5 - .5 * std::cos((Seconds / MealPeriod + Seat * .19) * 6.283185307179586);
    return Wave * Wave * (3. - 2. * Wave);
}

struct MealHand
{
    double X, Y, Z;
    double Qx, Qy, Qz, Qw;
    double ElbowSwivel;
};

// Wrist, palm and elbow sampled along the plate-to-lips arc.
constexpr MealHand MealKeys[2][5] = {
    {
        {35.50000000, -24.50000000, 85.40000000, -0.37109087, -0.17650898, 0.40711778, 0.81571518, -0.03500000},
        {35.70000000, -24.50000000, 85.47500000, -0.37176402, -0.18011068, 0.40711500, 0.81462202, -0.03500000},
        {35.90000000, -24.50000000, 85.55000000, -0.37243930, -0.18373621, 0.40706165, 0.81352983, -0.03500000},
        {36.10000000, -24.50000000, 85.62500000, -0.37311726, -0.18738792, 0.40695730, 0.81243771, -0.03500000},
        {36.30000000, -24.50000000, 85.70000000, -0.37379841, -0.19106813, 0.40680154, 0.81134470, -0.03500000},
    },
    {
        {34.74758294, 17.64271849, 87.34456566, 0.25187757, -0.05347953, -0.05066101, 0.96495134, -1.51690014},
        {31.38348625, 18.34159512, 95.29368772, 0.38562918, -0.23940260, -0.04888579, 0.88971159, -1.07505460},
        {28.68444641, 18.94948242, 101.49789352, 0.41673671, -0.42574877, -0.05663331, 0.80116239, -0.76994942},
        {25.25375390, 17.69249049, 106.52834880, 0.38956779, -0.58412378, -0.06419974, 0.70916482, -0.64108056},
        {20.47417846, 14.29717627, 110.92953676, 0.34815626, -0.71153132, -0.04104349, 0.60895470, -0.63202426},
    },
};

/** Interpolate all eight channels with continuous first derivatives at a sampled pose.
 * @param Progress Bite weight from MealProgress, from the plate at zero to the lips at one.
 * @param Right Select the food-carrying hand; the other hand rests beside the plate.
 * @return Wrist in chair coordinates, normalized rest-to-palm rotation and elbow swivel in radians.
 */
inline MealHand HandAtDinner(double Progress, bool Right)
{
    const auto &Keys = MealKeys[Right ? 1 : 0];
    const double Position = std::clamp(Progress, 0., 1.) * 4.;
    const int I = std::min(3, static_cast<int>(Position));
    const double T = Position - I;
    const auto Sample = [&](double MealHand::*Channel) -> double
    {
        const double A = Keys[std::max(0, I-1)].*Channel, B = Keys[I].*Channel;
        const double C = Keys[I+1].*Channel, D = Keys[std::min(4, I+2)].*Channel;
        return B + .5*T*((C-A) + T*((2.*A - 5.*B + 4.*C - D) + T*(3.*(B-C) + D-A)));
    };
    MealHand Out{Sample(&MealHand::X), Sample(&MealHand::Y), Sample(&MealHand::Z),
                 Sample(&MealHand::Qx), Sample(&MealHand::Qy), Sample(&MealHand::Qz),
                 Sample(&MealHand::Qw), Sample(&MealHand::ElbowSwivel)};
    const double Length = std::sqrt(Out.Qx*Out.Qx + Out.Qy*Out.Qy + Out.Qz*Out.Qz + Out.Qw*Out.Qw);
    Out.Qx /= Length; Out.Qy /= Length; Out.Qz /= Length; Out.Qw /= Length;
    return Out;
}
} // namespace Dinner
