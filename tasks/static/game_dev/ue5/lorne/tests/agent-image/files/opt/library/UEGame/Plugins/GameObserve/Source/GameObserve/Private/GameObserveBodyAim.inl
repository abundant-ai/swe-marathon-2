// Generic body target for real-input aiming; explicit trace aim offsets take precedence at the caller.
#include "GameFramework/Actor.h"
#include "GameFramework/Character.h"
#include "GameFramework/Pawn.h"
#include "Components/CapsuleComponent.h"
#include "Components/PrimitiveComponent.h"
#include "Components/SkeletalMeshComponent.h"

static bool TO_ActorBodyAimPoint(AActor* Actor,FVector& Point)
{
 if(!IsValid(Actor))return false;
 // Character's capsule is its gameplay collision body; attachments and large trigger volumes cannot inflate it.
 if(ACharacter* Character=Cast<ACharacter>(Actor))if(UCapsuleComponent* Capsule=Character->GetCapsuleComponent()){
  Point=Capsule->GetComponentLocation();return true;
 }
 if(UPrimitiveComponent* Root=Cast<UPrimitiveComponent>(Actor->GetRootComponent()))if(Root->IsCollisionEnabled()){
  Point=Root->Bounds.Origin;return true;
 }
 TArray<USkeletalMeshComponent*> Meshes;Actor->GetComponents(Meshes);
 for(USkeletalMeshComponent* Mesh:Meshes)if(Mesh&&Mesh->IsCollisionEnabled()&&Mesh->GetPhysicsAsset()){
  Point=Mesh->Bounds.Origin;return true;
 }
 // Rootless custom pawns/actors: prefer the colliding primitive nearest their origin, then the smaller body.
 TArray<UPrimitiveComponent*> Bodies;Actor->GetComponents(Bodies);UPrimitiveComponent* Best=nullptr;
 double BestDistance=0,BestVolume=0;
 for(UPrimitiveComponent* Body:Bodies){
  if(!Body||!Body->IsCollisionEnabled()||Body->Bounds.BoxExtent.IsNearlyZero())continue;
  const double Distance=FVector::DistSquared(Body->Bounds.Origin,Actor->GetActorLocation());
  const FVector Extent=Body->Bounds.BoxExtent;const double Volume=Extent.X*Extent.Y*Extent.Z;
  if(!Best||Distance<BestDistance||(Distance==BestDistance&&Volume<BestVolume)){Best=Body;BestDistance=Distance;BestVolume=Volume;}
 }
 if(Best){Point=Best->Bounds.Origin;return true;}
 Point=Actor->GetActorLocation();return false;
}
