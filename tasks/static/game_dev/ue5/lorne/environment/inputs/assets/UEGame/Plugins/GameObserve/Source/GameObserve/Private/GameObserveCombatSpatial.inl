// Opt-in fight policy. Read collision/navigation facts; all actions remain ordinary input.
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "NavigationSystem.h"
struct FTO_FightSpatialOptions
{
 bool PreferVisible=false,RequireLOS=false,HasVertical=false;
 double VerticalTolerance=0;
 FString AimKey,AimStateKey;
 bool Active() const{return PreferVisible||RequireLOS||HasVertical||!AimKey.IsEmpty();}
};
static bool TO_ReadFightSpatial(const TSharedPtr<FJsonObject>& Spec,FTO_FightSpatialOptions& Out,FString& Reason)
{
 for(const TCHAR* Name:{TEXT("prefer_visible"),TEXT("require_line_of_sight")})if(Spec->HasField(Name)){
  const auto Value=Spec->TryGetField(Name);if(!Value.IsValid()||Value->Type!=EJson::Boolean){Reason=TEXT("invalid_fight_visibility");return false;}
  if(FCString::Strcmp(Name,TEXT("prefer_visible"))==0)Out.PreferVisible=Value->AsBool();else Out.RequireLOS=Value->AsBool();
 }
 if(Spec->HasField(TEXT("vertical_tolerance"))){const auto Value=Spec->TryGetField(TEXT("vertical_tolerance"));if(!Value.IsValid()||Value->Type!=EJson::Number||!FMath::IsFinite(Value->AsNumber())||Value->AsNumber()<0){Reason=TEXT("invalid_vertical_tolerance");return false;}Out.HasVertical=true;Out.VerticalTolerance=Value->AsNumber();}
 for(const TCHAR* Name:{TEXT("aim_key"),TEXT("aim_state_key")})if(Spec->HasField(Name)){
  const auto Value=Spec->TryGetField(Name);if(!Value.IsValid()||Value->Type!=EJson::String||Value->AsString().IsEmpty()){Reason=TEXT("invalid_fight_aim");return false;}
  if(FCString::Strcmp(Name,TEXT("aim_key"))==0)Out.AimKey=Value->AsString();else Out.AimStateKey=Value->AsString();
 }
 if(!Out.AimStateKey.IsEmpty()&&Out.AimKey.IsEmpty()){Reason=TEXT("invalid_fight_aim");return false;}
 return true;
}
static FVector TO_FightDesiredAim(AActor* Target,const TSharedPtr<FJsonObject>& Spec)
{
 FVector Point=Target->GetActorLocation();TO_ActorBodyAimPoint(Target,Point);
 bool Root=false;Spec->TryGetBoolField(TEXT("aim_at_root"),Root);const TArray<TSharedPtr<FJsonValue>>* Offset=nullptr;
 if(Spec->TryGetArrayField(TEXT("aim_offset"),Offset)&&Offset->Num()>=3)Point=Target->GetActorTransform().TransformPosition(FVector((*Offset)[0]->AsNumber(),(*Offset)[1]->AsNumber(),(*Offset)[2]->AsNumber()));
 else if(Root)Point=Target->GetActorLocation();return Point;
}
static bool TO_FightCameraClear(UWorld* World,APlayerController* PC,AActor* Target,const FVector& Point)
{
 if(!World||!PC||!IsValid(Target)||Target->GetWorld()!=World||Target->IsHidden())return false;
 APawn* Me=PC->GetPawn();if(!Me||Me->GetWorld()!=World)return false;
 FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);
 FCollisionQueryParams Query(SCENE_QUERY_STAT(GameObserveFightLOS),true);Query.AddIgnoredActor(Me);
 TArray<AActor*> Attached;Me->GetAttachedActors(Attached);Query.AddIgnoredActors(Attached);
 FHitResult Hit;return !World->LineTraceSingleByChannel(Hit,Eye,Point,ECC_Visibility,Query)||Hit.GetActor()==Target;
}
static bool TO_FightBodyVisible(UWorld* World,APlayerController* PC,AActor* Target)
{
 if(!IsValid(Target))return false;FVector Point;TO_ActorBodyAimPoint(Target,Point);return TO_FightCameraClear(World,PC,Target,Point);
}
static double TO_FightNavBodyOffset(APawn* Pawn)
{
 if(ACharacter* Character=Cast<ACharacter>(Pawn))if(UCapsuleComponent* Capsule=Character->GetCapsuleComponent())return Capsule->GetScaledCapsuleHalfHeight();
 return 0;
}
// Compare native layers in native coordinates: Recast polygons may sit above collision floors.
static bool TO_FightWaypointLayer(UWorld* World,APawn* Pawn,const FVector& Point,double Tolerance)
{
 if(Tolerance<0)return true;
 const double Offset=TO_FightNavBodyOffset(Pawn);const FVector Feet=Pawn->GetActorLocation()-FVector(0,0,Offset);
 double Step=0,Radius=100;if(ACharacter* Character=Cast<ACharacter>(Pawn)){
  if(Character->GetCharacterMovement())Step=Character->GetCharacterMovement()->MaxStepHeight;
  if(Character->GetCapsuleComponent())Radius=Character->GetCapsuleComponent()->GetScaledCapsuleRadius();
 }
 double Layer=Feet.Z;
 if(auto* Nav=FNavigationSystem::GetCurrent<UNavigationSystemV1>(World)){FNavLocation Current;if(Nav->ProjectPointToNavigation(Feet,Current,FVector(FMath::Max(10.0,Radius),FMath::Max(10.0,Radius),FMath::Max(100.0,Offset+Step))))Layer=Current.Location.Z;}
 return FMath::Abs(Point.Z-Layer)<=FMath::Max(Tolerance,Step);
}
