#include "BRGameMode.h"
#include "Components/PrimitiveComponent.h"
#include "BRArena.h"
#include "BRClient.h"
#include "BRFighter.h"
#include "BRFeast.h"
#include "../Domain/DinnerPose.h"
#include "BRGeometry.h"
#include "BRHUD.h"
#include "BRPickup.h"
#include "BRProjectile.h"
#include "BRSedan.h"
#include "BRState.h"
#include "../Domain/BlueZone.h"
#include "Components/CapsuleComponent.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/GameSession.h"
#include "GameFramework/PlayerState.h"
#include "Kismet/GameplayStatics.h"

namespace
{
/** Convert the host-issued ASCII identity to its domain representation. */
std::string Key(const FString &Id)
{
    return TCHAR_TO_UTF8(*Id);
}
/** Convert one server-side slot to the private HUD snapshot, preserving its loaded count. */
FBRStack Display(const std::optional<Dinner::Stack> &Item)
{
    FBRStack Row;
    if (Item)
    {
        Row.Kind = static_cast<int>(Item->Kind);
        Row.Quantity = Item->Quantity;
        Row.bFullAuto = Item->FullAuto;
        Row.Sight = Item->Sight;
    }
    return Row;
}
/** Return the magazine size chosen for this game's four virtual items. */
int Capacity(int Held)
{
    constexpr int Values[] = {24, 21, 26, 1};
    return Held >= 0 && Held < 4 ? Values[Held] : 0;
}
/** Return the recovery interval chosen for each game's visual action. */
double Interval(int Held)
{
    constexpr double Values[] = {.19, .14, .17, .9};
    return Held >= 0 && Held < 4 ? Values[Held] : 1.;
}
} // namespace

ABRGameMode::ABRGameMode()
{
    PrimaryActorTick.bCanEverTick = true;
    PlayerControllerClass = ABRClient::StaticClass();
    GameStateClass = ABRState::StaticClass();
    HUDClass = ABRHUD::StaticClass();
    DefaultPawnClass = nullptr;
    bUseSeamlessTravel = false;
}
double ABRGameMode::Now() const
{
    return GetWorld()->GetTimeSeconds();
}
void ABRGameMode::BeginPlay()
{
    Super::BeginPlay();
    bIsRoom = GetNetMode() != NM_Standalone || UGameplayStatics::HasOption(OptionsString, TEXT("Room"));
    if (bIsRoom)
        Arena = GetWorld()->SpawnActor<ABRArena>();
    Publish();
}

