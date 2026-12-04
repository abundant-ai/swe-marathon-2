#include "BRArena.h"
#include "BRGeometry.h"
#include "BRState.h"
#include "../Domain/BlueZone.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/SkyLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"

const FVector ABRArena::WaterTower(32000, 780, 0);

ABRArena::ABRArena()
{
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Arena"));
    RootComponent->SetMobility(EComponentMobility::Static);
    Terrain = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("Countryside"));
    Terrain->SetupAttachment(RootComponent);
    Terrain->SetMobility(EComponentMobility::Static);
    Terrain->SetCollisionProfileName(TEXT("BlockAll"));
    Terrain->bUseComplexAsSimpleCollision = true;
    Wall = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("BlueZone"));
    Wall->SetupAttachment(RootComponent);
    Wall->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Wall->SetCastShadow(false);
    bReplicates = true;
    bAlwaysRelevant = true;
    PrimaryActorTick.bCanEverTick = true;
}

void ABRArena::Shape(const TCHAR *Mesh, FVector At, FVector Size, FColor Colour, FRotator Rot,
                     bool bSolid)
{
    const FString Key = FString::Printf(TEXT("%s_%s_%d"), Mesh, *Colour.ToHex(), bSolid);
    auto &Batch = Batches.FindOrAdd(Key);
    if (!Batch)
    {
        // A walking client can receive a correction against this floor. Each peer builds
        // the scenery locally, so both must be able to resolve the same component by name.
        const FName ComponentName(*FString::Printf(TEXT("Scenery_%s"), *Key));
        Batch = NewObject<UInstancedStaticMeshComponent>(this, ComponentName);
        Batch->SetMobility(EComponentMobility::Static);
        if (bSolid)
            Batch->SetNetAddressable();
        AddInstanceComponent(Batch);
        Batch->SetupAttachment(RootComponent);
        const bool Tree = FCString::Strcmp(Mesh, TEXT("Birches")) == 0 || FCString::Strcmp(Mesh, TEXT("Maples")) == 0;
        const FString Surface(Mesh);
        const bool Grass = Surface == TEXT("VergeTuft");
        const bool Stone = Surface == TEXT("Stone");
        const bool Textured = Stone || Surface == TEXT("Road") || Surface == TEXT("ClayRoof")
                           || Surface == TEXT("FarmPlaster") || Surface == TEXT("FarmBrick");
        const TCHAR *Primitive = Stone ? TEXT("Sphere") : Textured ? TEXT("Cube") : Mesh;
        const FString Asset = (Tree || Grass) ? FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), Mesh, Mesh)
                                   : FString::Printf(TEXT("/Engine/BasicShapes/%s.%s"), Primitive, Primitive);
        Batch->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, *Asset));
        Batch->SetCollisionProfileName(bSolid ? TEXT("BlockAll") : TEXT("NoCollision"));
        Batch->SetCanEverAffectNavigation(false);
        Batch->RegisterComponent();
        if (Textured)
        {
            const FString Name = Stone ? TEXT("RidgeRock") : Surface;
            const FString Path = FString::Printf(TEXT("/Game/BRMaterials/M_%s.M_%s"), *Name, *Name);
            Batch->SetMaterial(0, LoadObject<UMaterialInterface>(nullptr, *Path));
        }
        else if (Grass)
        {
            Batch->SetCullDistances(2700, 7800);
            Batch->SetCastShadow(false);
        }
        else if (!Tree)
            BRGeometry::Tint(Batch, FLinearColor(Colour));
        else
            Batch->SetCullDistances(22000, 53000);
    }
    Batch->AddInstance(FTransform(Rot, At, Size / 100.0), false);
}

