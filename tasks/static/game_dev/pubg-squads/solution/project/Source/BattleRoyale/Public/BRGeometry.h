#pragma once

#include "CoreMinimal.h"

class UStaticMeshComponent;
class USceneComponent;
class AActor;

namespace BRGeometry
{
/** Create a visible engine primitive under Parent, with dimensions expressed in centimetres. */
UStaticMeshComponent *Part(AActor *Owner, USceneComponent *Parent, const FString &Name,
                           const TCHAR *Shape, FVector Location, FVector Dimensions,
                           FLinearColor Colour, bool Collision = false,
                           FRotator Rotation = FRotator::ZeroRotator);
/** Apply a flat PBR material to an existing built-in primitive. */
void Tint(UStaticMeshComponent *Mesh, FLinearColor Colour);
/** Attach a cooked dinner mesh with its authored UVs, material slots and floor or hand pivot. */
UStaticMeshComponent *DinnerProp(AActor *Owner, USceneComponent *Parent, const TCHAR *Name, FVector Location);
/** Attach the shared exterior equipment mesh to a hand or to a ground pickup. */
UStaticMeshComponent *WeaponProp(AActor *Owner, USceneComponent *Parent, int32 Kind, bool bOnGround);
/** Build the same sight on a rifle or at a loose pickup. Parts owns every generated mesh. */
void AddSight(AActor *Owner, USceneComponent *Parent, int32 Kind, bool bMounted,
              TArray<TObjectPtr<UStaticMeshComponent>> &Parts);
/** Attach fitted clothing to the scout or lay the same mesh at its ground anchor. */
UStaticMeshComponent *Wearable(AActor *Owner, USceneComponent *Parent, int32 Kind, bool OnGround);
/** Find one of the ten protected squad starting sites in world centimetres. */
FVector Start(int32 Squad, int32 Seat);
/** Readable names for the items lying on the map or in a body. */
FString ItemName(int32 Kind);
/** Compute the visual identity of an item for map equipment and inventory. */
FLinearColor ItemColour(int32 Kind);
} // namespace BRGeometry
