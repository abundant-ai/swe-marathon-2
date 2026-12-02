#include "SquadView.h"
#include "PawnFoot.h"

#include "Components/CapsuleComponent.h"
#include "Containers/StringConv.h"
#include "Components/PrimitiveComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/DemoNetDriver.h"
#include "Engine/GameInstance.h"
#include "Engine/NetConnection.h"
#include "Engine/NetDriver.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/Character.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerState.h"
#include "HAL/FileManager.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

#if PLATFORM_LINUX
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/time.h>
#include <unistd.h>
#endif

IMPLEMENT_MODULE(FDefaultModuleImpl, SquadPlayObserve);

namespace
{
/** Convert a physical position in Unreal centimetres to JSON numbers without rounding. */
TArray<TSharedPtr<FJsonValue>> Components(const FVector &Point)
{
    return {MakeShared<FJsonValueNumber>(Point.X), MakeShared<FJsonValueNumber>(Point.Y),
            MakeShared<FJsonValueNumber>(Point.Z)};
}
/** Send one complete UTF-8 observation to the supervisor's private Linux receiver. */
void PublishObservation(const FString &Endpoint, const FString &Data)
{
#if PLATFORM_LINUX
    sockaddr_un Address{};
    Address.sun_family = AF_UNIX;
    FTCHARToUTF8 Name(*Endpoint);
    if (Name.Length() >= static_cast<int32>(sizeof(Address.sun_path)))
        return;
    FMemory::Memcpy(Address.sun_path, Name.Get(), Name.Length());
    const int Fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (Fd < 0)
        return;
    const timeval Timeout{0, 40000};
    ::setsockopt(Fd, SOL_SOCKET, SO_SNDTIMEO, &Timeout, sizeof(Timeout));
    if (::connect(Fd, reinterpret_cast<sockaddr *>(&Address), sizeof(Address)) == 0)
    {
        FTCHARToUTF8 Payload(*Data);
        int32 Offset = 0;
        while (Offset < Payload.Length())
        {
            const auto Written = ::send(Fd, Payload.Get() + Offset, Payload.Length() - Offset, MSG_NOSIGNAL);
            if (Written <= 0)
                break;
            Offset += static_cast<int32>(Written);
        }
    }
    ::close(Fd);
#endif
}
} // namespace

void USquadView::Initialize(FSubsystemCollectionBase &Collection)
{
    Super::Initialize(Collection);
    FParse::Value(FCommandLine::Get(), TEXT("-SquadPlayObserve="), Output);
    bMeasureJump = FParse::Param(FCommandLine::Get(), TEXT("SquadMeasureJump"));
}

TStatId USquadView::GetStatId() const
{
    RETURN_QUICK_DECLARE_CYCLE_STAT(USquadView, STATGROUP_Tickables);
}

