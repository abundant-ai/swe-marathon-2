#pragma once
#include "CoreMinimal.h"
#include "GameFramework/HUD.h"
#include "BRHUD.generated.h"

class ABRPickup;
class ABRClient;
class ABRState;
class SEditableTextBox;
class FReply;
struct FGeometry;
struct FPointerEvent;

/** One visible control in logical 1280 by 720 HUD coordinates. */
struct FBRHit
{
    FBox2D Bounds;
    FString Action;
    int32 Value = 0;
    TWeakObjectPtr<ABRPickup> Source;
    int32 Revision = INDEX_NONE;
};

UCLASS()
class BATTLEROYALE_API ABRHUD : public AHUD
{
    GENERATED_BODY()
  public:
    /** Draw the current player's menu, squad view, or live match overlays. */
    virtual void DrawHUD() override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
    /** Dispatch a press to a control the user could see on the last completed frame. */
    bool Activate(float X, float Y);

  private:
    TArray<FBRHit> Actions;
    TSharedPtr<SWidget> Entry;
    TSharedPtr<SEditableTextBox> Address;
    float SX = 1, SY = 1;
    void Label(FString Text, float X, float Y, float Scale = 1, FLinearColor C = FLinearColor::White);
    void Bar(float X, float Y, float W, float H, FLinearColor Colour);
    void Button(FString Title, float X, float Y, float W, float H, FString Action, int32 Value = 0);
    void Ring(FVector2D Centre, double Radius, FLinearColor Colour, float Thickness = 2.f);
    /** Draw the sight housing and reticle over this player's optically enlarged world view. */
    void SightPicture(int32 Power);
    void Main(ABRClient *PC);
    void Lobby(ABRClient *PC, ABRState *State);
    void Round(ABRClient *PC, ABRState *State);
    /** Draw a compass for this viewer, including when the view target is a spectator.
     * @param CameraYaw Actual rendered camera yaw in degrees.
     */
    void Compass(double CameraYaw);
    void Map(ABRClient *PC, ABRState *State);
    void Dinner(ABRClient *PC, ABRState *State);
    /** Expose pointer events to the visible HUD controls and the editable room address. */
    void ShowMenuInput(bool bVisible, bool bShowAddress);
    /** Match a native Slate press to the last drawn control across viewport and DPI scales. */
    FReply MenuPointerDown(const FGeometry &Geometry, const FPointerEvent &Event);
};
