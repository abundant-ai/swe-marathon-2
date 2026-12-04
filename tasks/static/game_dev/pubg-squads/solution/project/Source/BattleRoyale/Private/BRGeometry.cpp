#include "BRGeometry.h"
#include "../Domain/Loot.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "GameFramework/Actor.h"
#include "Materials/MaterialInstanceDynamic.h"

void BRGeometry::Tint(UStaticMeshComponent *Mesh, FLinearColor Colour)
{
    if (!Mesh)
        return;
    auto *Paint = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_RidgePaint.M_RidgePaint"));
    if (auto *Material = Mesh->CreateDynamicMaterialInstance(0, Paint))
        Material->SetVectorParameterValue(TEXT("Color"), Colour);
}

UStaticMeshComponent *BRGeometry::Part(AActor *Owner, USceneComponent *Parent, const FString &Name,
                                       const TCHAR *Shape, FVector Location, FVector Dimensions,
                                       FLinearColor Colour, bool Collision, FRotator Rotation)
{
    auto *Mesh = NewObject<UStaticMeshComponent>(
        Owner, MakeUniqueObjectName(Owner, UStaticMeshComponent::StaticClass(), FName(*Name)));
    Owner->AddInstanceComponent(Mesh);
    Mesh->SetupAttachment(Parent);
    Mesh->SetMobility(EComponentMobility::Movable);
    const FString Asset = FString::Printf(TEXT("/Engine/BasicShapes/%s.%s"), Shape, Shape);
    Mesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, *Asset));
    Mesh->SetRelativeLocation(Location);
    Mesh->SetRelativeRotation(Rotation);
    Mesh->SetRelativeScale3D(Dimensions / 100.0);
    Mesh->SetCollisionProfileName(Collision ? TEXT("BlockAll") : TEXT("NoCollision"));
    Mesh->SetCanEverAffectNavigation(false);
    Mesh->RegisterComponent();
    Tint(Mesh, Colour);
    return Mesh;
}

UStaticMeshComponent *BRGeometry::DinnerProp(AActor *Owner, USceneComponent *Parent, const TCHAR *Name,
                                             FVector Location)
{
    const FString Path = FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), Name, Name);
    auto *Asset = LoadObject<UStaticMesh>(nullptr, *Path);
    if (!ensure(Asset)) return nullptr;
    auto *Mesh = NewObject<UStaticMeshComponent>(Owner);
    Owner->AddInstanceComponent(Mesh);
    Mesh->SetupAttachment(Parent);
    Mesh->SetStaticMesh(Asset);
    Mesh->SetRelativeLocation(Location);
    Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Mesh->SetCanEverAffectNavigation(false);
    Mesh->RegisterComponent();
    return Mesh;
}

FVector BRGeometry::Start(int32 Squad, int32 Seat)
{
    const double Angle = FMath::DegreesToRadians(36.0 * (Squad % 10));
    const double Radius = (Squad % 2) ? 24400 : 19400;
    const FVector Centre(FMath::Cos(Angle) * Radius, FMath::Sin(Angle) * Radius, 0);
    // Give every starting camera a clear view past the other three players.
    static constexpr double SeatY[] = {0.0, -160.0, 160.0, 320.0};
    return Centre + FVector(0, SeatY[FMath::Clamp(Seat, 0, 3)], 100.0);
}

UStaticMeshComponent *BRGeometry::WeaponProp(AActor *Owner, USceneComponent *Parent, int32 Kind, bool bOnGround)
{
    static const TCHAR *Assets[] = {TEXT("LootAK"), TEXT("LootM16"), TEXT("LootSCAR"), TEXT("LootRPG")};
    if (!ensure(Kind >= 0 && Kind < UE_ARRAY_COUNT(Assets)))
        return nullptr;
    const FString Name(Assets[Kind]);
    const FString Path = FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), *Name, *Name);
    UStaticMesh *Asset = LoadObject<UStaticMesh>(nullptr, *Path);
    if (!ensure(Asset))
        return nullptr;
    auto *Prop = NewObject<UStaticMeshComponent>(Owner);
    Owner->AddInstanceComponent(Prop);
    Prop->SetupAttachment(Parent);
    Prop->SetStaticMesh(Asset);
    Prop->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Prop->SetCanEverAffectNavigation(false);
    const FBoxSphereBounds Bounds = Asset->GetBounds();
    const FVector Forward = Bounds.BoxExtent.X >= Bounds.BoxExtent.Y
        ? FVector(FMath::Sign(Bounds.Origin.X), 0, 0) : FVector(0, FMath::Sign(Bounds.Origin.Y), 0);
    const FVector ModelFront = Kind == 3 ? -Forward : Forward;
    const FQuat Align = FRotator(0, -ModelFront.Rotation().Yaw, 0).Quaternion();
    if (bOnGround)
    {
        const FQuat Side = FRotator(0, 12, 90).Quaternion() * Align;
        Prop->SetRelativeRotation(Side);
        const FVector Offset = Side.RotateVector(Bounds.Origin);
        const double Thickness = FMath::Min(Bounds.BoxExtent.X, Bounds.BoxExtent.Y);
        Prop->SetRelativeLocation(FVector(-Offset.X, -Offset.Y, Thickness - Offset.Z + 1.));
    }
    else
    {
        Prop->SetRelativeRotation(Align);
        Prop->SetRelativeLocation(FVector(0, 0, 4));
    }
    Prop->RegisterComponent();
    return Prop;
}

