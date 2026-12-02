#include "BRHUD.h"
#include "BRArena.h"
#include "BRClient.h"
#include "BRFighter.h"
#include "BRGameInstance.h"
#include "BRGeometry.h"
#include "BRPickup.h"
#include "BRSedan.h"
#include "BRState.h"
#include "../Domain/BlueZone.h"
#include "../Domain/Compass.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/LocalPlayer.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Kismet/GameplayStatics.h"
#include "Input/Events.h"
#include "Input/Reply.h"
#include "Styling/CoreStyle.h"
#include "Widgets/Input/SEditableTextBox.h"
#include "Widgets/Layout/SBorder.h"
#include "Widgets/Layout/SConstraintCanvas.h"
#include "Widgets/SWeakWidget.h"

namespace
{
const FLinearColor Ink(.024f, .031f, .037f, .94f), Card(.065f, .080f, .080f, .94f),
    Gold(.99f, .74f, .24f), Muted(.66f, .74f, .70f);
FString SlotName(const FBRStack &S)
{
    if (S.Kind < 0) return TEXT("Empty");
    FString Label = FString::Printf(TEXT("%s   %d"), *BRGeometry::ItemName(S.Kind), S.Quantity);
    if (S.Sight >= 0) Label += TEXT("   /   ") + BRGeometry::ItemName(S.Sight);
    return Label;
}
FString Clock(double S)
{
    int32 N = FMath::Max(0, FMath::CeilToInt(S));
    return FString::Printf(TEXT("%d:%02d"), N / 60, N % 60);
}
} // namespace

void ABRHUD::Label(FString Text, float X, float Y, float Scale, FLinearColor Colour)
{
    DrawText(Text, Colour, X * SX, Y * SY, GEngine->GetMediumFont(), Scale * FMath::Min(SX, SY), false);
}
void ABRHUD::Bar(float X, float Y, float W, float H, FLinearColor Colour)
{
    DrawRect(Colour, X * SX, Y * SY, W * SX, H * SY);
}
void ABRHUD::Button(FString Title, float X, float Y, float W, float H, FString Action, int32 Value)
{
    Bar(X, Y, W, H, Card);
    Bar(X, Y, 3, H, Gold);
    Label(Title, X + 12, Y + 7, 1.15);
    FBRHit Hit;
    Hit.Bounds = FBox2D(FVector2D(X, Y), FVector2D(X + W, Y + H));
    Hit.Action = Action;
    Hit.Value = Value;
    Actions.Add(Hit);
}
void ABRHUD::Ring(FVector2D Centre, double Radius, FLinearColor C, float Thickness)
{
    FVector2D Last = Centre + FVector2D(Radius, 0);
    for (int I = 1; I <= 96; ++I)
    {
        const double A = 2 * PI * I / 96;
        const FVector2D P = Centre + FVector2D(FMath::Cos(A), FMath::Sin(A)) * Radius;
        DrawLine(Last.X * SX, Last.Y * SY, P.X * SX, P.Y * SY, C, Thickness * FMath::Min(SX, SY));
        Last = P;
    }
}
void ABRHUD::SightPicture(int32 Power)
{
    const FVector2D Centre(640, 360);
    const FLinearColor Housing(.022f, .026f, .027f), Lip(.13f, .14f, .14f), Dot(1.f, .11f, .055f);
    if (Power == 1)
    {
        const FVector2D Rim[] = {{490,445}, {478,326}, {500,270}, {535,253}, {745,253},
                                 {780,270}, {802,326}, {790,445}, {751,466}, {529,466}};
        for (int32 I = 0; I < UE_ARRAY_COUNT(Rim); ++I)
        {
            const auto &A = Rim[I], &B = Rim[(I+1) % UE_ARRAY_COUNT(Rim)];
            DrawLine(A.X * SX, A.Y * SY, B.X * SX, B.Y * SY, Housing, 12.f * FMath::Min(SX,SY));
            DrawLine(A.X * SX, (A.Y-3) * SY, B.X * SX, (B.Y-3) * SY, Lip, 2.f * FMath::Min(SX,SY));
        }
        Bar(561, 464, 158, 15, Housing);
        Ring(Centre, 3.4, Dot.CopyWithNewOpacity(.42f), 2.6f);
        Bar(638.6f, 358.6f, 2.8f, 2.8f, Dot);
        return;
    }
    const float Radius = Power == 2 ? 239.f : 224.f;
    const FLinearColor Shade(.012f, .016f, .017f, .92f);
    for (int32 Y = 0; Y < 720; Y += 4)
    {
        const float Offset = Y + 2.f - 360.f;
        const float Half = FMath::Sqrt(FMath::Max(0.f, Radius * Radius - Offset * Offset));
        Bar(0, Y, 640.f - Half, 4, Shade);
        Bar(640.f + Half, Y, 640.f - Half, 4, Shade);
    }
    Ring(Centre, Radius + 10, Housing, 23.f);
    Ring(Centre, Radius + 21, Lip, 2.f);
    Ring(Centre, Radius - 2, FLinearColor(.06f, .09f, .09f, .83f), 6.f);
    if (Power == 2)
    {
        Ring(Centre, 13, FLinearColor(.38f, .88f, .50f), 2.4f);
        Bar(638.5f, 358.5f, 3, 3, FLinearColor(.52f, 1.f, .62f));
    }
    else
    {
        Bar(640 - Radius + 2, 359.4f, Radius - 8, 1.3f, Housing);
        Bar(646, 359.4f, Radius - 8, 1.3f, Housing);
        Bar(639.4f, 360 - Radius + 2, 1.3f, Radius - 8, Housing);
        Bar(639.4f, 366, 1.3f, Radius - 8, Housing);
        Bar(638.6f, 358.6f, 2.8f, 2.8f, Dot);
    }
}

