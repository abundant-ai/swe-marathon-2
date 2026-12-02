#include "BRHumanMotion.h"
#include <algorithm>
#include <cmath>
#include "BRMotionSamples.inl"

namespace
{
/** Interpolate every body and limb channel, retaining the measured relationship between them. */
FBRMotionSample Blend(const FBRMotionSample& A, const FBRMotionSample& B, double Weight)
{
    FBRMotionSample Out;
    const float W = static_cast<float>(std::clamp(Weight, 0., 1.));
    for (int I = 0; I < FBRMotionSample::BodyCount; ++I)
        Out.Body[I] = A.Body[I] + W * (B.Body[I] - A.Body[I]);
    for (int Side = 0; Side < 2; ++Side)
        for (int I = 0; I < FBRMotionSample::LimbCount; ++I)
            Out.Limb[Side][I] = A.Limb[Side][I] + W * (B.Limb[Side][I] - A.Limb[Side][I]);
    return Out;
}

/** Sample adjacent native capture points, closing only cyclic motions across their boundary. */
template <size_t N>
FBRMotionSample At(const FBRMotionSample (&Clip)[N], double Phase, bool Loop)
{
    const double Frame = Loop ? (Phase - std::floor(Phase)) * N : std::clamp(Phase, 0., 1.) * (N - 1);
    const size_t I = static_cast<size_t>(Frame);
    const size_t J = Loop ? (I + 1) % N : std::min(I + 1, N - 1);
    return Blend(Clip[I], Clip[J], Frame - I);
}
}

FBRMotionSample BRSampleMotion(double Phase, double Speed, double Air, double JumpPhase)
{
    const auto Jog = At(JogCapture, Phase, true);
    const auto Ground = Speed < 350.
        ? Blend(At(WalkCapture, Phase, true), Jog, (Speed - 170.) / 180.)
        : Blend(Jog, At(RunCapture, Phase, true), (Speed - 350.) / 290.);
    return Blend(Ground, At(JumpCapture, JumpPhase, false), Air);
}

double BRBootSupport(int Side, double UpX, double UpY, double UpZ)
{
    // Extreme support vertices of the two folded boots, mirrored around the ankle.
    static constexpr double Sole[][3] = {
        {9.98,6.07,-9.80}, {-6.70,-.92,-8.81}, {21.11,-1.57,-7.37}, {12.31,-5.49,-9.73},
        {-4.77,3.55,-9.15}, {17.84,3.10,-8.78}, {-3.95,-3.86,-9.08}, {17.79,-4.27,-8.86},
        {-6.52,1.81,-8.89}, {20.29,1.50,-7.79}, {13.52,5.35,-9.70}, {20.33,-2.96,-7.90},
        {-5.12,-3.43,-8.97}, {14.30,-5.22,-9.61}, {20.98,.22,-7.39}, {1.40,4.23,-9.62},
        {-6.01,2.81,-8.98}, {19.59,2.02,-8.21}, {11.75,5.95,-9.81}, {-3.20,4.05,-9.29},
        {-6.77,.43,-8.83}, {19.15,-3.65,-8.46}
    };
    const double Lateral = Side ? UpY : -UpY;
    double Clearance = 0.;
    for (const auto& Point : Sole)
        Clearance = std::max(Clearance, -UpX*Point[0] - Lateral*Point[1] - UpZ*Point[2]);
    return Clearance + .15;
}
