#include "BRPickup.h"
#include "BRGeometry.h"
#include "../Domain/Loot.h"
#include "Components/SceneComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Net/UnrealNetwork.h"

ABRPickup::ABRPickup()
{
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("GroundAnchor"));
    bReplicates = true;
    SetNetCullDistanceSquared(30000.0f * 30000.0f);
}

void ABRPickup::BeginPlay()
{
    Super::BeginPlay();
    Refresh();
}

void ABRPickup::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRPickup, Contents);
    DOREPLIFETIME(ABRPickup, Revision);
    DOREPLIFETIME(ABRPickup, bBody);
}

void ABRPickup::Refresh()
{
    if (!HasActorBegunPlay())
        return;
    for (UStaticMeshComponent *Part : Parts)
        if (Part)
            Part->DestroyComponent();
    Parts.Reset();
    if (!Contents.Num() && !bBody)
        return;
    const int32 Kind = Contents.Num() ? Contents[0].Kind : -1;
    if (!bBody && Kind >= 0 && Kind < 4)
    {
        auto *Prop = BRGeometry::WeaponProp(this, RootComponent, Kind, true);
        Parts.Add(Prop);
        BRGeometry::AddSight(this, Prop, Contents[0].Sight, true, Parts);
        return;
    }
    if (!bBody && Dinner::SightPower(Kind))
    {
        BRGeometry::AddSight(this, RootComponent, Kind, false, Parts);
        return;
    }
    if (!bBody && Kind >= 7 && Kind <= 12)
    {
        Parts.Add(BRGeometry::Wearable(this, RootComponent, Kind, true));
        return;
    }
    const FVector Size = bBody ? FVector(64, 38, 25) : FVector(29, 18, 13);
    Parts.Add(BRGeometry::Part(this, RootComponent, TEXT("Container"),
                               bBody ? TEXT("Sphere") : TEXT("Cube"), FVector(0, 0, Size.Z / 2), Size,
                               bBody ? FLinearColor(.17f, .20f, .13f) : BRGeometry::ItemColour(Kind)));
    for (int Side : {-1, 1})
        Parts.Add(BRGeometry::Part(this, RootComponent, TEXT("Webbing"), TEXT("Cube"),
                                   FVector(Side * Size.X * .27, 0, Size.Z * .80),
                                   FVector(3, Size.Y * .96, Size.Z * .27), FLinearColor(.075f, .078f, .06f)));
    if (!bBody)
        Parts.Add(BRGeometry::Part(this, RootComponent, TEXT("Paper label"), TEXT("Cube"),
                                   FVector(0, 0, Size.Z + .5), FVector(9, 10, 1), FLinearColor(.65f, .61f, .45f)));
}
