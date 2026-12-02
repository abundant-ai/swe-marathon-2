#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"
#include "SquadView.generated.h"

/** Sample native player controllers, physical positions and nearby geometry during normal play. */
UCLASS()
class SQUADPLAYOBSERVE_API USquadView : public UTickableWorldSubsystem
{
    GENERATED_BODY()
  public:
    /** Load the optional per-client observation destination specified by the supervisor. */
    virtual void Initialize(FSubsystemCollectionBase &Collection) override;
    /** Send the current view, sampling faster for the short jump observation. */
    virtual void Tick(float DeltaSeconds) override;
    /** Identify this small sampling subsystem to the Unreal tick profiler. */
    virtual TStatId GetStatId() const override;

  private:
    FString Output;
    double NextSample = 0;
    bool bMeasureJump = false;
};
