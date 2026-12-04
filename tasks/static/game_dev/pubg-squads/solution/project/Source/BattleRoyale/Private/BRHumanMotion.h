#pragma once

/** In-place channels measured from the recorded performer. Distances are centimetres, angles degrees. */
struct FBRMotionSample
{
    enum BodyChannel { Height, Sway, HipYaw, HipRoll, ChestYaw, ChestLean, ChestRoll, HeadYaw, HeadRoll, BodyCount };
    enum LimbChannel { Forward, Across, Lift, FootPitch, ArmPitch, ElbowBend, LimbCount };
    float Body[BodyCount]{};
    float Limb[2][LimbCount]{};
};

/** Sample and blend the performer's walk, jog, run and jump in the player's local frame.
 * @param Phase Distance-driven stride, in turns. Left foot contact starts the cycle.
 * @param Speed Horizontal speed in centimetres per second.
 * @param Air Blended airborne or landing weight, from zero to one.
 * @param JumpPhase Progress from extension through landing as a fraction of the captured jump.
 * @return Ground and flight poses blended at the current phase.
 */
FBRMotionSample BRSampleMotion(double Phase, double Speed, double Air, double JumpPhase);

/** Distance from the ankle to the boot surface along a ground normal expressed in boot space.
 * @param Side Zero for the left foot and one for the right.
 * @param UpX Forward component of the surface normal in boot space.
 * @param UpY Right component of the surface normal in boot space.
 * @param UpZ Vertical component of the surface normal in boot space.
 * @return Support distance in centimetres, including 1.5 mm for the simplified sole.
 */
double BRBootSupport(int Side, double UpX, double UpY, double UpZ);