void USquadView::Tick(float)
{
    UWorld *World = GetWorld();
    const double Now = FPlatformTime::Seconds();
    if (Output.IsEmpty() || !World || !World->IsGameWorld() || Now < NextSample)
        return;
    NextSample = Now + (bMeasureJump ? .045 : .25);
    APlayerController *Local = World->GetFirstPlayerController();
    if (!Local || !Local->IsLocalController())
        return;
    // A dedicated, separate playback client may open one submitted UE recording.
    // Keep the once-only flag across the world travel triggered by PlayReplay.
    static bool bPlaybackRequested = false;
    if (!bPlaybackRequested && World->GetGameInstance() &&
        FParse::Param(FCommandLine::Get(), TEXT("SquadReviewReplay")))
    {
        bPlaybackRequested = true;
        const FString Dir = FPaths::Combine(FPaths::ProjectSavedDir(), TEXT("Demos"));
        IFileManager::Get().MakeDirectory(*Dir, true);
        if (IFileManager::Get().Copy(*FPaths::Combine(Dir, TEXT("Submitted.replay")),
                                     TEXT("/tmp/submitted.replay")) == COPY_OK)
            World->GetGameInstance()->PlayReplay(TEXT("Submitted"), World);
        return;
    }
    auto Frame = MakeShared<FJsonObject>();
    if (World->IsPlayingReplay())
        if (UDemoNetDriver *Replay = World->GetDemoNetDriver())
        {
            Frame->SetNumberField(TEXT("replay_seconds"), Replay->GetDemoCurrentTime());
            Frame->SetNumberField(TEXT("replay_duration"), Replay->GetDemoTotalTime());
        }
    static int64 ProcessSequence = 0;
    Frame->SetNumberField(TEXT("seq"), ++ProcessSequence);
    Frame->SetNumberField(TEXT("world_seconds"), World->GetTimeSeconds());
    Frame->SetNumberField(TEXT("net_mode"), static_cast<int32>(World->GetNetMode()));
    Frame->SetStringField(TEXT("map"), World->GetMapName());
    Frame->SetNumberField(TEXT("camera_yaw"), Local->GetControlRotation().Yaw);
    if (Local->PlayerState)
        Frame->SetStringField(TEXT("local_name"), Local->PlayerState->GetPlayerName());
    auto *Driver = World->GetNetDriver();
    if (Driver)
    {
        Frame->SetNumberField(TEXT("connected"), Driver->ClientConnections.Num());
        if (Driver->ServerConnection)
            Frame->SetStringField(TEXT("server"),
                                  Driver->ServerConnection->LowLevelGetRemoteAddress(true));
    }
    TArray<TSharedPtr<FJsonValue>> Roster;
    if (AGameStateBase *State = World->GetGameState())
        for (APlayerState *Player : State->PlayerArray)
        {
            if (!Player)
                continue;
            auto Row = MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("name"), Player->GetPlayerName());
            Row->SetNumberField(TEXT("id"), Player->GetPlayerId());
            Roster.Add(MakeShared<FJsonValueObject>(Row));
        }
    Frame->SetArrayField(TEXT("roster"), Roster);
    TArray<TSharedPtr<FJsonValue>> Pawns;
    for (TActorIterator<APawn> It(World); It; ++It)
    {
        APawn *Pawn = *It;
        if (!IsValid(Pawn) || !Pawn->GetPlayerState())
            continue;
        auto Row = MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("name"), Pawn->GetPlayerState()->GetPlayerName());
        Row->SetBoolField(TEXT("own"), Pawn == Local->GetPawn());
        Row->SetArrayField(TEXT("centre"), Components(Pawn->GetActorLocation()));
        Row->SetArrayField(TEXT("velocity"), Components(Pawn->GetVelocity()));
        FVector Foot;
        if (ObservePawnFoot(Pawn, Foot))
            Row->SetArrayField(TEXT("foot"), Components(Foot));
        if (const ACharacter* Character = Cast<ACharacter>(Pawn))
            Row->SetBoolField(TEXT("crouched"), Character->bIsCrouched);
        Pawns.Add(MakeShared<FJsonValueObject>(Row));
    }
    Frame->SetArrayField(TEXT("pawns"), Pawns);
    TArray<TSharedPtr<FJsonValue>> Nearby;
    APawn* Own = Local->GetPawn();
    FVector Foot;
    if (ObservePawnFoot(Own, Foot))
    {
        for (TActorIterator<AActor> It(World); It; ++It)
        {
            AActor *Other = *It;
            if (!IsValid(Other) || Other == Own || !Other->GetRootComponent() || (Cast<APawn>(Other) && Cast<APawn>(Other)->IsPlayerControlled()))
                continue;
            const FVector At = Other->GetActorLocation();
            if (FVector::DistSquared(At, Foot) > FMath::Square(600.))
                continue;
            FCollisionQueryParams Ray;
            Ray.AddIgnoredActor(Own);
            Ray.AddIgnoredActor(Other);
            FHitResult Floor;
            FVector Ground = At;
            if (World->LineTraceSingleByChannel(Floor, At + FVector(0, 0, 20), At - FVector(0, 0, 150),
                                                ECC_Visibility, Ray))
                Ground = Floor.ImpactPoint;
            FHitResult Barrier;
            const bool Blocked = World->LineTraceSingleByChannel(
                Barrier, Foot + FVector(0, 0, 6), Ground + FVector(0, 0, 6), ECC_Visibility, Ray);
            auto Object = MakeShared<FJsonObject>();
            Object->SetStringField(TEXT("object"), Other->GetPathName());
            Object->SetStringField(TEXT("class"), Other->GetClass()->GetName());
            Object->SetArrayField(TEXT("ground"), Components(Ground));
            FVector2D Pixel;
            int32 Width = 0, Height = 0;
            Local->GetViewportSize(Width, Height);
            if (Width > 0 && Height > 0 && Local->ProjectWorldLocationToScreen(Ground, Pixel, true))
            {
                Object->SetNumberField(TEXT("screen_u"), Pixel.X / Width);
                Object->SetNumberField(TEXT("screen_v"), Pixel.Y / Height);
            }
            Object->SetBoolField(TEXT("obstructed"), Blocked);
            Object->SetNumberField(TEXT("foot_cm"), FVector::Distance(Foot, Ground));
            Nearby.Add(MakeShared<FJsonValueObject>(Object));
            if (Nearby.Num() >= 96)
                break;
        }
    }
    Frame->SetArrayField(TEXT("nearby"), Nearby);
    TArray<TSharedPtr<FJsonValue>> BroadShapes;
    for (TActorIterator<AActor> It(World); It; ++It)
    {
        if (!IsValid(*It))
            continue;
        TInlineComponentArray<UPrimitiveComponent *> Primitives(*It);
        for (UPrimitiveComponent *Shape : Primitives)
        {
            if (!IsValid(Shape) || !Shape->IsRegistered() || !Shape->IsVisible())
                continue;
            const auto Bounds = Shape->Bounds;
            const double X = Bounds.BoxExtent.X, Y = Bounds.BoxExtent.Y;
            if (X < 0.01 || Y < 0.01 || X > 250000 || Y > 250000 || Bounds.BoxExtent.Z < 120 ||
                FMath::Abs(X - Y) > .06 * FMath::Max(X, Y))
                continue;
            auto Geo = MakeShared<FJsonObject>();
            Geo->SetStringField(TEXT("object"), Shape->GetPathName());
            Geo->SetArrayField(TEXT("origin"), Components(Bounds.Origin));
            Geo->SetArrayField(TEXT("half_size"), Components(Bounds.BoxExtent));
            BroadShapes.Add(MakeShared<FJsonValueObject>(Geo));
            if (BroadShapes.Num() >= 768)
                break;
        }
        if (BroadShapes.Num() >= 768)
            break;
    }
    Frame->SetArrayField(TEXT("broad_shapes"), BroadShapes);
    FString Data;
    auto Writer = TJsonWriterFactory<>::Create(&Data);
    FJsonSerializer::Serialize(Frame, Writer);
    PublishObservation(Output, Data);
}