void ABRGameMode::HandleStartingNewPlayer_Implementation(APlayerController *Player)
{ /* Spawn only when the countdown ends. */
}
void ABRGameMode::PreLogin(const FString &Opt, const FString &Addr, const FUniqueNetIdRepl &UID,
                           FString &Err)
{
    Super::PreLogin(Opt, Addr, UID, Err);
    if (Room.Connected.size() >= Dinner::Capacity)
        Err = TEXT("Room full (40 players).");
}
FString ABRGameMode::InitNewPlayer(APlayerController *Player, const FUniqueNetIdRepl &UniqueId,
                                    const FString &Options, const FString &Portal)
{
    const FString Error = Super::InitNewPlayer(Player, UniqueId, Options, Portal);
    const FString Nickname = UGameplayStatics::ParseOption(Options, TEXT("SquadName")).TrimStartAndEnd().Left(24);
    if (Error.IsEmpty() && Player && Player->PlayerState && !Nickname.IsEmpty())
        Player->PlayerState->SetPlayerName(Nickname);
    return Error;
}
void ABRGameMode::PostLogin(APlayerController *Player)
{
    Super::PostLogin(Player);
    auto *PC = Cast<ABRClient>(Player);
    if (!PC)
        return;
    PC->Identity = FGuid::NewGuid().ToString(EGuidFormats::Digits);
    const auto Outcome = Room.Join(Key(PC->Identity));
    if (Outcome == Dinner::Admission::RoomFull)
    {
        if (GameSession)
            GameSession->KickPlayer(PC, FText::FromString(TEXT("Room full (40 players).")));
        return;
    }
    Names.Add(PC->Identity,
              PC->PlayerState ? PC->PlayerState->GetPlayerName().Left(24) : TEXT("Player"));
    Data.Add(PC->Identity);
    Publish();
}
void ABRGameMode::Logout(AController *Exiting)
{
    if (auto *PC = Cast<ABRClient>(Exiting))
    {
        if (PC->Fighter() && Room.State == Dinner::Phase::Playing)
            Drop(PC);
        Room.Disconnect(Key(PC->Identity));
        Data.Remove(PC->Identity);
        Publish();
    }
    Super::Logout(Exiting);
}
void ABRGameMode::Publish()
{
    auto *State = GetGameState<ABRState>();
    if (!State)
        return;
    State->bRoom = bIsRoom;
    State->Phase = static_cast<EBRPhase>(Room.State);
    State->Winner = Room.Winner.value_or(-1);
    State->CountdownEnd = Room.CountdownEnds;
    State->StartSeconds = Room.RoundStarted;
    State->Round = Room.RoundNumber;
    State->Roster.Reset();
    for (const auto &Entry : Room.Connected)
    {
        FBRSeat Row;
        Row.Identity = UTF8_TO_TCHAR(Entry.first.c_str());
        Row.Label = Names.FindRef(Row.Identity);
        Row.Squad = Entry.second.Squad;
        Row.bReady = Entry.second.Ready;
        Row.bAlive = Entry.second.Alive;
        State->Roster.Add(Row);
    }
    for (const auto &Entry : Room.RoundRoster)
    {
        if (Room.Connected.count(Entry.first))
            continue;
        FBRSeat Row;
        Row.Identity = UTF8_TO_TCHAR(Entry.first.c_str());
        Row.Label = Names.FindRef(Row.Identity);
        Row.Squad = Entry.second;
        Row.bConnected = false;
        State->Roster.Add(Row);
    }
    State->ForceNetUpdate();
}
ABRPickup *ABRGameMode::SourceAt(FVector At, const std::vector<Dinner::Stack> &Items, bool Body)
{
    const FVector Ground = Arena ? Arena->Ground(At, Body ? 4.0 : 250.0) : At;
    const FTransform Transform(FRotator::ZeroRotator, Ground);
    auto *Bag =
        GetWorld()->SpawnActorDeferred<ABRPickup>(ABRPickup::StaticClass(), Transform, nullptr, nullptr,
                                                  ESpawnActorCollisionHandlingMethod::AlwaysSpawn);
    if (!Bag)
        return nullptr;
    Bag->bBody = Body;
    for (const auto &Item : Items)
        Bag->Contents.Add(Display(Item));
    UGameplayStatics::FinishSpawningActor(Bag, Transform);
    Bag->Refresh();
    RoundObjects.Add(Bag);
    return Bag;
}
void ABRGameMode::Start()
{
    LastZoneSecond = 0;
    Deaths.clear();
    for (int S = 0; S < 10; ++S)
    {
        const FVector P = BRGeometry::Start(S, 0);
        for (int I = 0; I < 7; ++I)
            SourceAt(P + FVector(480 + (I % 4) * 460, -480 + (I / 4) * 550, 0),
                     {{static_cast<Dinner::Item>(I), I < 4    ? 0
                                                     : I == 6 ? 1
                                                              : 30}},
                     false);
        for (int I = 0; I < 6; ++I)
            SourceAt(P + FVector(480 + (I % 3) * 300, 570 + (I / 3) * 310, 0),
                     {{static_cast<Dinner::Item>(static_cast<int>(Dinner::Item::HelmetI) + I), 1}}, false);
        for (int I = 0; I < 3; ++I)
            SourceAt(P + FVector(480 + I * 300, 1200, 0),
                     {{static_cast<Dinner::Item>(static_cast<int>(Dinner::Item::RedDot) + I), 1}}, false);
        // The M16 and SCAR use the same reserve. Each squadmate can collect a separate box.
        SourceAt(P + FVector(1860, 70, 0), {{Dinner::Item::LightBox, 30}}, false);
    }
    // This pickup sits just inside the Farm house, within reach of the solid side wall.
    SourceAt(FVector(-9190, 2690, 20), {{Dinner::Item::LightBox, 30}}, false);
    for (const FVector Point : {FVector(-8500, 2510, 30), FVector(7200, -1610, 30)})
        for (int I = 0; I < 7; ++I)
            SourceAt(Point + FVector(I * 70, 0, 0),
                     {{static_cast<Dinner::Item>(I), I < 4    ? 0
                                                     : I == 6 ? 1
                                                              : 30}},
                     false);
    for (const int Side : {-1, 1})
        if (auto *Car = GetWorld()->SpawnActor<ABRSedan>(ABRSedan::StaticClass(),
                                                         FVector(Side * 14700., 270., 78),
                                                         FRotator(0, Side > 0 ? 180 : 0, 0)))
            RoundObjects.Add(Car);
    TMap<int32, int32> Seats;
    for (FConstPlayerControllerIterator It = GetWorld()->GetPlayerControllerIterator(); It; ++It)
    {
        auto *PC = Cast<ABRClient>(It->Get());
        if (!PC)
            continue;
        const auto Member = Room.Connected.find(Key(PC->Identity));
        if (Member == Room.Connected.end() || !Member->second.Alive)
            continue;
        const int S = Member->second.Squad;
        const int32 Seat = Seats.FindOrAdd(S)++;
        const FVector At = BRGeometry::Start(S, Seat);
        FActorSpawnParameters Params;
        Params.SpawnCollisionHandlingOverride =
            ESpawnActorCollisionHandlingMethod::AdjustIfPossibleButAlwaysSpawn;
        auto *Pawn = GetWorld()->SpawnActor<ABRFighter>(ABRFighter::StaticClass(), At,
                                                        FRotator::ZeroRotator, Params);
        if (!Pawn)
            continue;
        Pawn->Squad = S;
        Pawn->Uniform = Seat;
        Pawn->ApplyUniform();
        PC->bEliminated = false;
        PC->Search = nullptr;
        Data.FindOrAdd(PC->Identity) = FBRRuntimePlayer{};
        PC->Possess(Pawn);
        RoundObjects.Add(Pawn);
        ShowKit(PC);
    }
    Publish();
}
void ABRGameMode::ShowKit(ABRClient *PC)
{
    auto *P = Data.Find(PC->Identity);
    if (!P)
        return;
    PC->Pack.First = Display(P->Kit.Weapons[0]);
    PC->Pack.Second = Display(P->Kit.Weapons[1]);
    PC->Pack.Heavy = P->Kit.Reserve[0];
    PC->Pack.Light = P->Kit.Reserve[1];
    PC->Pack.Rockets = P->Kit.Reserve[2];
    PC->Pack.Helmet = P->Kit.Helmet;
    PC->Pack.Vest = P->Kit.Vest;
    PC->Pack.Active = P->Kit.Active;
    PC->Pack.bReloading = P->ReloadEnds > 0;
    if (auto *Fighter = PC->Fighter())
    {
        const auto Item = P->Kit.Weapons[P->Kit.Active];
        const int Held = Item ? static_cast<int>(Item->Kind) : -1;
        const auto &Other = P->Kit.Weapons[1 - P->Kit.Active];
        const int Slung = Other ? static_cast<int>(Other->Kind) : -1;
        const int Sight = Item ? Item->Sight : -1;
        const int SlungSight = Other ? Other->Sight : -1;
        if (Fighter->Held != Held || Fighter->Slung != Slung || Fighter->Sight != Sight || Fighter->SlungSight != SlungSight)
        {
            Fighter->Held = Held;
            Fighter->Slung = Slung;
            Fighter->Sight = Sight;
            Fighter->SlungSight = SlungSight;
            Fighter->EquipVisual();
            Fighter->ForceNetUpdate();
        }
        if (Fighter->Helmet != P->Kit.Helmet || Fighter->Vest != P->Kit.Vest)
        {
            Fighter->Helmet = P->Kit.Helmet;
            Fighter->Vest = P->Kit.Vest;
            Fighter->DressGear();
            Fighter->ForceNetUpdate();
        }
        Fighter->bReload = P->ReloadEnds > 0;
    }
    PC->ForceNetUpdate();
}
bool ABRGameMode::Reachable(ABRFighter *Pawn, ABRPickup *Source) const
{
    if (!Pawn || !IsValid(Source) || Pawn->Health <= 0 || Pawn->bDriving)
        return false;
    const FVector Foot = Pawn->InteractionFoot();
    const FVector Anchor = Source->GetActorLocation();
    FHitResult Hit;
    FCollisionQueryParams Params;
    Params.AddIgnoredActor(Pawn);
    Params.AddIgnoredActor(Source);
    const FVector Offset(0, 0, 1);
    const bool Clear = !GetWorld()->LineTraceSingleByChannel(Hit, Foot + Offset, Anchor + Offset,
                                                             ECC_WorldStatic, Params);
    return Dinner::CanReach({Foot.X, Foot.Y, Foot.Z}, {Anchor.X, Anchor.Y, Anchor.Z}, true, Clear);
}
void ABRGameMode::Claim(ABRClient *PC, ABRPickup *Source, int32 Rev, int32 Index, int32 Slot)
{
    if (Room.State != Dinner::Phase::Playing || PC->Search != Source ||
        !Reachable(PC->Fighter(), Source))
    {
        PC->Search = nullptr;
        return;
    }
    auto *P = Data.Find(PC->Identity);
    if (!P)
        return;
    Dinner::LootSource Stock;
    Stock.Revision = Source->Revision;
    for (const auto &Row : Source->Contents)
        Stock.Stacks.push_back({static_cast<Dinner::Item>(Row.Kind), Row.Quantity, Row.bFullAuto, Row.Sight});
    const auto Result = Dinner::Take(P->Kit, Stock, Rev, Index, Slot < 0 ? std::nullopt : std::optional<int>(Slot));
    if (Result != Dinner::TakeResult::Taken)
    {
        PC->Message(Result == Dinner::TakeResult::NeedsRifle ? TEXT("Select a rifle to attach this sight.")
                                                            : TEXT("Contents changed. Check the list again."));
        return;
    }
    P->ReloadEnds = 0;
    Source->Contents.Reset();
    for (const auto &Row : Stock.Stacks)
        Source->Contents.Add(Display(Row));
    Source->Revision = Stock.Revision;
    Source->Refresh();
    Source->ForceNetUpdate();
    ShowKit(PC);
}
void ABRGameMode::Drop(ABRClient *PC)
{
    auto *Pawn = PC->Fighter();
    auto *P = Data.Find(PC->Identity);
    if (!Pawn || !P || PC->bEliminated)
        return;
    if (auto *Car = P->Vehicle.Get())
    {
        if (!Car->Leave())
            Car->Driver = nullptr;
        P->Vehicle.Reset();
    }
    const FVector Foot = Pawn->InteractionFoot();
    SourceAt(Foot, Dinner::DropAll(P->Kit), true);
    P->ReloadEnds = 0;
    PC->Search = nullptr;
    PC->bEliminated = true;
    Deaths.insert(Key(PC->Identity));
    PC->UnPossess();
    Pawn->Destroy();
    ShowKit(PC);
}
void ABRGameMode::Impact(ABRFighter *Target, int32 Damage, ABRFighter *From, const FHitResult *Hit)
{
    if (Room.State != Dinner::Phase::Playing || !Target || Target->Health <= 0 || Damage <= 0)
        return;
    if (From && From->Squad == Target->Squad)
        return;
    if (Hit)
    {
        auto *Part = Hit->GetComponent();
        const int32 Level = Part && Part->ComponentHasTag(TEXT("Helmet")) ? Target->Helmet :
                            Part && Part->ComponentHasTag(TEXT("Vest")) ? Target->Vest : 0;
        Damage = Dinner::ProtectedDamage(Damage, Level);
        Target->MarkClothing(Hit->ImpactPoint, Hit->ImpactNormal);
    }
    Target->Health = FMath::Max(0, Target->Health - Damage);
    if (Target->Health == 0)
        if (auto *PC = Cast<ABRClient>(Target->GetController()))
            Drop(PC);
}
void ABRGameMode::Fire(ABRClient *PC)
{
    auto *Pawn = PC->Fighter();
    auto *P = Data.Find(PC->Identity);
    if (!Pawn || !P || Pawn->bDriving || PC->Search || P->ReloadEnds > 0 || Now() < P->NextFire)
        return;
    auto &Item = P->Kit.Weapons[P->Kit.Active];
    if (!Item)
    {
        PC->Message(TEXT("Find a weapon first."));
        return;
    }
    if (Item->Quantity == 0)
    {
        PC->Message(TEXT("Empty. Reload from your reserve."));
        P->NextFire = Now() + .25;
        return;
    }
    const int K = static_cast<int>(Item->Kind);
    FTransform Barrel;
    if (!Pawn->GetMuzzleFrame(K, false, Barrel)) return;
    const FVector Muzzle = Barrel.GetLocation();
    const FVector Eye = Pawn->GetPawnViewLocation(), Direction = PC->GetControlRotation().Vector();
    FCollisionQueryParams Query;
    Query.AddIgnoredActor(Pawn);
    FHitResult Hit;
    const FVector End = Eye + Direction * 80000.;
    const bool Block = GetWorld()->LineTraceSingleByChannel(Hit, Eye, End, ECC_Visibility, Query);
    const FVector Aim = Block ? Hit.ImpactPoint : End;
    FActorSpawnParameters Params;
    Params.Instigator = Pawn;
    auto* Shot = GetWorld()->SpawnActor<ABRProjectile>(ABRProjectile::StaticClass(), Muzzle, Direction.Rotation(), Params);
    if (!Shot) return;
    FHitResult NearCover;
    const bool Obstructed = GetWorld()->LineTraceSingleByChannel(NearCover, Eye, Muzzle, ECC_Visibility, Query);
    --Item->Quantity;
    P->NextFire = Now() + Interval(K);
    ShowKit(PC);
    Shot->Launch(Pawn, (Aim - Muzzle).GetSafeNormal(), K, Obstructed ? &NearCover : nullptr);
    Pawn->ActionCue(K, Aim);
}
void ABRGameMode::Drive(ABRClient *PC, float F, float T, bool B)
{
    if (Room.State != Dinner::Phase::Playing)
        return;
    if (auto *P = Data.Find(PC->Identity))
        if (auto *Car = P->Vehicle.Get())
            Car->Steer(PC->Fighter(), F, T, B);
}
void ABRGameMode::Input(ABRClient *PC, EBRInput Action, int32 Value, AActor *Target)
{
    const auto Id = Key(PC->Identity);
    if (Action == EBRInput::Squad)
    {
        Room.PickSquad(Id, Value);
        Publish();
        return;
    }
    if (Action == EBRInput::Ready)
    {
        Room.SetReady(Id, Value != 0);
        Publish();
        return;
    }
    if (Action == EBRInput::Close)
    {
        PC->Search = nullptr;
        return;
    }
    if (Action == EBRInput::Return)
    {
        if (Room.State == Dinner::Phase::Result && Now() - GetGameState<ABRState>()->ResultSeconds > 3)
            ResetMatch();
        return;
    }
    auto *P = Data.Find(PC->Identity);
    auto *Pawn = PC->Fighter();
    if (Room.State != Dinner::Phase::Playing || !P || !Pawn || PC->bEliminated)
        return;
    if (Action == EBRInput::Interact)
    {
        P->bTriggerHeld = false;
        if (auto *Car = P->Vehicle.Get())
        {
            if (Car->Leave())
                P->Vehicle.Reset();
            return;
        }
        if (auto *Source = Cast<ABRPickup>(Target))
        {
            if (Reachable(Pawn, Source))
                PC->Search = Source;
            return;
        }
        if (auto *Car = Cast<ABRSedan>(Target))
        {
            if (FVector::DistSquared(Car->GetActorLocation(), Pawn->GetActorLocation()) <=
                    FMath::Square(290.) &&
                Car->Enter(Pawn))
            {
                P->Vehicle = Car;
                P->ReloadEnds = 0;
                PC->Search = nullptr;
                ShowKit(PC);
            }
        }
    }
    if (Action == EBRInput::Run)
        Pawn->GetCharacterMovement()->MaxWalkSpeed = Value ? 640.f : 435.f;
    if (Pawn->bDriving)
        return;
    if (Action == EBRInput::Slot && Value >= 0 && Value < 2)
    {
        P->bTriggerHeld = false;
        P->Kit.Active = Value;
        P->ReloadEnds = 0;
        ShowKit(PC);
        Pawn->ActionCue(4, Pawn->GetActorLocation());
    }
    if (Action == EBRInput::Reload && P->ReloadEnds == 0)
    {
        P->bTriggerHeld = false;
        const auto Item = P->Kit.Weapons[P->Kit.Active];
        if (Item && Item->Quantity < Capacity(static_cast<int>(Item->Kind)) &&
            P->Kit.Reserve[Dinner::ReserveType(Item->Kind)] > 0)
        {
            P->ReloadEnds = Now() + 1.3;
            ShowKit(PC);
            Pawn->ActionCue(5, Pawn->GetActorLocation());
        }
    }
    if (Action == EBRInput::FireMode && !PC->Search)
    {
        P->bTriggerHeld = false;
        if (Dinner::ToggleFireMode(P->Kit))
            ShowKit(PC);
    }
    if (Action == EBRInput::Fire)
    {
        const bool Pressed = Value == 1;
        if (Pressed && !P->bTriggerHeld && !PC->Search && P->ReloadEnds == 0)
        {
            P->bTriggerHeld = true;
            Fire(PC);
        }
        else if (!Pressed)
            P->bTriggerHeld = false;
    }
}
void ABRGameMode::Finish()
{
    auto *State = GetGameState<ABRState>();
    State->ResultSeconds = Now();
    const FVector Yard(-7940, 3460, ABRArena::TerrainHeight(-7940, 3460));
    const FVector Floor = Arena ? Arena->Ground(Yard, 220.) : Yard;
    auto *Feast = Room.Winner
                      ? GetWorld()->SpawnActor<ABRFeast>(ABRFeast::StaticClass(),
                                                         Floor, FRotator::ZeroRotator)
                      : nullptr;
    if (Feast)
        RoundObjects.Add(Feast);
    State->Feast = Feast;
    int Seat = 0;
    for (FConstPlayerControllerIterator It = GetWorld()->GetPlayerControllerIterator(); It; ++It)
    {
        auto *PC = Cast<ABRClient>(It->Get());
        if (!PC)
            continue;
        PC->Search = nullptr;
        if (Feast)
            PC->SetViewTarget(Feast);
        auto *Pawn = PC->Fighter();
        if (!Pawn || !Feast || !Room.Winner || Pawn->Squad != *Room.Winner)
            continue;
        auto &P = Data.FindOrAdd(PC->Identity);
        if (auto *Car = P.Vehicle.Get())
            Car->Leave();
        P.ReloadEnds = 0;
        Pawn->Held = -1;
        Pawn->Slung = -1;
        Pawn->Sight = Pawn->SlungSight = -1;
        Pawn->EquipVisual();
        Pawn->bEating = true;
        // A spectator can finish hundreds of metres from the farmyard. Keep each
        // living diner visible on every connection until these round pawns retire.
        Pawn->bAlwaysRelevant = true;
        Pawn->DinnerSeat = Seat;
        Pawn->DressGear();
        Pawn->GetCharacterMovement()->DisableMovement();
        const FTransform Chair = Feast->SeatFrame(Seat++);
        const FVector At = Chair.TransformPosition(FVector(0., 0., Dinner::SeatPawnHeight));
        Pawn->SetActorLocationAndRotation(At, Chair.GetRotation(),
                                          false, nullptr, ETeleportType::TeleportPhysics);
        if (Pawn->bIsCrouched)
        {
            Pawn->UnCrouch();
            Pawn->GetCharacterMovement()->UnCrouch(false);
            Pawn->SetActorLocation(At, false, nullptr, ETeleportType::TeleportPhysics);
        }
        PC->SetControlRotation(Pawn->GetActorRotation());
        Pawn->ForceNetUpdate();
    }
    Publish();
}
void ABRGameMode::ResetMatch()
{
    if (!Room.NextRound())
        return;
    GetGameState<ABRState>()->Feast = nullptr;
    for (TActorIterator<ABRProjectile> Shot(GetWorld()); Shot; ++Shot)
        Shot->Destroy();
    for (AActor *Actor : RoundObjects)
        if (IsValid(Actor))
            Actor->Destroy();
    RoundObjects.Reset();
    Deaths.clear();
    for (FConstPlayerControllerIterator It = GetWorld()->GetPlayerControllerIterator(); It; ++It)
    {
        if (auto *PC = Cast<ABRClient>(It->Get()))
        {
            PC->Search = nullptr;
            PC->bEliminated = false;
            Data.FindOrAdd(PC->Identity) = FBRRuntimePlayer{};
            ShowKit(PC);
        }
    }
    Publish();
}
void ABRGameMode::Tick(float Delta)
{
    Super::Tick(Delta);
    if (!bIsRoom)
        return;
    const auto Was = Room.State;
    Room.Update(Now());
    if (Room.State == Dinner::Phase::Playing && Was != Room.State)
        Start();
    else if (Was != Room.State)
        Publish();
    if (Room.State != Dinner::Phase::Playing)
        return;
    const int Elapsed = FMath::FloorToInt(Now() - Room.RoundStarted);
    while (LastZoneSecond < Elapsed)
    {
        const auto Z = Dinner::WallAt(++LastZoneSecond);
        TArray<ABRFighter *> Exposed;
        for (TActorIterator<ABRFighter> It(GetWorld()); It; ++It)
        {
            const auto Pos = It->GetActorLocation();
            if (Dinner::IsExposed(Z, Pos.X / 100., Pos.Y / 100.))
                Exposed.Add(*It);
        }
        for (auto *Pawn : Exposed)
            Impact(Pawn, Z.Damage, nullptr);
    }
    for (FConstPlayerControllerIterator It = GetWorld()->GetPlayerControllerIterator(); It; ++It)
    {
        auto *PC = Cast<ABRClient>(It->Get());
        if (!PC)
            continue;
        if (PC->Search && !Reachable(PC->Fighter(), PC->Search))
            PC->Search = nullptr;
        auto *P = Data.Find(PC->Identity);
        if (P && P->bTriggerHeld && !PC->bEliminated && !P->Vehicle.IsValid() && !PC->Search &&
            P->ReloadEnds == 0 && Dinner::RepeatsWhileHeld(P->Kit) && Now() >= P->NextFire)
            Fire(PC);
        if (!P || P->ReloadEnds <= 0 || Now() < P->ReloadEnds)
            continue;
        P->ReloadEnds = 0;
        if (const auto Item = P->Kit.Weapons[P->Kit.Active])
            Dinner::FinishReload(P->Kit, Capacity(static_cast<int>(Item->Kind)));
        ShowKit(PC);
    }
    const bool Changed = !Deaths.empty();
    Room.SettleEliminations(Deaths);
    Deaths.clear();
    if (Room.State == Dinner::Phase::Result)
        Finish();
    else if (Changed)
        Publish();
}
