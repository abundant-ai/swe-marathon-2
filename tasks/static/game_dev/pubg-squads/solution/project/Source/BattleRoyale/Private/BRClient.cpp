#include "BRClient.h"
#include "BRFeast.h"
#include "BRFighter.h"
#include "BRGameMode.h"
#include "BRHUD.h"
#include "BRPickup.h"
#include "BRSedan.h"
#include "Components/CapsuleComponent.h"
#include "Components/InputComponent.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "Net/UnrealNetwork.h"
#include "InputCoreTypes.h"

ABRClient::ABRClient()
{
    bShowMouseCursor = true;
    bEnableClickEvents = true;
    bEnableMouseOverEvents = true;
}
ABRFighter *ABRClient::Fighter() const
{
    return Cast<ABRFighter>(GetPawn());
}
bool ABRClient::MenuMode() const
{
    const auto *State = GetWorld()->GetGameState<ABRState>();
    return !State || !State->bRoom || State->Phase != EBRPhase::Playing || !Fighter() || bEliminated ||
           bMenu || bMap || bInventory || Search;
}
void ABRClient::SetupInputComponent()
{
    Super::SetupInputComponent();
    InputComponent->BindKey(EKeys::V, IE_Pressed, this, &ABRClient::ChangeView);
    InputComponent->BindAxis("Forward", this, &ABRClient::Forward);
    InputComponent->BindAxis("Side", this, &ABRClient::Side);
    InputComponent->BindAxis("Turn", this, &ABRClient::Turn);
    InputComponent->BindAxis("Pitch", this, &ABRClient::Pitch);
    InputComponent->BindKey(EKeys::LeftMouseButton, IE_Pressed, this, &ABRClient::Primary);
    InputComponent->BindKey(EKeys::LeftMouseButton, IE_Released, this, &ABRClient::PrimaryUp);
    InputComponent->BindKey(EKeys::RightMouseButton, IE_Pressed, this, &ABRClient::AimOn);
    InputComponent->BindKey(EKeys::RightMouseButton, IE_Released, this, &ABRClient::AimOff);
    InputComponent->BindKey(EKeys::E, IE_Pressed, this, &ABRClient::Interact);
    InputComponent->BindKey(EKeys::One, IE_Pressed, this, &ABRClient::SelectOne);
    InputComponent->BindKey(EKeys::Two, IE_Pressed, this, &ABRClient::SelectTwo);
    InputComponent->BindKey(EKeys::R, IE_Pressed, this, &ABRClient::Reload);
    InputComponent->BindKey(EKeys::B, IE_Pressed, this, &ABRClient::ChangeFireMode);
    InputComponent->BindKey(EKeys::LeftShift, IE_Pressed, this, &ABRClient::RunOn);
    InputComponent->BindKey(EKeys::LeftShift, IE_Released, this, &ABRClient::RunOff);
    InputComponent->BindKey(EKeys::SpaceBar, IE_Pressed, this, &ABRClient::JumpOn);
    InputComponent->BindKey(EKeys::SpaceBar, IE_Released, this, &ABRClient::JumpOff);
    InputComponent->BindKey(EKeys::C, IE_Pressed, this, &ABRClient::CrouchToggle);
    InputComponent->BindKey(EKeys::M, IE_Pressed, this, &ABRClient::ShowMap);
    InputComponent->BindKey(EKeys::Tab, IE_Pressed, this, &ABRClient::ShowPack);
    InputComponent->BindKey(EKeys::Escape, IE_Pressed, this, &ABRClient::Escape);
    InputComponent->BindKey(EKeys::Q, IE_Pressed, this, &ABRClient::CycleFocus);
}
void ABRClient::PlayerTick(float Delta)
{
    Super::PlayerTick(Delta);
    if (!IsLocalController())
        return;
    const auto *State = GetWorld()->GetGameState<ABRState>();
    if (State && KnownRound != State->Round)
    {
        KnownRound = State->Round;
        bReturned = bMenu = bInventory = bMap = bFiring = false;
        PendingItem = -1;
        Focus.Reset();
    }
    if (State && State->Phase == EBRPhase::Result && State->Feast && GetViewTarget() != State->Feast.Get())
        SetViewTarget(State->Feast.Get());
    const bool Cursor = MenuMode();
    if (!bInputModeInitialized || Cursor != bShowMouseCursor)
    {
        if (Cursor)
        {
            AimOff();
            FInputModeGameAndUI Mode;
            Mode.SetHideCursorDuringCapture(false);
            Mode.SetLockMouseToViewportBehavior(EMouseLockMode::DoNotLock);
            SetInputMode(Mode);
        }
        else
        {
            FInputModeGameOnly Mode;
            Mode.SetConsumeCaptureMouseDown(false);
            SetInputMode(Mode);
        }
        bShowMouseCursor = Cursor;
        bInputModeInitialized = true;
    }
    if (!Search)
        PendingItem = -1;
    if (Fighter() && Fighter()->bDriving && GetWorld()->GetTimeSeconds() - LastDrive >= .07)
    {
        LastDrive = GetWorld()->GetTimeSeconds();
        Drive(MoveX, MoveY, bBrake);
    }
    if (bFiring && (Cursor || !Fighter() || Fighter()->bDriving))
        PrimaryUp();
}
void ABRClient::Forward(float V)
{
    MoveX = V;
    if (auto *P = Fighter(); P && !P->bDriving && !bMenu && !bEliminated && !P->bEating)
        P->AddMovementInput(
            FRotationMatrix(FRotator(0, GetControlRotation().Yaw, 0)).GetUnitAxis(EAxis::X), V);
}
void ABRClient::Side(float V)
{
    MoveY = V;
    if (auto *P = Fighter(); P && !P->bDriving && !bMenu && !bEliminated && !P->bEating)
        P->AddMovementInput(
            FRotationMatrix(FRotator(0, GetControlRotation().Yaw, 0)).GetUnitAxis(EAxis::Y), V);
}
void ABRClient::Turn(float V)
{
    if (!MenuMode())
        AddYawInput(V);
}
void ABRClient::Pitch(float V)
{
    if (!MenuMode())
        AddPitchInput(V);
}
void ABRClient::Primary()
{
    if (MenuMode())
    {
        float X, Y;
        if (GetMousePosition(X, Y))
            if (auto *Hud = Cast<ABRHUD>(GetHUD()))
                Hud->Activate(X, Y);
        return;
    }
    if (!bFiring && Fighter() && !Fighter()->bDriving)
    {
        bFiring = true;
        Request(EBRInput::Fire, 1, nullptr);
    }
}
void ABRClient::PrimaryUp()
{
    if (bFiring)
    {
        bFiring = false;
        Request(EBRInput::Fire, 0, nullptr);
    }
}
void ABRClient::AimOn()
{
    if (!MenuMode())
        if (auto *P = Fighter())
            P->Aim(true);
}
void ABRClient::AimOff()
{
    if (auto *P = Fighter())
        P->Aim(false);
}
void ABRClient::SelectOne()
{
    if (!MenuMode())
        Request(EBRInput::Slot, 0, nullptr);
}
void ABRClient::SelectTwo()
{
    if (!MenuMode())
        Request(EBRInput::Slot, 1, nullptr);
}
void ABRClient::Reload()
{
    if (!MenuMode())
        Request(EBRInput::Reload, 0, nullptr);
}
void ABRClient::ChangeFireMode()
{
    if (!MenuMode() && Fighter() && !Fighter()->bDriving)
    {
        PrimaryUp();
        Request(EBRInput::FireMode, 0, nullptr);
    }
}
void ABRClient::RunOn()
{
    if (Fighter() && !bMenu)
    {
        Fighter()->GetCharacterMovement()->MaxWalkSpeed = 640;
        Request(EBRInput::Run, 1, nullptr);
    }
}
void ABRClient::RunOff()
{
    if (Fighter())
    {
        Fighter()->GetCharacterMovement()->MaxWalkSpeed = 435;
        Request(EBRInput::Run, 0, nullptr);
    }
}
void ABRClient::JumpOn()
{
    bBrake = true;
    if (!MenuMode() && Fighter() && !Fighter()->bDriving)
        Fighter()->Jump();
}
void ABRClient::JumpOff()
{
    bBrake = false;
    if (Fighter())
        Fighter()->StopJumping();
}
void ABRClient::ChangeView()
{
    if (!MenuMode())
        Fighter()->TogglePerspective();
}