void ABRArena::House(FVector At, bool bWarehouse, int32 Style, double Yaw)
{
    const bool bUpstairs = !bWarehouse && Style == 2;
    const double X = bWarehouse ? 1000. : 480., Y = bWarehouse ? 660. : 445.;
    const double H = bWarehouse ? 440. : (bUpstairs ? 518. : 275.);
    const FColor Plaster = bWarehouse ? FColor(144, 149, 140) : FColor(199, 177, 138);
    const FColor Trim(85, 71, 54), Roof = bWarehouse ? FColor(91, 98, 98) : FColor(124, 78, 57);
    const FRotator Facing(0, Yaw, 0);
    const auto Piece = [&](const TCHAR *Mesh, FVector Pos, FVector Size, FColor Colour, FRotator Rot)
    {
        Shape(Mesh, At + Facing.RotateVector(Pos), Size, Colour, (Facing.Quaternion() * Rot.Quaternion()).Rotator());
    };
    const auto Block = [&](FVector P, FVector S, FColor C)
    {
        Piece(C == Plaster ? (bWarehouse || Style == 1 ? TEXT("FarmBrick") : TEXT("FarmPlaster")) : TEXT("Cube"),
              P, S, C, FRotator::ZeroRotator);
    };
    Block({0, 0, 4}, {2 * X, 2 * Y, 8}, FColor(139, 127, 109));
    if (bWarehouse)
        Block({-X, 0, H / 2}, {20, 2 * Y, H}, Plaster);
    else
    {
        constexpr double GapHalfWidth = 75., Clearance = 130.;
        for (const int Side : {-1, 1})
            Block({-X, Side * (Y + GapHalfWidth) / 2, H / 2}, {20, Y - GapHalfWidth, H}, Plaster);
        Block({-X, 0, (H + Clearance) / 2}, {20, 2 * GapHalfWidth, H - Clearance}, Trim);
    }
    const double Door = bWarehouse ? 300. : 88.;
    for (const int Side : {-1, 1})
    {
        Block({X, Side * (Y + Door) / 2, H / 2}, {20, Y - Door, H}, Plaster);
        Block({0, Side * Y, 54}, {2 * X, 20, 108}, Plaster);
        if (bUpstairs)
        {
            Block({0, Side * Y, 270}, {2 * X, 20, 140}, Plaster);
            Block({0, Side * Y, (H + 438.) / 2}, {2 * X, 20, H - 438.}, Plaster);
            for (int End : {-1, 1})
                Block({End * (X + 105.) / 2, Side * Y, 389.}, {X - 105., 20, 98.}, Plaster);
            Block({0, Side * (Y + 9.), 338.}, {222, 32, 8}, Trim);
        }
        else
            Block({0, Side * Y, (H + 200) / 2}, {2 * X, 20, H - 200}, Plaster);
        for (const int End : {-1, 1})
            Block({End * (X + 90) / 2, Side * Y, 153}, {X - 90, 20, 96}, Plaster);
        Block({0, Side * Y, 105}, {200, 32, 9}, Trim);
    }
    if (bUpstairs)
    {
        // The upper doorway opens on the landing. Both the room and the stairs are playable.
        const FColor Timber(118, 98, 78);
        Block({X, 0, 246.}, {20, 2 * Door, 52}, Plaster);
        Block({X, 0, (H + 487.) / 2}, {20, 2 * Door, H - 487.}, Plaster);
        Block({0, 0, 265.}, {2 * X, 2 * Y, 14}, Timber);
        Block({X + 90., 0, 265.}, {180, 340, 14}, Timber);
        for (int Step = 0; Step < 16; ++Step)
        {
            const double Top = 17. * (Step + 1);
            Block({X + 89., -170. - (15.5 - Step) * 28., Top - 6.}, {125, 28.5, 12}, Timber);
        }
        for (int End : {-1, 1})
        {
            Block({X + 169., End * 157., 183.}, {10, 10, 366}, Trim);
            Block({X + 89., 156., 272. + (End < 0 ? 48. : 92.)}, {170, 7, 7}, Trim);
        }
        Block({X + 169., 0, 364.}, {8, 322, 9}, Trim);
        Block({X + 169., 0, 320.}, {6, 322, 6}, Trim);
    }
    else
        Block({X, 0, (H + 220) / 2}, {20, 2 * Door, H - 220}, Plaster);
    const double Slope = bWarehouse ? 17. : 28.;
    const double Angle = FMath::DegreesToRadians(Slope), Run = Y + 55.;
    const double Peak = Run * FMath::Tan(Angle);
    for (int Side : {-1, 1})
    {
        Piece(bWarehouse ? TEXT("Cube") : TEXT("ClayRoof"),
              FVector(0, Side * Run / 2., H + 14. + Peak / 2.),
              {2 * X + 90, Run / FMath::Cos(Angle) + 5., 19}, Roof,
              FRotator(0, 0, Side * Slope));
        // Window trim and open shutters leave a clear line of sight through the panes.
        Block({0, Side * (Y + 13), 202}, {208, 11, 11}, Trim);
        for (int End : {-1, 1})
        {
            Block({End * 94., Side * (Y + 13), 154}, {8, 11, 98}, Trim);
            if (!bWarehouse)
            {
                Block({End * 130., Side * (Y + 15), 155}, {54, 8, 95},
                      Style == 2 ? FColor(90, 112, 130) : FColor(80, 100, 89));
                for (int Brace : {-1, 1})
                    Block({End * 130., Side * (Y + 21), 155. + Brace * 32.}, {52, 5, 5}, Trim);
            }
        }
    }
    // Stacked gable boards close the attic above the eaves. The door underneath remains open.
    for (int End : {-1, 1})
        for (int Band = 0; Band < 9; ++Band)
            Block({End * X, 0, H + (Band + .5) * Peak / 9.},
                  {17, 2 * Y * (1. - (Band + .5) / 9.), Peak / 9. + 2}, Plaster);
    if (!bWarehouse)
    {
        Piece(TEXT("FarmBrick"), FVector(-X * .48, Y * .43, H + Peak * .7),
              {55, 62, Peak + 100}, FColor::White, FRotator::ZeroRotator);
        Block({-X * .48, Y * .43, H + Peak * 1.2 + 51.}, {67, 74, 10}, Roof);
        Block({X + 57, 0, 6}, {105, 195, 12}, FColor(119, 116, 106));
        if (Style == 1)
        {
            Piece(TEXT("ClayRoof"), {X + 75, 0, 247}, {173, 315, 12}, Roof, FRotator(-11, 0, 0));
            for (int End : {-1, 1})
                Block({X + 145, End * 146., 114}, {10, 10, 228}, Trim);
        }
    }
    Block({-X * .63, -Y * .52, 47}, {125, 84, 94}, Trim);
    Block({-X * .63, -Y * .52, 97}, {144, 98, 7}, FColor(163, 143, 117));
    Block({-X * .55, Y * .6, 66}, {92, 47, 132}, FColor(104, 96, 73));
}