void ABRHUD::ShowMenuInput(bool bVisible, bool bShowAddress)
{
    UGameViewportClient *View = GetOwningPlayerController()->GetLocalPlayer()
                                    ? GetOwningPlayerController()->GetLocalPlayer()->ViewportClient
                                    : nullptr;
    if (!View)
        return;
    if (!bVisible)
    {
        if (Entry)
        {
            View->RemoveViewportWidgetContent(Entry.ToSharedRef());
            Entry.Reset();
            Address.Reset();
        }
        return;
    }
    if (Entry)
    {
        Address->SetVisibility(bShowAddress ? EVisibility::Visible : EVisibility::Collapsed);
        return;
    }
    auto *GI = GetWorld()->GetGameInstance<UBRGameInstance>();
    SAssignNew(Entry, SConstraintCanvas).Visibility(EVisibility::SelfHitTestInvisible) +
        SConstraintCanvas::Slot()
            .Anchors(FAnchors(0, 0, 1, 1))
            .Offset(FMargin(0))
            .ZOrder(0)
            [SNew(SBorder)
                .BorderImage(FCoreStyle::Get().GetBrush("NoBrush"))
                .OnMouseButtonDown_UObject(this, &ABRHUD::MenuPointerDown)] +
        SConstraintCanvas::Slot()
            .Anchors(FAnchors(.5f, .5f))
            .Offset(FMargin(-190, -12, 380, 44))
            .Alignment(FVector2D(0, 0))
            .ZOrder(1)
            [SAssignNew(Address, SEditableTextBox)
                .Visibility(bShowAddress ? EVisibility::Visible : EVisibility::Collapsed)
                .HintText(FText::FromString(TEXT("Room address")))
                .Text(FText::FromString(GI ? GI->Address : TEXT("127.0.0.1:7777")))];
    View->AddViewportWidgetContent(Entry.ToSharedRef(), 5);
}
FReply ABRHUD::MenuPointerDown(const FGeometry &Geometry, const FPointerEvent &Event)
{
    const FVector2D Size = Geometry.GetLocalSize();
    if (Event.GetEffectingButton() != EKeys::LeftMouseButton || Size.X <= 0 || Size.Y <= 0)
        return FReply::Unhandled();
    const FVector2D Local = Geometry.AbsoluteToLocal(Event.GetScreenSpacePosition());
    return Activate(Local.X * 1280.f * SX / Size.X, Local.Y * 720.f * SY / Size.Y)
               ? FReply::Handled()
               : FReply::Unhandled();
}
void ABRHUD::EndPlay(const EEndPlayReason::Type Reason)
{
    if (GetOwningPlayerController() && GetOwningPlayerController()->GetLocalPlayer())
        ShowMenuInput(false, false);
    Super::EndPlay(Reason);
}
void ABRHUD::Main(ABRClient *PC)
{
    Bar(0, 0, 1280, 720, Ink);
    Label(TEXT("DINNER AT THE RIDGE"), 444, 185, 1.83, Gold);
    Label(TEXT("A LAN battle royale for squads of four"), 452, 260, 1.1);
    Label(TEXT("Room address"), 452, 311, 1.06, Muted);
    Button(TEXT("Host a room"), 450, 421, 175, 48, TEXT("host"));
    Button(TEXT("Join room"), 648, 421, 180, 48, TEXT("join"));
    if (auto *GI = GetWorld()->GetGameInstance<UBRGameInstance>())
        Label(GI->Notice, 360, 503, 1, Gold);
}
void ABRHUD::Lobby(ABRClient *PC, ABRState *S)
{
    Bar(0, 0, 1280, 720, Ink);
    Label(TEXT("SQUAD ROOM"), 52, 32, 1.85, Gold);
    int Connected = 0;
    for (const auto &Seat : S->Roster)
        Connected += Seat.bConnected;
    Label(FString::Printf(TEXT("%d / 40 connected"), Connected), 1008, 43, 1.05);
    Label(TEXT("Choose one of ten squads. Four ready players fill a squad."), 54, 100, .93, Muted);
    for (int Team = 0; Team < 10; ++Team)
    {
        const float X = 50 + (Team % 5) * 240, Y = 153 + (Team / 5) * 186;
        Button(FString::Printf(TEXT("Squad %02d"), Team + 1), X, Y, 220, 165, TEXT("squad"), Team);
        int Line = 0;
        for (const auto &Seat : S->Roster)
            if (Seat.Squad == Team)
            {
                Label(FString::Printf(TEXT("%s  %s"), Seat.bReady ? TEXT("+") : TEXT("-"), *Seat.Label),
                      X + 12, Y + 42 + Line++ * 24, 1.0,
                      Seat.Identity == PC->Identity ? Gold : FLinearColor::White);
            }
        while (Line < 4)
            Label(TEXT("Open seat"), X + 12, Y + 42 + Line++ * 24, 1.0, Muted);
    }
    const auto *Mine = S->Seat(PC->Identity);
    Button(Mine && Mine->bReady ? TEXT("Cancel ready") : TEXT("Ready"), 54, 555, 205, 49,
           TEXT("ready"));
    if (S->Phase == EBRPhase::Countdown)
        Label(TEXT("Starting in ") + Clock(S->CountdownEnd - S->GetServerWorldTimeSeconds()), 298, 562,
              1.2, Gold);
    else
        Label(TEXT("Waiting for full, ready squads"), 298, 562, .95, Muted);
}
void ABRHUD::Map(ABRClient *PC, ABRState *S)
{
    const FVector2D Centre(640, 353);
    const double Scale = .66;
    Bar(285, 20, 710, 673, Ink);
    Bar(342, 57, 596, 592, FLinearColor(.18f, .23f, .15f));
    // Cache heights from the playable landscape. The small elevation bands remain visible under the zone.
    static const TArray<float> Elevations = []
    {
        TArray<float> Result;
        for (int Y = -440; Y <= 440; Y += 20)
            for (int X = -440; X <= 440; X += 20)
                Result.Add(ABRArena::TerrainHeight(X * 100., Y * 100.) * .01);
        return Result;
    }();
    int Cell = 0;
    for (int Y = -440; Y <= 440; Y += 20)
        for (int X = -440; X <= 440; X += 20)
        {
            const float Height = Elevations[Cell++];
            if (Height >= 6)
                Bar(Centre.X + (X - 10) * Scale, Centre.Y + (Y - 10) * Scale, 20 * Scale, 20 * Scale,
                    FLinearColor(.39f, .33f, .21f, FMath::Min(.84f, .14f + FMath::FloorToFloat(Height / 8.f) * .12f)));
        }
    for (int I = -4; I <= 4; ++I)
    {
        Bar(Centre.X + I * 66, Centre.Y - 295, 1, 590, Muted.CopyWithNewOpacity(.32));
        Bar(Centre.X - 295, Centre.Y + I * 66, 590, 1, Muted.CopyWithNewOpacity(.32));
    }
    Bar(343, 351, 594, 4, FLinearColor(.53f, .49f, .39f));
    // These footprints share the locations of the ten enterable buildings.
    for (const FVector2D Site : {FVector2D(-90, 23), {-70, 26}, {-65, -28}, {70, -22},
                                 {218, 19}, {232, -16.5}, {249, 27}, {276, -24.5}, {303, 20.5}, {333, -28.5}})
        Bar(Centre.X + Site.X * Scale - 3, Centre.Y + Site.Y * Scale - 2, 7, 5, FLinearColor(.7f, .45f, .29f));
    Label(TEXT("East cottages"), 802, 377, 1.00);
    Label(TEXT("Farm"), 558, 360, 1.00);
    Label(TEXT("Depot"), 685, 327, 1.00);
    Label(TEXT("Ridge"), 665, 377, 1.00);
    const FVector2D Tower = Centre + FVector2D(ABRArena::WaterTower.X, ABRArena::WaterTower.Y) * (.01 * Scale);
    Bar(Tower.X - 4, Tower.Y - 4, 8, 8, Gold);
    Bar(Tower.X - 1, Tower.Y - 32, 2, 28, Gold);
    Bar(Tower.X - 44, Tower.Y - 54, 90, 24, Ink);
    Label(TEXT("Water tower"), Tower.X - 40, Tower.Y - 51, 1.0);
    const auto Z = Dinner::WallAt(S->GetServerWorldTimeSeconds() - S->StartSeconds);
    Ring(Centre + FVector2D(Z.Current.X, Z.Current.Y) * Scale, Z.Current.Radius * Scale,
         FLinearColor(.12f, .55f, 1));
    const FVector2D Destination = Centre + FVector2D(Z.Destination.X, Z.Destination.Y) * Scale;
    if (Z.Destination.Radius > 0)
        Ring(Destination, Z.Destination.Radius * Scale, FLinearColor::White);
    else
        Bar(Destination.X - 2, Destination.Y - 2, 4, 4, FLinearColor::White);
    const FBRSeat *Viewer = S->Seat(PC->Identity);
    for (TActorIterator<ABRFighter> It(GetWorld()); It; ++It)
        if (Viewer && It->Squad == Viewer->Squad)
        {
            const FVector P = It->GetActorLocation();
            Bar(Centre.X + P.X * .01 * Scale - 3, Centre.Y + P.Y * .01 * Scale - 3, 7, 7,
                *It == PC->Fighter() ? Gold : FLinearColor::White);
        }
    Bar(342, 600, 107, 44, Ink);
    Label(TEXT("100 m"), 350, 603, 1.10, FLinearColor::White);
    Bar(350, 636, 66, 3, FLinearColor::White);
    Label(TEXT("M   Close map"), 343, 656, .78, Muted);
    if (const auto *Player = PC->Fighter())
    {
        const FVector At = Player->GetActorLocation() * .01;
        Label(FString::Printf(TEXT("Grid  X %.1f   Y %.1f   H %.0f"), At.X, At.Y,
                              FRotator::ClampAxis(PC->GetControlRotation().Yaw)),
              525, 648, 1.30, FLinearColor::White);
    }
}
void ABRHUD::Compass(double CameraYaw)
{
    static const TCHAR *const Directions[] = {
        TEXT("N"), TEXT("NE"), TEXT("E"), TEXT("SE"), TEXT("S"), TEXT("SW"), TEXT("W"), TEXT("NW")};
    const double Bearing = Dinner::CompassBearing(CameraYaw);
    constexpr float Centre = 640.f, PixelsPerDegree = 6.f;
    const int32 First = 5 * FMath::CeilToInt((Bearing - 44.) / 5.);
    const int32 Last = 5 * FMath::FloorToInt((Bearing + 44.) / 5.);
    for (int32 Tick = First; Tick <= Last; Tick += 5)
    {
        const float X = Centre + (Tick - Bearing) * PixelsPerDegree;
        const int32 Value = (Tick + 360) % 360;
        const bool Labelled = Value % 15 == 0;
        Bar(X - 1, 12, 3, Labelled ? 10 : 5, Ink);
        Bar(X, 12, 1, Labelled ? 8 : 4, FLinearColor::White);
        if (Labelled)
        {
            const bool Cardinal = Value % 45 == 0;
            const FString Text = Cardinal ? FString(Directions[Value / 45]) : FString::FromInt(Value);
            float W = 0.f, H = 0.f;
            const float FontScale = Cardinal ? .89f : .72f;
            GetTextSize(Text, W, H, GEngine->GetMediumFont(), FontScale * FMath::Min(SX, SY));
            const float Left = X - W / (2.f * SX);
            Label(Text, Left + 1, 23, FontScale, FLinearColor::Black);
            Label(Text, Left, 22, FontScale);
        }
    }
    Bar(Centre - 1, 4, 3, 9, Gold);
    Bar(Centre - 19, 40, 38, 20, Ink);
    const int32 DisplayBearing = FMath::RoundToInt32(Bearing) % 360;
    Label(FString::Printf(TEXT("%03d"), DisplayBearing), Centre - 13, 40, .80, Gold);
}

