#pragma once

#include "CoreMinimal.h"
#include "GameFramework/PlayerController.h"
#include "BRState.h"
#include "BRClient.generated.h"

class ABRPickup;
class ABRFighter;
UENUM()
enum class EBRInput : uint8
{
    Squad,
    Ready,
    Interact,
    Slot,
    Reload,
    Fire,
    FireMode,
    Run,
    Return,
    Close
};
UCLASS()
class BATTLEROYALE_API ABRClient : public APlayerController
{
    GENERATED_BODY()
  public:
    /** Enable HUD hit-testing and track only this client's current panels. */
    ABRClient();
    /** Bind the public keyboard, mouse and driving actions. */
    virtual void SetupInputComponent() override;
    /** Change cursor and camera controls when the local UI changes. */
    virtual void PlayerTick(float Delta) override;
    /** Register private, owner-only inventory and search-panel facts. */
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    /** Convert a local authority-changing input into a request from this connection. */
    UFUNCTION(Server, Reliable) void Request(EBRInput Action, int32 Value, AActor *Target);
    /** Attempt an item claim against the specific source revision the player saw. */
    UFUNCTION(Server, Reliable)
    void TakeItem(ABRPickup *Source, int32 Revision, int32 Item, int32 Replace);
    /** Update the driver's controls while that player occupies the sedan. */
    UFUNCTION(Server, Unreliable) void Drive(float Forward, float Turn, bool Brake);
    /** Report a rejected action in the affected player's HUD. */
    UFUNCTION(Client, Reliable) void Message(const FString &Text);
    /** Look up nearby loose loot, bodies and usable cars in camera-relative order. */
    TArray<AActor *> Interactables() const;
    /** Keep the chosen nearby source stable while other players move or collect items. */
    AActor *SelectedTarget(const TArray<AActor *> &Targets);
    /** Return the character this client controls during its current active turn. */
    ABRFighter *Fighter() const;
    /** Close overlays locally and release any server-owned active search. */
    void ClosePanels();
    /** Choose the displayed action for normal mouse clicks, suppressing weapon input while in menus. */
    void Primary();
    /** Whether this player's mouse and keys currently belong to an open interface. */
    bool MenuMode() const;
    UPROPERTY(Replicated) FString Identity;
    UPROPERTY(Replicated) FBRPack Pack;
    UPROPERTY(Replicated) TObjectPtr<ABRPickup> Search;
    UPROPERTY(Replicated) bool bEliminated = false;
    bool bInventory = false, bMap = false, bMenu = false, bReturned = false;
    TWeakObjectPtr<AActor> Focus;
    int32 PendingItem = -1, PendingRevision = -1;
    FString Notice;
    double NoticeUntil = 0;

  private:
    bool bInputModeInitialized = false;
    bool bFiring = false, bBrake = false;
    double LastDrive = 0;
    int32 KnownRound = -1;
    float MoveX = 0, MoveY = 0;
    void Forward(float Value);
    void Side(float Value);
    void Turn(float Value);
    void Pitch(float Value);
    void PrimaryUp();
    void AimOn();
    void AimOff();
    void Interact();
    void SelectOne();
    void SelectTwo();
    void Reload();
    /** Ask the host to change the selected rifle's fire mode. */
    void ChangeFireMode();
    void RunOn();
    void RunOff();
    void JumpOn();
    void JumpOff();
    void CrouchToggle();
    /** Toggle the active player’s local perspective while gameplay controls have focus. */
    void ChangeView();
    void ShowMap();
    void ShowPack();
    void Escape();
    void CycleFocus();
};