void ABRArena::BuildWall()
{
    constexpr int N = 128;
    TArray<FVector> V, Normals;
    TArray<int32> Indices;
    TArray<FVector2D> UV;
    TArray<FLinearColor> Colours;
    TArray<FProcMeshTangent> Tangents;
    for (int I = 0; I <= N; ++I)
    {
        const double T = 2 * PI * I / N;
        const FVector Face(FMath::Cos(T), FMath::Sin(T), 0);
        constexpr double Heights[] = {-150., 300., 2400., 6500., 11200.};
        constexpr float Opacities[] = {.48f, .39f, .24f, .10f, 0.f};
        constexpr int Layers = UE_ARRAY_COUNT(Heights);
        for (int J = 0; J < Layers; ++J)
        {
            V.Add(Face * 100.0 + FVector(0, 0, Heights[J]));
            Normals.Add(Face);
            UV.Add({static_cast<double>(I) / N, static_cast<double>(J) / (Layers - 1)});
            Colours.Add(FLinearColor(1, 1, 1, Opacities[J]));
            Tangents.Add(FProcMeshTangent(-Face.Y, Face.X, 0));
            if (I < N && J + 1 < Layers)
            {
                const int A = I * Layers + J;
                Indices.Append({A, A + 1, A + Layers, A + Layers, A + 1, A + Layers + 1});
            }
        }
    }
    Wall->CreateMeshSection_LinearColor(0, V, Indices, Normals, UV, Colours, Tangents, false);
    if (auto *Mat =
            LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_BlueEdge.M_BlueEdge")))
        Wall->SetMaterial(0, Mat);
    Wall->SetVisibility(false);
}

void ABRArena::BeginPlay()
{
    Super::BeginPlay();
    BuildLandscape();
    Shape(TEXT("Road"), {0, 0, 2}, {96000, 830, 5}, FColor(95, 93, 84));
    for (int X = -45000; X <= 45000; X += 1500)
        Shape(TEXT("Cube"), {static_cast<double>(X), 0, 6}, {380, 14, 3}, FColor(194, 187, 153),
              FRotator::ZeroRotator, false);
    House({-9000, 2300, 6}, false);
    House({-7000, 2600, 6}, false);
    House({-6500, -2800, 6}, false);
    House({7000, -2200, 6}, true);
    // The two streets flank the east road. The tower and the first blue crossing stay visible between them.
    int32 CottageNumber = 0;
    for (const FVector Cottage : {FVector(21800, 1900, 0), FVector(23200, -1650, 0),
                                 FVector(24900, 2700, 0), FVector(27600, -2450, 0),
                                 FVector(30300, 2050, 0), FVector(33300, -2850, 0)})
    {
        const double Side = Cottage.Y > 0 ? 1. : -1.;
        House(Cottage, false, ++CottageNumber % 3, -Side * 90.);
        for (int Post = 0; Post < 7; ++Post)
            Shape(TEXT("Cube"), Cottage + FVector(-530 + 120 * Post, -Side * 590., 55.),
                  {14, 14, 110}, FColor(103, 91, 70));
        for (int Height : {42, 84})
            Shape(TEXT("Cube"), Cottage + FVector(-170., -Side * 590., Height),
                  {735, 10, 10}, FColor(118, 106, 79));
    }
    for (int X = 19800; X <= 31800; X += 3000)
    {
        Shape(TEXT("Cylinder"), {double(X), 840., 330.}, {19, 19, 660}, FColor(95, 81, 61));
        Shape(TEXT("Cube"), {double(X), 840., 625.}, {16, 180, 12}, FColor(89, 75, 57));
        for (int Side : {-1, 1})
        {
            Shape(TEXT("Cylinder"), {double(X), 840. + Side * 70., 639.}, {11, 11, 17}, FColor(138, 151, 140));
            if (X < 31800)
            {
                Shape(TEXT("Cube"), {X + 750., 840. + Side * 70., 620.}, {1502, 2.5, 2.5},
                      FColor(63, 67, 65), FRotator(-1.8, 0, 0), false);
                Shape(TEXT("Cube"), {X + 2250., 840. + Side * 70., 620.}, {1502, 2.5, 2.5},
                      FColor(63, 67, 65), FRotator(1.8, 0, 0), false);
            }
        }
    }
    Shape(TEXT("Cube"), {7100, -4700, 3}, {4800, 3300, 7}, FColor(154, 150, 131));
    for (const FVector2D Spot : {FVector2D(3080, 5440), FVector2D(4000, 3990), FVector2D(4650, 5540)})
    {
        // Seat the stones on the same triangulated surface the characters actually walk on.
        const FVector OnRise = Ground(FVector(Spot.X, Spot.Y, TerrainHeight(Spot.X, Spot.Y)));
        Shape(TEXT("Stone"), OnRise + FVector(0, 0, 68), {320, 235, 240}, FColor(107, 105, 93),
              FRotator(11, Spot.Y * .1, 14));
    }
    for (int S = 0; S < 10; ++S)
    {
        auto P = BRGeometry::Start(S, 0);
        P.Z = 0;
        P += FVector(-380, -730, 0);
        Shape(TEXT("Cube"), P + FVector(-420, 0, 120), {22, 720, 240}, FColor(134, 118, 93));
        Shape(TEXT("Cube"), P + FVector(-210, -350, 120), {440, 22, 240}, FColor(134, 118, 93));
        Shape(TEXT("Cube"), P + FVector(-190, 0, 250), {480, 740, 25}, FColor(114, 98, 75));
    }
    // A water tower on the east road gives players a fixed landmark for the first crossing.
    const FVector& Tower = WaterTower;
    for (const int X : {-1, 1})
        for (const int Y : {-1, 1})
            Shape(TEXT("Cube"), Tower + FVector(X * 160, Y * 160, 420), {28, 28, 840},
                  FColor(90, 69, 48));
    Shape(TEXT("Cylinder"), Tower + FVector(0, 0, 940), {500, 500, 220}, FColor(133, 153, 153));
    Shape(TEXT("Cone"), Tower + FVector(0, 0, 1090), {525, 525, 90}, FColor(100, 90, 78));
    FRandomStream Rng(137114);
    // Small stands follow the lower slopes. Individual trees also break up
    // the skyline, and a few orchard trees frame the cottages from the road.
    const FVector2D Groves[] = {{35200, 7200}, {36200, -6100}, {28900, -7600},
                                {22700, 6400}, {7200, 17400}, {-33000, -19700},
                                {-16000, 20500}, {41500, 13600}};
    for (int I = 0; I < 1020; ++I)
    {
        FVector P(Rng.FRandRange(-54500, 54500), Rng.FRandRange(-51000, 51000), 0);
        if (I >= 640)
        {
            const auto &Grove = Groves[I % UE_ARRAY_COUNT(Groves)];
            const double Angle = Rng.FRandRange(0.f, 2.f * PI);
            const double Radius = 3300. * FMath::Sqrt(Rng.FRand());
            P.X = Grove.X + Radius * FMath::Cos(Angle);
            P.Y = Grove.Y + .64 * Radius * FMath::Sin(Angle);
        }
        if (FMath::Abs(P.Y) < 610 || (FMath::Abs(P.X) < 12500 && FMath::Abs(P.Y) < 6800))
            continue;
        bool NearStart = false;
        for (int S = 0; S < 10; ++S)
            if (FVector::DistSquared2D(P, BRGeometry::Start(S, 0)) < FMath::Square(1300.))
                NearStart = true;
        if (NearStart)
            continue;
        if (P.X > 20500 && P.X < 34000 && FMath::Abs(P.Y) < 4800)
            continue;
        P.Z = TerrainHeight(P.X, P.Y);
        const float H = Rng.FRandRange(620, 1390);
        Shape(I % 3 ? TEXT("Birches") : TEXT("Maples"), P, FVector(H), FColor::White,
              FRotator(0, Rng.FRandRange(0.f, 360.f), 0), false);
        // A simple trunk retains predictable collision while the leaf cards remain passable.
        Shape(TEXT("Cylinder"), P + FVector(0, 0, H * .15), {29, 29, H * .30}, FColor(86, 70, 51));
    }
    if (GetNetMode() != NM_DedicatedServer)
    {
        BuildSky();
        // The road edge is worn bare. Low clumps grow on the verges and on open slopes.
        for (int32 Patch = 0; Patch < 1090; ++Patch)
        {
            const bool Village = Patch < 500, RoadMeadow = Patch >= 790;
            const bool Verge = Village || RoadMeadow;
            const double X = Village ? Rng.FRandRange(17500.f, 34400.f) :
                RoadMeadow ? Rng.FRandRange(-13400.f, 17500.f) : Rng.FRandRange(-38500.f, 39000.f);
            const double Y = Verge ? ((Patch % 2 ? 1. : -1.) * Rng.FRandRange(540.f, 3040.f))
                                   : Rng.FRandRange(-36000.f, 36000.f);
            if (FMath::Abs(Y) < 505. || (!Verge && FMath::Abs(Y) < 6800.))
                continue;
            if (Verge)
            {
                // Keep the house footprints, porches and front paths clear.
                bool InGarden = false;
                for (const FVector2D Garden : {FVector2D(-9000, 2300), FVector2D(-7000, 2600),
                                               FVector2D(-6500, -2800), FVector2D(7000, -2200),
                                               FVector2D(21800, 1900), FVector2D(23200, -1650),
                                               FVector2D(24900, 2700), FVector2D(27600, -2450),
                                               FVector2D(30300, 2050), FVector2D(33300, -2850)})
                    if (FMath::Abs(X - Garden.X) < 690. && FMath::Abs(Y - Garden.Y) < 870.)
                        InGarden = true;
                if (InGarden)
                    continue;
            }
            for (int32 Stem = 0; Stem < 5; ++Stem)
            {
                const double Px = X + Rng.FRandRange(-180.f, 180.f);
                const double Py = Y + Rng.FRandRange(-75.f, 75.f);
                if (FMath::Abs(Py) < 454.)
                    continue;
                const float Size = Rng.FRandRange(40.f, 93.f);
                Shape(TEXT("VergeTuft"), {Px, Py, TerrainHeight(Px, Py)}, FVector(Size), FColor::White,
                      FRotator(0, Rng.FRandRange(0.f, 360.f), 0), false);
            }
        }
        auto *Sun = GetWorld()->SpawnActor<ADirectionalLight>(ADirectionalLight::StaticClass(),
                                                              FVector(0), FRotator(-21, -32, 0));
        if (Sun)
        {
            auto *Light = Cast<UDirectionalLightComponent>(Sun->GetLightComponent());
            Light->SetMobility(EComponentMobility::Movable);
            Light->SetIntensity(3.35);
            Light->SetLightColor(FLinearColor(1.0f, .95f, .84f));
            Light->SetAtmosphereSunLight(true);
        }
        auto *Air = NewObject<USkyAtmosphereComponent>(this);
        AddInstanceComponent(Air);
        Air->SetupAttachment(RootComponent);
        Air->RegisterComponent();
        auto *Sky = GetWorld()->SpawnActor<ASkyLight>();
        if (Sky)
        {
            Sky->GetLightComponent()->SetMobility(EComponentMobility::Movable);
            Sky->GetLightComponent()->SetIntensity(.93);
            Sky->GetLightComponent()->RecaptureSky();
        }
        auto *Haze = GetWorld()->SpawnActor<AExponentialHeightFog>();
        if (Haze)
            Haze->GetComponent()->SetFogDensity(.009f);
        BuildWall();
    }
}

FVector ABRArena::Ground(FVector At, double SearchAbove) const
{
    FHitResult Hit;
    const FCollisionObjectQueryParams Floors(ECC_WorldStatic);
    if (GetWorld()->LineTraceSingleByObjectType(Hit, At + FVector(0, 0, SearchAbove),
                                                At - FVector(0, 0, 6000), Floors))
        return Hit.ImpactPoint;
    return At;
}

void ABRArena::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    const auto *State = GetWorld()->GetGameState<ABRState>();
    if (!State || State->Phase != EBRPhase::Playing)
    {
        Wall->SetVisibility(false);
        return;
    }
    const auto Zone = Dinner::WallAt(State->GetServerWorldTimeSeconds() - State->StartSeconds);
    Wall->SetVisibility(!Zone.Closed);
    Wall->SetRelativeLocation({Zone.Current.X * 100, Zone.Current.Y * 100, 0});
    Wall->SetRelativeScale3D({Zone.Current.Radius, Zone.Current.Radius, 1});
}
