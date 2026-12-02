#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "BRState.h"
#include "BRPickup.generated.h"

UCLASS()
class BATTLEROYALE_API ABRPickup : public AActor
{
    GENERATED_BODY()
  public:
    /** Create an independently replicated source of items at a ground anchor. */
    ABRPickup();
    /** Render the source at the authoritative anchor once it enters the game. */
    virtual void BeginPlay() override;
    /** Replicate the contents and revision together as part of the pickup actor's next update. */
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    /** Rebuild the visible mesh when world items are taken or exchanged. */
    UFUNCTION() void Refresh();
    UPROPERTY(ReplicatedUsing = Refresh) TArray<FBRStack> Contents;
    UPROPERTY(Replicated) int32 Revision = 0;
    UPROPERTY(ReplicatedUsing = Refresh) bool bBody = false;

  private:
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> Parts;
};