void ABRHUD::Round(ABRClient *PC, ABRState *S)
{
    auto *Pawn = PC->Fighter();
    const FBRSeat *Mine = S->Seat(PC->Identity);
    const int32 OpticalView = Pawn && !PC->MenuMode() ? Pawn->AimedSightPower() : 0;
    if (OpticalView) SightPicture(OpticalView);
    TSet<int32> LivingTeams;
    int Live = 0;
    for (const auto &Seat : S->Roster)
        if (Seat.bAlive)
        {
            ++Live;
            LivingTeams.Add(Seat.Squad);
        }
    Bar(940, 24, 303, 64, Ink);
    Label(FString::Printf(TEXT("%d alive   /   %d squads"), Live, LivingTeams.Num()), 957, 38, 1.22);
    if (!Pawn || PC->bEliminated)
    {
        Bar(375, 222, 530, 240, Ink);
        Label(PC->bEliminated ? TEXT("ELIMINATED") : TEXT("WAITING FOR NEXT ROUND"), 402, 255, 1.55,
              Gold);
        Label(PC->bReturned ? TEXT("Waiting in the lobby for the result.")
                            : TEXT("Your squad continues while a teammate is alive."),
              402, 325, .9);
        if (PC->bEliminated && !PC->bReturned)
            Button(TEXT("Return to lobby"), 402, 381, 229, 46, TEXT("wait"));
        if (PC->bMap)
        {
            Actions.Reset();
            Map(PC, S);
        }
        return;
    }
    int Row = 0;
    Bar(24, 24, 245, 129, Ink);
    for (const auto &Seat : S->Roster)
        if (Mine && Seat.Squad == Mine->Squad)
            Label(FString::Printf(TEXT("%s   %s"), Seat.bAlive ? TEXT("IN") : TEXT("OUT"), *Seat.Label),
                  39, 34 + Row++ * 27, .83, Seat.Identity == PC->Identity ? Gold : FLinearColor::White);
    const auto Z = Dinner::WallAt(S->GetServerWorldTimeSeconds() - S->StartSeconds);
    Bar(942, 96, 301, 57, Ink);
    Label(FString::Printf(TEXT("Phase %d   %s  %s"), Z.Phase,
                          Z.Closed    ? TEXT("Closed")
                          : Z.Closing ? TEXT("Closing")
                                      : TEXT("Holds"),
                          *Clock(Z.SecondsLeft)),
          957, 109, .9);
    const FVector Pos = Pawn->GetActorLocation();
    if (Dinner::IsExposed(Z, Pos.X / 100., Pos.Y / 100.))
        Label(TEXT("OUTSIDE THE BLUE ZONE"), 476, 91, 1.23, FLinearColor(.6f, .84f, 1));
    Bar(410, 632, 460, 70, Ink);
    Label(FString::Printf(TEXT("HP   %d"), Pawn->Health), 429, 642, .86);
    Bar(430, 676, 185, 7, Card);
    Bar(430, 676, 1.85 * Pawn->Health, 7, Gold);
    const auto Held = PC->Pack.Active == 0 ? PC->Pack.First : PC->Pack.Second;
    const int Reserve = Held.Kind == 0   ? PC->Pack.Heavy
                        : Held.Kind == 3 ? PC->Pack.Rockets
                                         : PC->Pack.Light;
    Label(
        FString::Printf(TEXT("%s   %d / %d"), *BRGeometry::ItemName(Held.Kind), Held.Quantity, Reserve),
        635, 644, .95);
    if (Held.Kind >= 0 && Held.Kind < 3)
        Label(Held.bFullAuto ? TEXT("AUTO") : TEXT("SEMI"), 810, 645, .76, Gold);
    Label(PC->Pack.bReloading
              ? TEXT("Reloading...")
              : FString::Printf(TEXT("1  %s     2  %s"), *BRGeometry::ItemName(PC->Pack.First.Kind),
                                *BRGeometry::ItemName(PC->Pack.Second.Kind)),
          635, 672, .72, Muted);
    if (PC->bMap)
    {
        Map(PC, S);
        return;
    }
    if (PC->bMenu)
    {
        Bar(355, 127, 570, 470, Ink);
        Label(TEXT("Controls"), 394, 158, 1.6, Gold);
        const TCHAR *Lines[] = {TEXT("WASD move    Mouse look    Shift sprint    V view"),
                                TEXT("C crouch    Space jump / brake"),
                                TEXT("Hold right mouse to aim    Left mouse fire    B semi / auto    R reload"),
                                TEXT("1 / 2 select slot    E search / enter / leave car"),
                                TEXT("Q cycle nearby targets    Tab inventory    M map"),
                                TEXT("W/S drive    A/D steer    Esc close")};
        for (int I = 0; I < UE_ARRAY_COUNT(Lines); ++I)
            Label(Lines[I], 394, 231 + I * 40, .85);
        Button(TEXT("Back to match"), 394, 508, 221, 44, TEXT("close"));
        return;
    }
    if (PC->bInventory || PC->Search)
    {
        Bar(228, 132, 824, 427, Ink);
        Label(PC->Search ? (PC->Search->bBody ? TEXT("Body inventory") : TEXT("Nearby loot"))
                         : TEXT("Inventory"),
              258, 160, 1.55, Gold);
        Label(TEXT("Carried"), 696, 230, .9, Muted);
        Label(TEXT("1   ") + SlotName(PC->Pack.First), 692, 270);
        Label(TEXT("2   ") + SlotName(PC->Pack.Second), 692, 307);
        Label(FString::Printf(TEXT("7.62 mm   %d     5.56 mm   %d"), PC->Pack.Heavy, PC->Pack.Light),
              692, 365, .78);
        Label(FString::Printf(TEXT("Rockets   %d"), PC->Pack.Rockets), 692, 394, .78);
        Label(TEXT("Helmet   ") + BRGeometry::ItemName(PC->Pack.Helmet ? 6 + PC->Pack.Helmet : -1),
              692, 426, .78);
        Label(TEXT("Vest        ") + BRGeometry::ItemName(PC->Pack.Vest ? 9 + PC->Pack.Vest : -1),
              692, 451, .78);
        if (PC->Search && PC->PendingItem >= 0)
        {
            Label(TEXT("Which weapon will you leave here?"), 260, 219, .83);
            Button(TEXT("Replace 1   ") + SlotName(PC->Pack.First), 260, 265, 350, 40, TEXT("replace"),
                   0);
            Button(TEXT("Replace 2   ") + SlotName(PC->Pack.Second), 260, 313, 350, 40, TEXT("replace"),
                   1);
            Button(TEXT("Cancel exchange"), 260, 370, 245, 41, TEXT("cancel"));
        }
        else if (PC->Search)
        {
            for (int I = 0; I < PC->Search->Contents.Num(); ++I)
            {
                const auto &Stack = PC->Search->Contents[I];
                FString Title = FString::Printf(TEXT("%s    %s %d"), *BRGeometry::ItemName(Stack.Kind),
                                                Stack.Kind < 4 ? TEXT("loaded") : TEXT("x"), Stack.Quantity);
                if (Stack.Sight >= 0) Title += TEXT("   /   ") + BRGeometry::ItemName(Stack.Sight);
                Button(Title,
                       260, 225 + I * 44, 350, 38, TEXT("take"), I);
                Actions.Last().Source = PC->Search;
                Actions.Last().Revision = PC->Search->Revision;
            }
            if (!PC->Search->Contents.Num())
                Label(TEXT("Empty"), 260, 246, .95, Muted);
        }
        Button(TEXT("Close"), 826, 490, 172, 38, TEXT("close"));
        return;
    }
    if (GetWorld()->GetTimeSeconds() < PC->NoticeUntil)
        Label(PC->Notice, 386, 511, 1.0, Gold);
    if (Pawn->bDriving)
    {
        Label(TEXT("E   Leave sedan"), 535, 573, .92, Gold);
        return;
    }
    const auto Targets = PC->Interactables();
    if (AActor *Target = PC->SelectedTarget(Targets))
    {
        FString Name = TEXT("Enter sedan");
        if (auto *Bag = Cast<ABRPickup>(Target))
            Name = Bag->bBody            ? TEXT("Search body")
                   : Bag->Contents.Num() ? BRGeometry::ItemName(Bag->Contents[0].Kind)
                                         : TEXT("Empty");
        Bar(493, 557, 300, 43, Ink);
        Label(TEXT("E   ") + Name + (Targets.Num() > 1 ? TEXT("     Q  Next") : TEXT("")), 505, 568,
              .98, Gold);
    }
    if (!OpticalView)
    {
        Bar(637, 359, 7, 2, FLinearColor::White);
        Bar(640, 356, 2, 8, FLinearColor::White);
    }
}
void ABRHUD::Dinner(ABRClient *PC, ABRState *State)
{
    Bar(0, 12, 1280, 124, Ink);
    Label(State->Winner < 0 ? TEXT("DRAW") : TEXT("Winner Winner Chicken Dinner"), 59, 31, 1.8, Gold);
    if (State->Winner >= 0)
    {
        FString Roster;
        for (const auto &Seat : State->Roster)
            if (Seat.Squad == State->Winner)
            {
                if (!Roster.IsEmpty())
                    Roster += TEXT("  /  ");
                Roster += Seat.Label;
            }
        Label(FString::Printf(TEXT("Squad %02d    %s"), State->Winner + 1, *Roster), 62, 96, .91);
    }
    if (State->GetServerWorldTimeSeconds() - State->ResultSeconds >= 3)
        Button(TEXT("Return to lobby"), 965, 626, 254, 50, TEXT("rematch"));
}
void ABRHUD::DrawHUD()
{
    Super::DrawHUD();
    auto *PC = Cast<ABRClient>(GetOwningPlayerController());
    if (!Canvas || !PC)
        return;
    SX = Canvas->SizeX / 1280.f;
    SY = Canvas->SizeY / 720.f;
    Actions.Reset();
    auto *S = GetWorld()->GetGameState<ABRState>();
    const bool bMainMenu = !S || !S->bRoom;
    ShowMenuInput(PC->MenuMode(), bMainMenu);
    if (bMainMenu)
    {
        Main(PC);
        return;
    }
    if (S->Phase == EBRPhase::Lobby || S->Phase == EBRPhase::Countdown)
        Lobby(PC, S);
    else if (S->Phase == EBRPhase::Result)
        Dinner(PC, S);
    else
    {
        Round(PC, S);
        FVector Eye;
        FRotator Facing;
        PC->GetPlayerViewPoint(Eye, Facing);
        Compass(Facing.Yaw);
    }
}
bool ABRHUD::Activate(float X, float Y)
{
    auto *PC = Cast<ABRClient>(GetOwningPlayerController());
    auto *S = GetWorld()->GetGameState<ABRState>();
    if (!PC)
        return false;
    const FVector2D Point(X / SX, Y / SY);
    for (const FBRHit &H : Actions)
    {
        if (!H.Bounds.IsInsideOrOn(Point))
            continue;
        if (H.Action == TEXT("host") || H.Action == TEXT("join"))
        {
            auto *GI = GetWorld()->GetGameInstance<UBRGameInstance>();
            if (!GI)
                return false;
            if (Address)
                GI->Address = Address->GetText().ToString().TrimStartAndEnd();
            GI->Notice.Empty();
            UE_LOG(LogTemp, Display, TEXT("Room menu activated: %s"), *H.Action);
            if (H.Action == TEXT("host"))
                UGameplayStatics::OpenLevel(this, TEXT("/Engine/Maps/Entry"), true,
                                            TEXT("listen?Room=1?SquadName=") + GI->Nickname);
            else if (!GI->Address.IsEmpty())
                PC->ClientTravel(GI->Address + TEXT("?SquadName=") + GI->Nickname, TRAVEL_Absolute);
        }
        else if (H.Action == TEXT("squad"))
            PC->Request(EBRInput::Squad, H.Value, nullptr);
        else if (H.Action == TEXT("ready") && S)
        {
            const auto *Mine = S->Seat(PC->Identity);
            if (Mine)
                PC->Request(EBRInput::Ready, !Mine->bReady, nullptr);
        }
        else if (H.Action == TEXT("close"))
            PC->ClosePanels();
        else if (H.Action == TEXT("cancel"))
            PC->PendingItem = -1;
        else if (H.Action == TEXT("wait"))
            PC->bReturned = true;
        else if (H.Action == TEXT("rematch"))
            PC->Request(EBRInput::Return, 0, nullptr);
        else if (H.Action == TEXT("take") && PC->Search && PC->Search == H.Source.Get() &&
                 PC->Search->Revision == H.Revision && PC->Search->Contents.IsValidIndex(H.Value))
        {
            if (PC->Search->Contents[H.Value].Kind < 4 && PC->Pack.First.Kind >= 0 &&
                PC->Pack.Second.Kind >= 0)
            {
                PC->PendingItem = H.Value;
                PC->PendingRevision = H.Revision;
            }
            else
                PC->TakeItem(PC->Search, H.Revision, H.Value, -1);
        }
        else if (H.Action == TEXT("replace") && PC->Search && PC->PendingItem >= 0)
        {
            PC->TakeItem(PC->Search, PC->PendingRevision, PC->PendingItem, H.Value);
            PC->PendingItem = -1;
        }
        return true;
    }
    return false;
}
