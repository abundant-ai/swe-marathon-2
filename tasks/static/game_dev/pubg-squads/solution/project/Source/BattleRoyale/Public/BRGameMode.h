#pragma once

#include "CoreMinimal.h"
#include "BRClient.h"
#include "GameFramework/GameModeBase.h"
#include "../Domain/Loot.h"
#include "../Domain/SquadRoom.h"
#include "BRGameMode.generated.h"

class ABRArena;
class ABRSedan;
class ABRPickup;
class ABRFighter;

struct FBRRuntimePlayer
{
    Dinner::Inventory Kit;
    double ReloadEnds = 0, NextFire = 0;
    bool bTriggerHeld = false;
    TWeakObjectPtr<ABRSedan> Vehicle;
};

UCLASS()
class BATTLEROYALE_API ABRGameMode : public AGameModeBase
{
    GENERATED_BODY()
  public:
    /** Select the player controller and state classes used by server and client. */
    ABRGameMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void PreLogin(const FString &Options, const FString &Address,
                          const FUniqueNetIdRepl &UniqueId, FString &ErrorMessage) override;
    /** Apply the submitted room nickname after Unreal assigns its platform default. */
    virtual FString InitNewPlayer(APlayerController *Player, const FUniqueNetIdRepl &UniqueId,
                                  const FString &Options, const FString &Portal) override;
    virtual void PostLogin(APlayerController *Player) override;
    virtual void Logout(AController *Player) override;
    virtual void HandleStartingNewPlayer_Implementation(APlayerController *Player) override;
    /** Validate a connected client's public input in the current lobby or active round. */
    void Input(ABRClient *Player, EBRInput Action, int32 Value, AActor *Target);
    /** Transfer one offered item after rechecking ownership, room phase, range and sight. */
    void Claim(ABRClient *Player, ABRPickup *Source, int32 Revision, int32 Index, int32 Slot);
    /** Forward driver input only when its sender owns the active seat. */
    void Drive(ABRClient *Player, float Forward, float Turn, bool Brake);
    /** Apply a damage event from a real simulated projectile in the active game world. */
    void Impact(ABRFighter *Victim, int32 Damage, ABRFighter *From, const FHitResult *Hit = nullptr);

  private:
    Dinner::SquadRoom Room;
    TMap<FString, FBRRuntimePlayer> Data;
    UPROPERTY() TMap<FString, FString> Names;
    UPROPERTY() TObjectPtr<ABRArena> Arena;
    UPROPERTY() TArray<TObjectPtr<AActor>> RoundObjects;
    std::set<Dinner::PlayerId> Deaths;
    int32 LastZoneSecond = 0;
    bool bIsRoom = false;
    double Now() const;
    /** Publish the frozen squad roster, readiness, and round clock after a transition. */
    void Publish();
    /** Populate all ten start sites, two vehicles and named landmark supplies. */
    void Start();
    /** Remove submitted actions and synchronize the survivor celebration. */
    void Finish();
    /** Clear the previous round's actors, bodies and inputs in preparation for a rematch. */
    void ResetMatch();
    /** Materialize a source at a reachable anchor, optionally marked as a body. */
    ABRPickup *SourceAt(FVector Location, const std::vector<Dinner::Stack> &Items, bool Body);
    /** Leave a player's exact loadout, disallow input and free their driver's seat. */
    void Drop(ABRClient *Player);
    /** Update the owning client's private loadout and nearby characters' visible selection. */
    void ShowKit(ABRClient *Player);
    /** Test the public looting distance and an unimpeded line from the foot to the source. */
    bool Reachable(ABRFighter *Actor, ABRPickup *Source) const;
    /** Resolve a shot with authoritative ammunition, geometry, and squad membership. */
    void Fire(ABRClient *Player);
};
