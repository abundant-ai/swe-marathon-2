#include "BRGameInstance.h"

#include "Engine/Engine.h"
#include "Engine/World.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"

void UBRGameInstance::Init()
{
    Super::Init();
    Nickname =
        FString::Printf(TEXT("Player-%s"), *FGuid::NewGuid().ToString(EGuidFormats::Digits).Left(6));
    FParse::Value(FCommandLine::Get(), TEXT("-PlayerName="), Nickname);
    if (GEngine)
        FailureHandle = GEngine->OnNetworkFailure().AddUObject(this, &UBRGameInstance::NetworkFailure);
}

void UBRGameInstance::Shutdown()
{
    if (GEngine)
        GEngine->OnNetworkFailure().Remove(FailureHandle);
    Super::Shutdown();
}

void UBRGameInstance::NetworkFailure(UWorld *World, UNetDriver *Driver, ENetworkFailure::Type Kind,
                                     const FString &Error)
{
    if (World && World->GetGameInstance() != this)
        return;
    if (World && World->GetNetMode() == NM_ListenServer)
        return;
    Notice = Error.IsEmpty() ? TEXT("Lost connection to the room.") : Error;
}
