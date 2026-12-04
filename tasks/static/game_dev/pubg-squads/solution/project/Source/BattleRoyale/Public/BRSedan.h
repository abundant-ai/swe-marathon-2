#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "BRSedan.generated.h"

class ABRFighter;
class UBoxComponent;
UCLASS()
class BATTLEROYALE_API ABRSedan : public AActor
{
    GENERATED_BODY()
  public:
    /** Create the colliding vehicle hull with replicated movement. */
    ABRSedan();
    /** Construct the body, windows and wheels for local rendering. */
    virtual void BeginPlay() override;
    /** Move the car on the host and stop it when its sweep reaches solid scenery. */
    virtual void Tick(float Delta) override;
    /** Register the driver association for observers. */
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    /** Seat one living player in this stopped or vacant car. */
    bool Enter(ABRFighter *Player);
    /** Return the seated character to nearby walkable, unobstructed ground. */
    bool Leave();
    /** Validate and remember the most recent inputs from the current driver. */
    void Steer(ABRFighter *Player, float Forward, float Turn, bool bBrake);
    UPROPERTY(Replicated) TObjectPtr<ABRFighter> Driver;

  private:
    UPROPERTY() TObjectPtr<UBoxComponent> Hull;
    float Throttle = 0, Wheel = 0, Speed = 0;
    bool Brake = false;
    double InputTime = 0;
};
