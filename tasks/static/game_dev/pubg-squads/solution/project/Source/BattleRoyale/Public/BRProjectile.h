#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "BRProjectile.generated.h"
class ABRFighter;
class UStaticMeshComponent;

USTRUCT()
struct FBRFlight
{
    GENERATED_BODY()
    UPROPERTY() FVector_NetQuantize10 Origin;
    UPROPERTY() FVector_NetQuantize10 Velocity;
    UPROPERTY() float Gravity = 0;
    UPROPERTY() double Epoch = 0;
    UPROPERTY() int32 Kind = -1;
};

USTRUCT()
struct FBRContact
{
    GENERATED_BODY()
    UPROPERTY() FVector_NetQuantize10 Point;
    UPROPERTY() FVector_NetQuantizeNormal Normal;
    UPROPERTY() bool bHit = false;
    UPROPERTY() bool bPlayer = false;
    UPROPERTY() float FlightSeconds = 0;
};

UCLASS()
class BATTLEROYALE_API ABRProjectile : public AActor
{
    GENERATED_BODY()
  public:
    /** Keep launch and contact in replicated state so a close hit survives the initial network update. */
    ABRProjectile();
    virtual void BeginPlay() override;
    virtual void Tick(float Delta) override;
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    /** Begin the server flight at the posed world muzzle and replicate that origin.
     * @param From Character that owns the shot.
     * @param Aim Existing world aim direction from the barrel.
     * @param Kind Equipped item at launch.
     * @param Obstruction First surface between the character and the muzzle, if the prop crosses cover.
     */
    void Launch(ABRFighter *From, FVector Aim, int32 Kind, const FHitResult* Obstruction);
  private:
    UPROPERTY() TObjectPtr<ABRFighter> Shooter;
    UPROPERTY(ReplicatedUsing=ShowFlight) FBRFlight Flight;
    UPROPERTY(ReplicatedUsing=ShowContact) FBRContact Contact;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> Tracer;
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> Flecks;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> Spray;
    UPROPERTY() TObjectPtr<class UMaterialInstanceDynamic> SprayMaterial;
    TArray<FVector> Scatter;
    double SimulatedTime = 0;
    double EffectStart = -1;
    TOptional<double> FirstDrawTime;
    FTransform DisplayMuzzle = FTransform::Identity;
    bool bHasDisplayMuzzle = false;
    bool bTracerFinished = false;
    bool bReachedContact = false;
    /** Return this world's shared match clock for a late arriving observer. */
    double MatchTime() const;
    /** Evaluate the same constant acceleration path for rendering and server sweeps. */
    FVector Position(double Age) const;
    /** Prepare the streak after launch replication, including shots with an initial hit. */
    UFUNCTION() void ShowFlight();
    /** Position the streak between its visible tail and head for this frame.
     * @param Age Elapsed match seconds since the authoritative launch.
     */
    void DrawTracer(double Age);
    /** Join the barrel visible to this camera to the shared flight path near launch.
     * @param Seconds Sample time along the shot, clipped to the confirmed contact.
     * @return World position of a streak endpoint.
     */
    FVector DisplayPosition(double Seconds) const;
    /** Present dust or a green puff at the first surface confirmed by the server. */
    UFUNCTION() void ShowContact();
    /** Resolve one swept collision, including the existing game-area effect for a rocket. */
    void Arrive(const FHitResult &Hit);
};
