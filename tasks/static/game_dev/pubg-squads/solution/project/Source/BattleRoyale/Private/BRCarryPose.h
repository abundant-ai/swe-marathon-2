#pragma once

#include "CoreMinimal.h"

/** Wrist position and rest-hand rotation in the displayed prop mesh frame, in centimetres. */
struct FBRHandContact
{
    FVector Wrist;
    FQuat Rotation;
    double ElbowOffset = 0.; // Rotation around the arm's reach axis in radians.
};

/** Two wrist targets and the placement of this mesh relative to the animated shoulders. */
struct FBRCarryFit
{
    FBRHandContact Left, Right;
    FVector ShoulderContact, RearFace;
    double Yaw;
    /** Centre of the front rim on the mesh triangles, in the aligned carry frame. */
    FVector Muzzle;
};

// Each pose is fitted to the triangles of the visible survivor and handheld mesh.
inline const FBRCarryFit BRCarryFits[] = {
    { // LootAK
        {FVector(25.6209683, -5.1596182, -2.5033572), FQuat(0.9475036, 0.2834060, -0.0566567, 0.1367772), -0.1359445},
        {FVector(-10.1562033, -0.1093382, -5.7880297), FQuat(-0.1700004, -0.4628882, 0.0488725, 0.8685884), 0.4200000},
        FVector(7.0957524, -1.1379951, 0.8888307), FVector(-25.7535286, -1.3358537, 0.2057128), -37.7983195,
        FVector(63.700, -1.336, 6.720)
    },
    { // LootM16
        {FVector(18.6365806, -12.5947557, -8.0567674), FQuat(-0.9278180, -0.3490933, 0.0850040, 0.1003094), -0.1171741},
        {FVector(-9.2214644, 5.4098219, -5.4923094), FQuat(-0.3249074, -0.2482596, -0.0450999, 0.9114650), 0.4200000},
        FVector(9.4155312, 0.4839898, -0.1111693), FVector(-29.6989346, -0.0000048, -0.6394431), -32.7998650,
        FVector(69.300, 0.000, 2.293)
    },
    { // LootSCAR
        {FVector(25.3676400, -5.6290400, -5.0803600), FQuat(0.9344032, 0.2782450, -0.1461522, 0.1676603), 0.2260410},
        {FVector(-5.7139561, 0.6700240, -8.0074465), FQuat(-0.1608331, -0.4022273, 0.0549918, 0.8996232), 0.4200000},
        FVector(8.3345352, -1.0003475, -4.1111693), FVector(-26.3204212, -0.4693592, -2.3844323), -35.7984703,
        FVector(61.600, -0.469, 3.931)
    },
    { // LootRPG
        {FVector(-23.7712086, -8.7966714, -12.9915030), FQuat(0.8533652, 0.2917466, 0.1184853, 0.4154671), -0.0389213},
        {FVector(-56.8282532, 3.1593247, -9.4458494), FQuat(-0.3833107, -0.4359819, -0.0251208, 0.8138560), -0.4200000},
        FVector(10.7764427, -8.0750909, 0.8888307), FVector(-66.1200000, 0.0000000, 4.9000000), -35.2371695,
        FVector(47.880, 0.000, 4.900)
    },
};
