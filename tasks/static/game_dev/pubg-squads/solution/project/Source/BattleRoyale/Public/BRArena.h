#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "BRArena.generated.h"

class UInstancedStaticMeshComponent;
class UProceduralMeshComponent;

UCLASS()
class BATTLEROYALE_API ABRArena : public AActor
{
    GENERATED_BODY()
  public:
    /** Replicate the arena identity while building its fixed scenery locally. */
    ABRArena();
    /** Centre of the water tower, shared by the village scenery and the player's map. */
    static const FVector WaterTower;
    /** Place shared landmarks and construct the movable blue wall once per world. */
    virtual void BeginPlay() override;
    /** Draw the current zone at the server's match time, including on a second playthrough. */
    virtual void Tick(float DeltaSeconds) override;
    /** Add one reusable piece of scenery with centre, size and orientation in Unreal units. */
    void Shape(const TCHAR *Mesh, FVector At, FVector Size, FColor Colour,
               FRotator Rot = FRotator::ZeroRotator, bool bSolid = true);
    /** Ground the actor at this horizontal position by querying the same collision players meet. */
    FVector Ground(FVector At, double SearchAbove = 250.0) const;

    /** Measure the rolling field surface in centimetres at the specified world location. */
    static double TerrainHeight(double X, double Y);

  private:
    UPROPERTY() TMap<FString, TObjectPtr<UInstancedStaticMeshComponent>> Batches;
    UPROPERTY() TObjectPtr<UProceduralMeshComponent> Wall;
    UPROPERTY() TObjectPtr<UProceduralMeshComponent> Terrain;
    /** Build the same walkable landscape and vertex normals on every client. */
    void BuildLandscape();
    /** Draw the photographed evening sky above the surrounding hills. */
    void BuildSky();
    /** Build one enterable house around an unobstructed front entrance and two windows. */
    void House(FVector At, bool bWarehouse, int32 Style = 0, double Yaw = 0.);
    /** Assemble the open, two-sided vertical ring used for the live boundary. */
    void BuildWall();
};
