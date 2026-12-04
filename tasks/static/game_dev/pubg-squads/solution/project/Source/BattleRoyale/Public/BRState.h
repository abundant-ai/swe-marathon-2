#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameStateBase.h"
#include "BRState.generated.h"

class ABRFeast;

UENUM()
enum class EBRPhase : uint8
{
    Lobby,
    Countdown,
    Playing,
    Result
};

USTRUCT()
struct FBRSeat
{
    GENERATED_BODY()
    UPROPERTY() FString Identity;
    UPROPERTY() FString Label;
    UPROPERTY() int32 Squad = -1;
    UPROPERTY() bool bReady = false;
    UPROPERTY() bool bAlive = false;
    UPROPERTY() bool bConnected = true;
};

USTRUCT()
struct FBRStack
{
    GENERATED_BODY()
    UPROPERTY() int32 Kind = -1;
    UPROPERTY() int32 Quantity = 0;
    UPROPERTY() bool bFullAuto = false;
    UPROPERTY() int32 Sight = -1;
};

USTRUCT()
struct FBRPack
{
    GENERATED_BODY()
    UPROPERTY() FBRStack First;
    UPROPERTY() FBRStack Second;
    UPROPERTY() int32 Heavy = 0;
    UPROPERTY() int32 Light = 0;
    UPROPERTY() int32 Rockets = 0;
    UPROPERTY() int32 Helmet = 0;
    UPROPERTY() int32 Vest = 0;
    UPROPERTY() int32 Active = 0;
    UPROPERTY() bool bReloading = false;
};

UCLASS()
class BATTLEROYALE_API ABRState : public AGameStateBase
{
    GENERATED_BODY()
  public:
    /** Register the public match facts each independently connected client receives. */
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    UPROPERTY(Replicated) TArray<FBRSeat> Roster;
    UPROPERTY(Replicated) EBRPhase Phase = EBRPhase::Lobby;
    UPROPERTY(Replicated) int32 Winner = -1;
    UPROPERTY(Replicated) int32 Round = 0;
    UPROPERTY(Replicated) double StartSeconds = 0;
    UPROPERTY(Replicated) double CountdownEnd = 0;
    UPROPERTY(Replicated) double ResultSeconds = 0;
    /** Camera and table for the shared victory scene once the winning squad is settled. */
    UPROPERTY(Replicated) TObjectPtr<ABRFeast> Feast;
    UPROPERTY(Replicated) bool bRoom = false;
    /** Find the current or eliminated squad member's public roster entry. */
    const FBRSeat *Seat(const FString &Id) const;
};
