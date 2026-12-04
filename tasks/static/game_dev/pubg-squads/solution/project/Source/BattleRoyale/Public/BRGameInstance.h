#pragma once

#include "CoreMinimal.h"
#include "Engine/GameInstance.h"
#include "BRGameInstance.generated.h"

UCLASS()
class BATTLEROYALE_API UBRGameInstance : public UGameInstance
{
    GENERATED_BODY()
  public:
    /** Attach the room-error handler for this individual client. */
    virtual void Init() override;
    /** Remove the error handler before local shutdown. */
    virtual void Shutdown() override;
    /** Retain connection errors across the return to the main menu. */
    void NetworkFailure(UWorld *World, UNetDriver *Driver, ENetworkFailure::Type Kind,
                        const FString &Error);
    FString Notice;
    FString Address = TEXT("127.0.0.1:7777");
    FString Nickname;

  private:
    FDelegateHandle FailureHandle;
};
