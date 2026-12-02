#include "BRFeast.h"
#include "../Domain/DinnerPose.h"
#include "BRGeometry.h"
#include "Camera/CameraComponent.h"
#include "Components/SceneComponent.h"
#include "Engine/World.h"

ABRFeast::ABRFeast()
{
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Dinner"));
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("DinnerCamera"));
    Camera->SetupAttachment(RootComponent);
    Camera->SetFieldOfView(60);
    bReplicates = true;
    bAlwaysRelevant = true;
    PrimaryActorTick.bCanEverTick = true;
}
void ABRFeast::BeginPlay()
{
    Super::BeginPlay();
    BRGeometry::DinnerProp(this, RootComponent, TEXT("DinnerFurniture"), FVector::ZeroVector);
    BRGeometry::DinnerProp(this, RootComponent, TEXT("DinnerRoast"), FVector(0, 0, Dinner::TableTop + 1.1));
}
FTransform ABRFeast::SeatFrame(int32 Index) const
{
    const double Yaw = 90. * Index;
    const FVector Outward = FRotator(0., Yaw, 0.).Vector();
    return FTransform(FRotator(0., Yaw + 180., 0.), Outward * Dinner::SeatRadius) * GetActorTransform();
}

void ABRFeast::Tick(float Delta)
{
    Super::Tick(Delta);
    const double A = 1.34 + FMath::Sin(GetWorld()->GetTimeSeconds() * .15) * .24;
    const FVector Eye(465 * FMath::Cos(A), 465 * FMath::Sin(A), 151);
    Camera->SetRelativeLocation(Eye);
    Camera->SetRelativeRotation((FVector(0, 0, 70) - Eye).Rotation());
}