void BRGeometry::AddSight(AActor *Owner, USceneComponent *Parent, int32 Kind, bool bMounted,
                          TArray<TObjectPtr<UStaticMeshComponent>> &Parts)
{
    const int Power = Dinner::SightPower(Kind);
    if (!Power || !Parent)
        return;
    FVector Base(0, 0, 1);
    FRotator Forward = FRotator::ZeroRotator;
    if (bMounted)
    {
        auto *Prop = Cast<UStaticMeshComponent>(Parent);
        if (!Prop || !Prop->GetStaticMesh())
            return;
        const auto Bounds = Prop->GetStaticMesh()->GetBounds();
        const FVector Axis = Bounds.BoxExtent.X >= Bounds.BoxExtent.Y
            ? FVector(FMath::Sign(Bounds.Origin.X), 0, 0) : FVector(0, FMath::Sign(Bounds.Origin.Y), 0);
        Forward = Axis.Rotation();
        Base = Bounds.Origin - Axis * 5.0 + FVector(0, 0, Bounds.BoxExtent.Z - 1.8);
    }
    const FLinearColor Graphite(.055f, .064f, .068f), Glass(.11f, .34f, .37f);
    auto Piece = [&](const TCHAR *Shape, FVector Delta, FVector Size, FLinearColor Colour,
                     FRotator Rotation = FRotator::ZeroRotator) -> void
    {
        Parts.Add(Part(Owner, Parent, TEXT("Sight"), Shape, Base + Forward.RotateVector(Delta), Size,
                       Colour, false, (Forward.Quaternion() * Rotation.Quaternion()).Rotator()));
    };
    Piece(TEXT("Cube"), FVector(0, 0, 1.2), FVector(Power == 1 ? 8 : 12, 5, 2.4), Graphite);
    if (Power == 1)
    {
        for (int Side : {-1, 1})
            Piece(TEXT("Cube"), FVector(1, Side * 3.3, 5.3), FVector(3, 1.1, 6), Graphite);
        Piece(TEXT("Cube"), FVector(1, 0, 8.3), FVector(3, 7.5, 1.1), Graphite);
    }
    else
    {
        const double Length = Power == 2 ? 11 : 18;
        const FRotator Axis(90, 0, 0);
        Piece(TEXT("Cylinder"), FVector(0, 0, 5.6), FVector(6.4, 6.4, Length), Graphite, Axis);
        Piece(TEXT("Cylinder"), FVector(Length * .48, 0, 5.6), FVector(8.0, 8.0, 2.5), Graphite, Axis);
        Piece(TEXT("Cylinder"), FVector(Length * .48 + 1.35, 0, 5.6), FVector(6.3, 6.3, .3), Glass, Axis);
    }
}

UStaticMeshComponent *BRGeometry::Wearable(AActor *Owner, USceneComponent *Parent, int32 Kind, bool OnGround)
{
    static const TCHAR *Names[] = {TEXT("HelmetI"), TEXT("HelmetII"), TEXT("HelmetIII"),
                                   TEXT("VestI"), TEXT("VestII"), TEXT("VestIII")};
    if (Kind < 7 || Kind > 12)
        return nullptr;
    const FString Name(Names[Kind - 7]);
    const FString AssetPath = FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), *Name, *Name);
    UStaticMesh *Asset = LoadObject<UStaticMesh>(nullptr, *AssetPath);
    if (!ensure(Asset))
        return nullptr;
    auto *Piece = NewObject<UStaticMeshComponent>(Owner);
    Owner->AddInstanceComponent(Piece);
    Piece->SetupAttachment(Parent);
    Piece->SetStaticMesh(Asset);
    Piece->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Piece->SetCanEverAffectNavigation(false);
    if (OnGround)
    {
        const auto Bounds = Asset->GetBounds();
        Piece->SetRelativeLocation(-Bounds.Origin + FVector(0, 0, Bounds.BoxExtent.Z + 1.));
    }
    Piece->RegisterComponent();
    return Piece;
}

FString BRGeometry::ItemName(int32 Kind)
{
    static const TCHAR *Names[] = {TEXT("AK-47"),   TEXT("M16"),     TEXT("SCAR"),      TEXT("RPG"),
                                   TEXT("7.62 mm"), TEXT("5.56 mm"), TEXT("RPG rocket"),
                                   TEXT("Helmet I"), TEXT("Helmet II"), TEXT("Helmet III"),
                                   TEXT("Vest I"), TEXT("Vest II"), TEXT("Vest III"),
                                   TEXT("Red Dot Sight"), TEXT("2x Scope"), TEXT("4x Scope")};
    return Kind >= 0 && Kind < UE_ARRAY_COUNT(Names) ? Names[Kind] : TEXT("Empty");
}

FLinearColor BRGeometry::ItemColour(int32 Kind)
{
    static const FLinearColor Colours[] = {{.36f, .16f, .06f}, {.12f, .16f, .17f}, {.57f, .41f, .21f},
                                           {.22f, .32f, .12f}, {.44f, .30f, .16f}, {.29f, .39f, .20f},
                                           {.36f, .42f, .18f}};
    return Kind >= 0 && Kind < 7 ? Colours[Kind] : FLinearColor::Gray;
}