void ABRClient::CrouchToggle()
{
    if (!MenuMode() && Fighter() && !Fighter()->bDriving)
    {
        if (Fighter()->bIsCrouched)
            Fighter()->UnCrouch();
        else
            Fighter()->Crouch();
    }
}
void ABRClient::ClosePanels()
{
    PrimaryUp();
    bMenu = bInventory = bMap = false;
    PendingItem = -1;
    if (Search)
        Request(EBRInput::Close, 0, nullptr);
}
void ABRClient::ShowMap()
{
    const auto *State = GetWorld()->GetGameState<ABRState>();
    if (!State || State->Phase != EBRPhase::Playing || (!Fighter() && !bEliminated) || bReturned)
        return;
    bool Open = !bMap;
    ClosePanels();
    bMap = Open;
}
void ABRClient::ShowPack()
{
    if (!Fighter() || bEliminated)
        return;
    bool Open = !bInventory;
    ClosePanels();
    bInventory = Open;
}
void ABRClient::Escape()
{
    if (bMenu || bMap || bInventory || Search)
    {
        ClosePanels();
        return;
    }
    bMenu = true;
}
void ABRClient::CycleFocus()
{
    const TArray<AActor *> Targets = Interactables();
    if (!Targets.IsEmpty())
    {
        const int32 Index = Targets.IndexOfByKey(SelectedTarget(Targets));
        Focus = Targets[(Index + 1) % Targets.Num()];
    }
}
AActor *ABRClient::SelectedTarget(const TArray<AActor *> &Targets)
{
    if (Targets.IsEmpty())
        Focus.Reset();
    else if (!Focus.IsValid() || !Targets.Contains(Focus.Get()))
        Focus = Targets[0];
    return Focus.Get();
}
TArray<AActor *> ABRClient::Interactables() const
{
    TArray<AActor *> Out;
    const auto *Pawn = Fighter();
    if (!Pawn || Pawn->Health <= 0)
        return Out;
    const FVector Foot = Pawn->InteractionFoot();
    for (TActorIterator<ABRPickup> It(GetWorld()); It; ++It)
    {
        if (!It->Contents.Num() && !It->bBody)
            continue;
        if (FVector::DistSquared(It->GetActorLocation(), Foot) > FMath::Square(200.))
            continue;
        FCollisionQueryParams Params;
        Params.AddIgnoredActor(Pawn);
        Params.AddIgnoredActor(*It);
        FHitResult Hit;
        const FVector Offset(0, 0, 1);
        if (!GetWorld()->LineTraceSingleByChannel(Hit, Foot + Offset, It->GetActorLocation() + Offset,
                                                  ECC_WorldStatic, Params))
            Out.Add(*It);
    }
    for (TActorIterator<ABRSedan> It(GetWorld()); It; ++It)
        if (!It->Driver && FVector::DistSquared(It->GetActorLocation(), Pawn->GetActorLocation()) <=
                               FMath::Square(290.))
            Out.Add(*It);
    Out.Sort(
        [Foot](const AActor &A, const AActor &B)
        {
            return FVector::DistSquared(A.GetActorLocation(), Foot) <
                   FVector::DistSquared(B.GetActorLocation(), Foot);
        });
    return Out;
}
void ABRClient::Interact()
{
    if (Search)
    {
        ClosePanels();
        return;
    }
    if (MenuMode() || !Fighter())
        return;
    if (Fighter()->bDriving)
    {
        Request(EBRInput::Interact, 0, nullptr);
        return;
    }
    const auto Targets = Interactables();
    if (Targets.Num())
        Request(EBRInput::Interact, 0, SelectedTarget(Targets));
}
void ABRClient::Request_Implementation(EBRInput Action, int32 Value, AActor *Target)
{
    if (auto *Mode = GetWorld()->GetAuthGameMode<ABRGameMode>())
        Mode->Input(this, Action, Value, Target);
}
void ABRClient::TakeItem_Implementation(ABRPickup *Source, int32 Rev, int32 Index, int32 Slot)
{
    if (auto *Mode = GetWorld()->GetAuthGameMode<ABRGameMode>())
        Mode->Claim(this, Source, Rev, Index, Slot);
}
void ABRClient::Drive_Implementation(float F, float T, bool B)
{
    if (auto *Mode = GetWorld()->GetAuthGameMode<ABRGameMode>())
        Mode->Drive(this, F, T, B);
}
void ABRClient::Message_Implementation(const FString &Text)
{
    Notice = Text;
    NoticeUntil = GetWorld()->GetTimeSeconds() + 2.5;
}
void ABRClient::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRClient, Identity);
    DOREPLIFETIME(ABRClient, Pack);
    DOREPLIFETIME(ABRClient, Search);
    DOREPLIFETIME(ABRClient, bEliminated);
}
