#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "BRFeast.generated.h"
class UCameraComponent;
UCLASS()
class BATTLEROYALE_API ABRFeast : public AActor
{
    GENERATED_BODY()
  public:
    /** Build the dinner table and the camera shared by the winning survivors. */
    ABRFeast();
    /** Return the floor centre and inward orientation of one of the four chairs.
     * @param Index Clockwise seat assigned to this survivor by the server.
     * @return Chair frame in world space for both teleporting and posing a winner.
     */
    FTransform SeatFrame(int32 Index) const;
    virtual void BeginPlay() override;
    virtual void Tick(float Delta) override;

  private:
    UPROPERTY() TObjectPtr<UCameraComponent> Camera;
};
