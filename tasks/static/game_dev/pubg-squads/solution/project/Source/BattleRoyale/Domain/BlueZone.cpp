#include "BlueZone.h"

#include <algorithm>
#include <cmath>

namespace Dinner
{
Zone WallAt(double Seconds)
{
    constexpr std::array<Circle, 6> Bounds{
        {{0, 0, 400}, {1.5, -1.5, 300}, {2.925, -2.925, 205}, {4.2, -4.2, 120}, {5.25, -5.25, 50}, {6, -6, 0}}};
    constexpr std::array<int, 5> MoveAt{{60, 140, 205, 255, 290}};
    constexpr std::array<int, 5> ArriveAt{{90, 165, 225, 270, 300}};
    constexpr std::array<int, 5> Damage{{1, 2, 4, 8, 12}};
    if (Seconds >= ArriveAt.back())
        return {Bounds.back(), Bounds.back(), 5, 12, 0, false, true};
    const double Time = std::max(0.0, Seconds);
    const int Phase = static_cast<int>(std::upper_bound(ArriveAt.begin(), ArriveAt.end(), Time) - ArriveAt.begin());
    const bool Closing = Time >= MoveAt[Phase];
    const double Fraction = std::max(0.0, Time - MoveAt[Phase]) / (ArriveAt[Phase] - MoveAt[Phase]);
    const Circle &Start = Bounds[Phase];
    const Circle &End = Bounds[Phase + 1];
    const Circle Current{Start.X + (End.X - Start.X) * Fraction, Start.Y + (End.Y - Start.Y) * Fraction,
                         Start.Radius + (End.Radius - Start.Radius) * Fraction};
    return {Current, End, Phase + 1, Damage[Phase],
            (Closing ? ArriveAt[Phase] : MoveAt[Phase]) - Time, Closing, false};
}

bool IsExposed(const Zone &Wall, double X, double Y)
{
    return Wall.Closed || std::hypot(X - Wall.Current.X, Y - Wall.Current.Y) > Wall.Current.Radius;
}
} // namespace Dinner
