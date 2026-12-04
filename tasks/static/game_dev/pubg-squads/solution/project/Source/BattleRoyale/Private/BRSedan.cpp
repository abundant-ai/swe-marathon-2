#include "BRSedan.h"
#include "BRFighter.h"
#include "BRGeometry.h"
#include "Components/BoxComponent.h"
#include "Components/CapsuleComponent.h"
#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "Net/UnrealNetwork.h"

ABRSedan::ABRSedan()
{
    Hull = CreateDefaultSubobject<UBoxComponent>(TEXT("VehicleCollision"));
    Hull->SetBoxExtent({204, 90, 62});
    Hull->SetCollisionProfileName(TEXT("BlockAllDynamic"));
    RootComponent = Hull;
    bReplicates = true;
    SetReplicateMovement(true);
    PrimaryActorTick.bCanEverTick = true;
}
void ABRSedan::BeginPlay()
{
    Super::BeginPlay();
    const FLinearColor Paint(.15f, .26f, .30f), Charcoal(.055f, .065f, .065f), Glass(.18f, .31f, .37f);
    BRGeometry::Part(this, RootComponent, TEXT("Chassis"), TEXT("Cube"), {0, 0, -9}, {408, 183, 68},
                     Paint);
    BRGeometry::Part(this, RootComponent, TEXT("Cabin"), TEXT("Cube"), {-12, 0, 42}, {215, 154, 63},
                     Glass);
    BRGeometry::Part(this, RootComponent, TEXT("Roof"), TEXT("Cube"), {-21, 0, 77}, {191, 159, 11},
                     Paint);
    for (int Side : {-1, 1})
    {
        BRGeometry::Part(this, RootComponent, TEXT("DoorPillar"), TEXT("Cube"), {-19, Side * 78., 47},
                         {15, 4, 60}, Charcoal);
        for (int Axle : {-1, 1})
        {
            BRGeometry::Part(this, RootComponent, TEXT("Tyre"), TEXT("Cylinder"),
                             {Axle * 132., Side * 90., -39}, {65, 65, 18}, Charcoal, false,
                             FRotator(0, 0, 90));
            BRGeometry::Part(this, RootComponent, TEXT("Hub"), TEXT("Cylinder"),
                             {Axle * 132., Side * 99., -39}, {33, 33, 5},
                             FLinearColor(.35f, .36f, .37f), false, FRotator(0, 0, 90));
        }
    }
}
bool ABRSedan::Enter(ABRFighter *Player)
{
    if (!HasAuthority() || !Player || Driver || Player->bDriving)
        return false;
    Driver = Player;
    Player->bDriving = true;
    Player->GetCharacterMovement()->DisableMovement();
    Player->GetCapsuleComponent()->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Player->AttachToActor(this, FAttachmentTransformRules::SnapToTargetNotIncludingScale);
    Player->SetActorRelativeLocation({30, -37, 18});
    ForceNetUpdate();
    return true;
}
bool ABRSedan::Leave()
{
    if (!Driver || !HasAuthority())
        return false;
    ABRFighter *Player = Driver;
    const FVector Offsets[] = {{0, -167, 0}, {0, 167, 0}, {-265, 0, 0}, {265, 0, 0}};
    FCollisionQueryParams Params;
    Params.AddIgnoredActor(this);
    Params.AddIgnoredActor(Player);
    for (const FVector &Offset : Offsets)
    {
        const FVector Probe = GetActorTransform().TransformPosition(Offset);
        FHitResult Floor;
        if (!GetWorld()->LineTraceSingleByChannel(Floor, Probe + FVector(0, 0, 180),
                                                  Probe - FVector(0, 0, 460), ECC_WorldStatic, Params))
            continue;
        const FVector Place = Floor.ImpactPoint + FVector(0, 0, 94);
        if (GetWorld()->OverlapBlockingTestByChannel(Place, FQuat::Identity, ECC_Pawn,
                                                     FCollisionShape::MakeCapsule(34, 91), Params))
            continue;
        Player->DetachFromActor(FDetachmentTransformRules::KeepWorldTransform);
        Player->SetActorLocation(Place, false, nullptr, ETeleportType::TeleportPhysics);
        Player->GetCapsuleComponent()->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
        Player->GetCharacterMovement()->SetMovementMode(MOVE_Walking);
        Player->bDriving = false;
        Driver = nullptr;
        Throttle = Wheel = Speed = 0;
        ForceNetUpdate();
        return true;
    }
    return false;
}
void ABRSedan::Steer(ABRFighter *Player, float Forward, float Turn, bool bBrake)
{
    if (Player != Driver || !Driver)
        return;
    Throttle = FMath::Clamp(Forward, -1.f, 1.f);
    Wheel = FMath::Clamp(Turn, -1.f, 1.f);
    Brake = bBrake;
    InputTime = GetWorld()->GetTimeSeconds();
}
void ABRSedan::Tick(float Delta)
{
    Super::Tick(Delta);
    if (!HasAuthority() || !Driver)
        return;
    if (GetWorld()->GetTimeSeconds() - InputTime > .5)
    {
        Throttle = Wheel = 0;
        Brake = true;
    }
    const float Target = Brake ? 0.f : Throttle * 1750.f;
    Speed = FMath::FInterpConstantTo(Speed, Target, Delta, Brake ? 1350.f : 570.f);
    AddActorWorldRotation(
        FRotator(0, Wheel * FMath::Clamp(Speed / 680.f, -1.f, 1.f) * 75.f * Delta, 0));
    FHitResult Hit;
    AddActorWorldOffset(GetActorForwardVector() * Speed * Delta, true, &Hit);
    if (Hit.bBlockingHit)
        Speed = 0;
}
void ABRSedan::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRSedan, Driver);
}
