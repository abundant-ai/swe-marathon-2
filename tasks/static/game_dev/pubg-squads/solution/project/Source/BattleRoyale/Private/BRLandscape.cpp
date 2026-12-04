#include "BRArena.h"
#include "BRGeometry.h"
#include "Materials/MaterialInterface.h"
#include "ProceduralMeshComponent.h"

double ABRArena::TerrainHeight(double X, double Y)
{
    // The east road, the existing village and the ten squad clearings occupy the valley floor.
    const double RoadClearance = FMath::Max(FMath::Abs(Y) - 6300., FMath::Abs(X) - 34500.);
    double Fade = FMath::SmoothStep(0., 4100., RoadClearance);
    // The short walkable ridge rises out of the central field, clear of the road and buildings.
    const double Along = (X - 3300.) / 4900., Across = (Y - 4700.) / 2800.;
    const double CentralRidge = 1160. * FMath::SmoothStep(0., 1., 1. - Along * Along - Across * Across);
    if (Fade <= 0.)
        return CentralRidge;
    for (int32 Squad = 0; Squad < 10; ++Squad)
    {
        const FVector Start = BRGeometry::Start(Squad, 0);
        const double Gap = FVector2D::Distance({X, Y}, {Start.X, Start.Y});
        Fade = FMath::Min(Fade, FMath::SmoothStep(1700., 4500., Gap));
    }
    const auto Rise = [X, Y](double Cx, double Cy, double Rx, double Ry, double Height)
    {
        const double U = (X - Cx) / Rx, V = (Y - Cy) / Ry;
        return Height * FMath::Exp(-1.9 * (U * U + V * V));
    };
    const double Hills = Rise(46600., 9000., 15400., 19400., 7600.)
                       + Rise(55700., -18000., 17500., 14300., 10200.)
                       + Rise(11500., 27700., 11200., 14500., 4500.)
                       + Rise(-20700., 18000., 14200., 12800., 3400.)
                       + Rise(-34200., -22300., 18000., 11600., 4900.)
                       + Rise(12700., -27600., 18200., 10500., 3650.);
    const double Detail = 120. * FMath::Sin(X / 3900. + Y / 6100.)
                        + 78. * FMath::Cos(X / 1700. - Y / 4100.);
    const double Shoulder = FMath::PerlinNoise2D(FVector2D(X, Y) / 5200.) * 610.
                          + FMath::PerlinNoise2D(FVector2D(X, Y) / 1900.) * 105.;
    return CentralRidge + Fade * FMath::Max(0., Hills + Detail + FMath::Clamp(Hills / 2500., 0., 1.) * Shoulder);
}

void ABRArena::BuildLandscape()
{
    constexpr int32 Cells = 132;
    constexpr double Step = 1000., Edge = Cells * Step / 2.;
    TArray<FVector> Vertices, Normals;
    TArray<int32> Faces;
    TArray<FVector2D> UV;
    TArray<FLinearColor> Colours;
    TArray<FProcMeshTangent> Tangents;
    Vertices.Reserve((Cells + 1) * (Cells + 1));
    Faces.Reserve(6 * Cells * Cells);
    for (int32 Row = 0; Row <= Cells; ++Row)
        for (int32 Col = 0; Col <= Cells; ++Col)
        {
            const double X = Col * Step - Edge, Y = Row * Step - Edge;
            Vertices.Emplace(X, Y, TerrainHeight(X, Y));
            const double Dx = (TerrainHeight(X + 50., Y) - TerrainHeight(X - 50., Y)) / 100.;
            const double Dy = (TerrainHeight(X, Y + 50.) - TerrainHeight(X, Y - 50.)) / 100.;
            Normals.Add(FVector(-Dx, -Dy, 1.).GetSafeNormal());
            UV.Emplace(X / 350., Y / 350.);
            const double Meadow = FMath::Clamp(.48 + .82 * FMath::PerlinNoise2D(FVector2D(X + 1300., Y) / 3400.), 0., 1.);
            const FLinearColor Pasture(.31f, .55f, .28f), DrySlope(.77f, .73f, .55f);
            Colours.Add(FMath::Lerp(Pasture, DrySlope, static_cast<float>(Meadow)));
            if (Row < Cells && Col < Cells)
            {
                const int32 A = Row * (Cells + 1) + Col, B = A + 1, C = A + Cells + 1;
                Faces.Append({A, C, B, B, C, C + 1});
            }
        }
    Terrain->CreateMeshSection_LinearColor(0, Vertices, Faces, Normals, UV, Colours, Tangents, true);
    Terrain->SetMaterial(0, LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_Field.M_Field")));
}

void ABRArena::BuildSky()
{
    // Project the sky photograph at its measured elevation. The sun is behind
    // the village as seen by a player travelling east along the road.
    auto *Dome = NewObject<UProceduralMeshComponent>(this, TEXT("EveningClouds"));
    AddInstanceComponent(Dome);
    Dome->SetupAttachment(RootComponent);
    Dome->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Dome->SetCanEverAffectNavigation(false);
    Dome->SetCastShadow(false);
    Dome->RegisterComponent();
    TArray<FVector> Vertices, Normals;
    TArray<int32> Indices;
    TArray<FVector2D> UV;
    TArray<FLinearColor> Colours;
    TArray<FProcMeshTangent> Tangents;
    constexpr int32 Segments = 64, Rows = 16;
    for (int32 Row = 0; Row <= Rows; ++Row)
    {
        const double Elevation = FMath::DegreesToRadians(-9. + 98.95 * Row / Rows);
        for (int32 Col = 0; Col <= Segments; ++Col)
        {
            const double U = double(Col) / Segments;
            const double Azimuth = 2. * PI * U + FMath::DegreesToRadians(-65.);
            const FVector Direction(FMath::Cos(Elevation) * FMath::Cos(Azimuth),
                                    FMath::Cos(Elevation) * FMath::Sin(Azimuth), FMath::Sin(Elevation));
            Vertices.Add(Direction * 750000.);
            Normals.Add(-Direction);
            UV.Emplace(U, .5 - Elevation / PI);
            if (Row < Rows && Col < Segments)
            {
                const int32 A = Row * (Segments + 1) + Col, B = A + Segments + 1;
                Indices.Append({A, A + 1, B, B, A + 1, B + 1});
            }
        }
    }
    Dome->CreateMeshSection_LinearColor(0, Vertices, Indices, Normals, UV, Colours, Tangents, false);
    Dome->SetMaterial(0, LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_EveningSky.M_EveningSky")));
}
