// Generic read-only UI geometry. Include once before GameObserve subsystem method definitions.
#include "Blueprint/UserWidget.h"
#include "Components/Button.h"
#include "Components/ScrollBox.h"
#include "Blueprint/WidgetTree.h"
#include "Components/CheckBox.h"
#include "Components/EditableText.h"
#include "Components/EditableTextBox.h"
#include "Components/Image.h"
#include "Components/RichTextBlock.h"
#include "Components/TextBlock.h"
#include "Components/WidgetComponent.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/PlayerController.h"
#include "UObject/UObjectIterator.h"
#include "Widgets/SWindow.h"
#include "Layout/WidgetPath.h"

static bool TO_UIMoveAtViewport(const FVector2D& ViewportPx)
{
 if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return false;
 auto& App=FSlateApplication::Get();const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
 const FVector2D Last=App.GetCursorPos(),Position=Origin+ViewportPx;App.SetCursorPos(Position);
 FPointerEvent Move(App.GetUserIndexForMouse(),FSlateApplication::CursorPointerIndex,Position,Last,TSet<FKey>(),EKeys::Invalid,0.f,App.GetModifierKeys());App.ProcessMouseMoveEvent(Move);return true;
}

// NEW UI only: keep legacy click trace semantics untouched.
static bool TO_UIClickAtViewport(const FVector2D& ViewportPx,const FKey& Button)
{
 if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return false;
 FSlateApplication& App=FSlateApplication::Get();const auto Window=GEngine->GameViewport->GetWindow();
 const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
 const FVector2D Last=App.GetCursorPos(),Position=Origin+ViewportPx;App.SetCursorPos(Position);
 const uint32 User=App.GetUserIndexForMouse(),Pointer=FSlateApplication::CursorPointerIndex;
 FPointerEvent Move(User,Pointer,Position,Last,TSet<FKey>(),EKeys::Invalid,0.f,App.GetModifierKeys());App.ProcessMouseMoveEvent(Move);
 FPointerEvent Down(User,Pointer,Position,Position,TSet<FKey>({Button}),Button,0.f,App.GetModifierKeys());App.ProcessMouseButtonDownEvent(Window.IsValid()?Window->GetNativeWindow():nullptr,Down);
 FPointerEvent Up(User,Pointer,Position,Position,TSet<FKey>(),Button,0.f,App.GetModifierKeys());App.ProcessMouseButtonUpEvent(Up);return true;
}

// Read-only actual Slate source membership. Cached geometry/Outer ownership alone is insufficient.
static bool TO_UIHoverSourceAt(UWidget* Widget,const FVector2D& AbsolutePosition)
{
 if(!IsValid(Widget)||!FSlateApplication::IsInitialized())return false;
 const auto Slate=Widget->GetCachedWidget();if(!Slate.IsValid())return false;
 auto& App=FSlateApplication::Get();
 const FWidgetPath Path=App.LocateWindowUnderMouse(AbsolutePosition,App.GetInteractiveTopLevelWindows(),false,App.GetUserIndexForMouse());
 return Path.ContainsWidget(Slate.Get());
}
static bool TO_UIActualHoverSource(UWidget* Widget)
{
 return FSlateApplication::IsInitialized()&&TO_UIHoverSourceAt(Widget,FSlateApplication::Get().GetCursorPos());
}

struct FTO_WidgetGeometry
{
 UWidget* Widget=nullptr;
 FString Text,Kind,Space;
 bool Enabled=true,ReadOnly=false,CaptionOfButton=false;
 FVector2D Center=FVector2D::ZeroVector,Size=FVector2D::ZeroVector;
};

static FString TO_PlainRichText(const FString& Markup)
{
 FString Plain;
 for(int32 Index=0;Index<Markup.Len();++Index){
  if(Markup[Index]==TEXT('<')&&Index+1<Markup.Len()&&(FChar::IsAlpha(Markup[Index+1])||Markup[Index+1]==TEXT('/'))){
   TCHAR Quote=0;int32 End=Index+1;
   for(;End<Markup.Len();++End){const TCHAR Ch=Markup[End];if(Quote){if(Ch==Quote)Quote=0;}else if(Ch==TEXT('\'')||Ch==TEXT('"'))Quote=Ch;else if(Ch==TEXT('>'))break;}
   if(End<Markup.Len()){Index=End;continue;}
  }
  Plain.AppendChar(Markup[Index]);
 }
 // Decode once after stripping markup, so escaped literal angle brackets remain visible text.
 Plain.ReplaceInline(TEXT("&lt;"),TEXT("<"));Plain.ReplaceInline(TEXT("&gt;"),TEXT(">"));
 Plain.ReplaceInline(TEXT("&quot;"),TEXT("\""));Plain.ReplaceInline(TEXT("&apos;"),TEXT("'"));
 Plain.ReplaceInline(TEXT("&amp;"),TEXT("&"));return Plain;
}

static UUserWidget* TO_UIOwningRoot(UWidget* Widget)
{
 UUserWidget* Root=Cast<UUserWidget>(Widget);
 for(UObject* Outer=Widget?Widget->GetOuter():nullptr;Outer;Outer=Outer->GetOuter())if(UUserWidget* User=Cast<UUserWidget>(Outer))Root=User;
 for(int32 Depth=0;Root&&Depth<64;++Depth){UWidget* Parent=Root->GetParent();UUserWidget* Up=Parent?Parent->GetTypedOuter<UUserWidget>():nullptr;if(!Up||Up==Root)break;Root=Up;}
 return Root;
}

static UWidget* TO_UIParent(UWidget* Widget)
{
 if(!Widget)return nullptr;if(UWidget* Parent=Widget->GetParent())return Parent;
 UUserWidget* Outer=Widget->GetTypedOuter<UUserWidget>();return Outer!=Widget?Outer:nullptr;
}

static bool TO_UIEffectivelyEnabled(UWidget* Widget)
{
 TSet<UWidget*> Seen;
 for(UWidget* Node=Widget;Node&&!Seen.Contains(Node);Node=TO_UIParent(Node)){
  Seen.Add(Node);if(!Node->GetIsEnabled())return false;
 }
 return true;
}

static bool TO_UIEffectivelyVisible(UWidget* Widget)
{
 if(!IsValid(Widget)||!Widget->IsVisible()||!Widget->GetCachedWidget().IsValid())return false;
 float Alpha=Widget->GetRenderOpacity();
 if(UTextBlock* Text=Cast<UTextBlock>(Widget))Alpha*=Text->GetColorAndOpacity().GetSpecifiedColor().A;
 if(UImage* Image=Cast<UImage>(Widget))Alpha*=Image->GetColorAndOpacity().A;
 TSet<const UWidget*> Seen;Seen.Add(Widget);
 for(UWidget* Parent=Widget->GetParent();Parent;Parent=Parent->GetParent()){
  if(Seen.Contains(Parent))break;Seen.Add(Parent);if(!Parent->IsVisible())return false;Alpha*=Parent->GetRenderOpacity();
 }
 for(UObject* Outer=Widget->GetOuter();Outer;Outer=Outer->GetOuter())if(UUserWidget* User=Cast<UUserWidget>(Outer)){
  if(Seen.Contains(User))continue;Seen.Add(User);if(!User->IsVisible())return false;Alpha*=User->GetRenderOpacity();
 }
 return Alpha>0.05f;
}

static bool TO_UIClippingContains(UWidget* Widget,const FVector2D& AbsoluteCenter)
{
 for(UWidget* Parent=Widget->GetParent();Parent;Parent=Parent->GetParent()){
  if(Parent->GetClipping()==EWidgetClipping::Inherit)continue;
  const FGeometry& Geometry=Parent->GetCachedGeometry();const FVector2D Local=Geometry.AbsoluteToLocal(AbsoluteCenter),Size=Geometry.GetLocalSize();
  if(Local.X<0||Local.Y<0||Local.X>Size.X||Local.Y>Size.Y)return false;
 }
 return true;
}

static void TO_CollectWidgetGeometry(UWorld* World,APlayerController* PC,TArray<FTO_WidgetGeometry>& Out)
{
 Out.Reset();if(!World||!PC||!GEngine||!GEngine->GameViewport)return;
 FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);if(ViewSize.X<=0||ViewSize.Y<=0)return;
 const TSharedPtr<SWindow> ViewWindow=GEngine->GameViewport->GetWindow();
 const FVector2D WindowOrigin=ViewWindow.IsValid()?ViewWindow->GetPositionInScreen():FVector2D::ZeroVector;
 TMap<UUserWidget*,UWidgetComponent*> WorldWidgets;
 for(TObjectIterator<UWidgetComponent> It;It;++It){UWidgetComponent* Component=*It;
  if(Component->GetWorld()!=World||!Component->IsVisible()||Component->GetWidgetSpace()!=EWidgetSpace::World||Component->GetGeometryMode()!=EWidgetGeometryMode::Plane)continue;
  if(Component->GetOwner()&&Component->GetOwner()->IsHidden())continue;
  if(UUserWidget* Root=Component->GetUserWidgetObject())WorldWidgets.Add(Root,Component);
 }
 int32 Budget=10000;
 for(TObjectIterator<UWidget> It;It&&Budget>0;++It,--Budget){
  UWidget* Widget=*It;if(Widget->GetWorld()!=World||!TO_UIEffectivelyVisible(Widget))continue;
  FTO_WidgetGeometry Item;Item.Widget=Widget;Item.Enabled=TO_UIEffectivelyEnabled(Widget);
  if(UTextBlock* Text=Cast<UTextBlock>(Widget)){Item.Kind=TEXT("text");Item.Text=Text->GetText().ToString();}
  else if(URichTextBlock* Rich=Cast<URichTextBlock>(Widget)){Item.Kind=TEXT("rich_text");Item.Text=TO_PlainRichText(Rich->GetText().ToString());}
  else if(Widget->IsA<UButton>())Item.Kind=TEXT("button");
  else if(Widget->IsA<UImage>())Item.Kind=TEXT("image");
  else if(UEditableTextBox* Edit=Cast<UEditableTextBox>(Widget)){Item.Kind=TEXT("editable");Item.ReadOnly=Edit->GetIsReadOnly();Item.Text=Edit->GetText().IsEmpty()?Edit->GetHintText().ToString():Edit->GetText().ToString();}
  else if(UEditableText* InlineEdit=Cast<UEditableText>(Widget)){Item.Kind=TEXT("editable");Item.ReadOnly=InlineEdit->GetIsReadOnly();Item.Text=InlineEdit->GetText().IsEmpty()?InlineEdit->GetHintText().ToString():InlineEdit->GetText().ToString();}
  else continue;
  const FGeometry& Geometry=Widget->GetCachedGeometry();const FVector2D LocalSize=Geometry.GetLocalSize();
  if(LocalSize.X<1||LocalSize.Y<1)continue;
  const FVector2D AbsoluteCenter=Geometry.LocalToAbsolute(LocalSize*.5f);if(!TO_UIClippingContains(Widget,AbsoluteCenter))continue;
  UUserWidget* Root=TO_UIOwningRoot(Widget);UWidgetComponent* Component=WorldWidgets.FindRef(Root);
  TArray<FVector2D> Corners;Corners.Add(FVector2D(0,0));Corners.Add(FVector2D(LocalSize.X,0));Corners.Add(LocalSize);Corners.Add(FVector2D(0,LocalSize.Y));
  FVector2D Minimum(1e30,1e30),Maximum(-1e30,-1e30);bool Valid=true;
  if(Component){
   Item.Space=TEXT("world");const FVector2D Draw=Component->GetCurrentDrawSize(),RootSize=Root->GetCachedGeometry().GetLocalSize(),Pivot=Component->GetPivot();
   if(Draw.X<1||Draw.Y<1||RootSize.X<1||RootSize.Y<1)continue;
   auto Project=[&](const FVector2D& Absolute,FVector2D& Pixel){
    const FVector2D Local=Root->GetCachedGeometry().AbsoluteToLocal(Absolute)*Draw/RootSize;
    const FVector InPlane(0,-(Local.X-Draw.X*Pivot.X),-(Local.Y-Draw.Y*Pivot.Y));
    return PC->ProjectWorldLocationToScreen(Component->GetComponentTransform().TransformPosition(InPlane),Pixel,true);
   };
   const FVector2D RootCenter=Root->GetCachedGeometry().AbsoluteToLocal(AbsoluteCenter)*Draw/RootSize;
   if(RootCenter.X<0||RootCenter.Y<0||RootCenter.X>Draw.X||RootCenter.Y>Draw.Y||!Project(AbsoluteCenter,Item.Center))continue;
   for(const FVector2D& Corner:Corners){FVector2D Pixel;if(!Project(Geometry.LocalToAbsolute(Corner),Pixel)){Valid=false;break;}Minimum.X=FMath::Min(Minimum.X,Pixel.X);Minimum.Y=FMath::Min(Minimum.Y,Pixel.Y);Maximum.X=FMath::Max(Maximum.X,Pixel.X);Maximum.Y=FMath::Max(Maximum.Y,Pixel.Y);}
  }else{
   Item.Space=TEXT("screen");bool ScreenRoot=Root&&Root->IsInViewport();
   if(!ScreenRoot&&FSlateApplication::IsInitialized()){const auto Window=FSlateApplication::Get().FindWidgetWindow(Widget->GetCachedWidget().ToSharedRef());ScreenRoot=Window.IsValid()&&Window->IsVisible()&&!Window->IsVirtualWindow();}
   if(!ScreenRoot)continue;
   Item.Center=AbsoluteCenter-WindowOrigin;
   for(const FVector2D& Corner:Corners){const FVector2D Pixel=Geometry.LocalToAbsolute(Corner)-WindowOrigin;Minimum.X=FMath::Min(Minimum.X,Pixel.X);Minimum.Y=FMath::Min(Minimum.Y,Pixel.Y);Maximum.X=FMath::Max(Maximum.X,Pixel.X);Maximum.Y=FMath::Max(Maximum.Y,Pixel.Y);}
  }
  if(!Valid||Item.Center.X<0||Item.Center.Y<0||Item.Center.X>=ViewSize.X||Item.Center.Y>=ViewSize.Y)continue;
  Item.Size=Maximum-Minimum;if(Item.Size.X<1||Item.Size.Y<1)continue;
  Out.Add(MoveTemp(Item));
 }
 TArray<FTO_WidgetGeometry> Captions;
 for(auto& Item:Out){
  if(Item.Text.IsEmpty()||(Item.Kind!=TEXT("text")&&Item.Kind!=TEXT("rich_text")))continue;
  TSet<UWidget*> Seen;
  for(UWidget* Parent=TO_UIParent(Item.Widget);Parent&&!Seen.Contains(Parent);Parent=TO_UIParent(Parent)){
   Seen.Add(Parent);if(!Parent->IsA<UButton>())continue;
   Item.CaptionOfButton=true;
   for(const auto& Button:Out)if(Button.Widget==Parent&&Button.Kind==TEXT("button")){
    FTO_WidgetGeometry Caption=Button;Caption.Text=Item.Text;Caption.Enabled=Caption.Enabled&&Item.Enabled;Captions.Add(MoveTemp(Caption));break;
   }
   break;
  }
 }
 Out.Append(Captions);
 Out.StableSort([](const FTO_WidgetGeometry& A,const FTO_WidgetGeometry& B){
  const int32 AP=A.Kind==TEXT("button")?0:A.Kind==TEXT("editable")?1:2;
  const int32 BP=B.Kind==TEXT("button")?0:B.Kind==TEXT("editable")?1:2;return AP<BP;
 });
}

static bool TO_CollectWidgetGeometryEligible(UWorld* World,APlayerController* PC,TArray<FTO_WidgetGeometry>& Out,bool IncludeRowControls=false,FString* Failure=nullptr)
{
 Out.Reset();if(Failure)Failure->Reset();if(!World||!PC||!GEngine||!GEngine->GameViewport)return true;
 FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);if(ViewSize.X<=0||ViewSize.Y<=0)return true;
 const TSharedPtr<SWindow> ViewWindow=GEngine->GameViewport->GetWindow();
 const FVector2D WindowOrigin=ViewWindow.IsValid()?ViewWindow->GetPositionInScreen():FVector2D::ZeroVector;
 int32 Traversed=0,Eligible=0,ComponentsTraversed=0;
 auto Exhausted=[&](const TCHAR* Reason){Out.Reset();if(Failure)*Failure=Reason;UE_LOG(LogTemp,Warning,TEXT("GameObserve geometry_scan_exhausted reason=%s traversal=%d eligible=%d components=%d"),Reason,Traversed,Eligible,ComponentsTraversed);return false;};
 TMap<UUserWidget*,UWidgetComponent*> WorldWidgets;
 for(TObjectIterator<UWidgetComponent> It;It;++It){if(++ComponentsTraversed>100000)return Exhausted(TEXT("observer_geometry_component_budget"));UWidgetComponent* Component=*It;
  if(Component->GetWorld()!=World||!Component->IsVisible()||Component->GetWidgetSpace()!=EWidgetSpace::World||Component->GetGeometryMode()!=EWidgetGeometryMode::Plane)continue;
  if(Component->GetOwner()&&Component->GetOwner()->IsHidden())continue;
  if(UUserWidget* Root=Component->GetUserWidgetObject())WorldWidgets.Add(Root,Component);
 }
 // Traversal bounds enumeration; geometry budget counts only eligible current-world widgets.
 for(TObjectIterator<UWidget> It;It;++It){
  if(++Traversed>100000)return Exhausted(TEXT("observer_geometry_traversal_budget"));
  UWidget* Widget=*It;if(Widget->GetWorld()!=World||!TO_UIEffectivelyVisible(Widget))continue;
  if(++Eligible>10000)return Exhausted(TEXT("observer_geometry_work_budget"));
  FTO_WidgetGeometry Item;Item.Widget=Widget;Item.Enabled=TO_UIEffectivelyEnabled(Widget);
  if(UTextBlock* Text=Cast<UTextBlock>(Widget)){Item.Kind=TEXT("text");Item.Text=Text->GetText().ToString();}
  else if(URichTextBlock* Rich=Cast<URichTextBlock>(Widget)){Item.Kind=TEXT("rich_text");Item.Text=TO_PlainRichText(Rich->GetText().ToString());}
  else if(Widget->IsA<UButton>())Item.Kind=TEXT("button");
  else if(IncludeRowControls&&Widget->IsA<UCheckBox>())Item.Kind=TEXT("checkbox");
  else if(Widget->IsA<UImage>())Item.Kind=TEXT("image");
  else if(UEditableTextBox* Edit=Cast<UEditableTextBox>(Widget)){Item.Kind=TEXT("editable");Item.ReadOnly=Edit->GetIsReadOnly();Item.Text=Edit->GetText().IsEmpty()?Edit->GetHintText().ToString():Edit->GetText().ToString();}
  else if(UEditableText* InlineEdit=Cast<UEditableText>(Widget)){Item.Kind=TEXT("editable");Item.ReadOnly=InlineEdit->GetIsReadOnly();Item.Text=InlineEdit->GetText().IsEmpty()?InlineEdit->GetHintText().ToString():InlineEdit->GetText().ToString();}
  else continue;
  const FGeometry& Geometry=Widget->GetCachedGeometry();const FVector2D LocalSize=Geometry.GetLocalSize();
  if(LocalSize.X<1||LocalSize.Y<1)continue;
  const FVector2D AbsoluteCenter=Geometry.LocalToAbsolute(LocalSize*.5f);if(!TO_UIClippingContains(Widget,AbsoluteCenter))continue;
  UUserWidget* Root=TO_UIOwningRoot(Widget);UWidgetComponent* Component=WorldWidgets.FindRef(Root);
  TArray<FVector2D> Corners;Corners.Add(FVector2D(0,0));Corners.Add(FVector2D(LocalSize.X,0));Corners.Add(LocalSize);Corners.Add(FVector2D(0,LocalSize.Y));
  FVector2D Minimum(1e30,1e30),Maximum(-1e30,-1e30);bool Valid=true;
  if(Component){
   Item.Space=TEXT("world");const FVector2D Draw=Component->GetCurrentDrawSize(),RootSize=Root->GetCachedGeometry().GetLocalSize(),Pivot=Component->GetPivot();
   if(Draw.X<1||Draw.Y<1||RootSize.X<1||RootSize.Y<1)continue;
   auto Project=[&](const FVector2D& Absolute,FVector2D& Pixel){
    const FVector2D Local=Root->GetCachedGeometry().AbsoluteToLocal(Absolute)*Draw/RootSize;
    const FVector InPlane(0,-(Local.X-Draw.X*Pivot.X),-(Local.Y-Draw.Y*Pivot.Y));
    return PC->ProjectWorldLocationToScreen(Component->GetComponentTransform().TransformPosition(InPlane),Pixel,true);
   };
   const FVector2D RootCenter=Root->GetCachedGeometry().AbsoluteToLocal(AbsoluteCenter)*Draw/RootSize;
   if(RootCenter.X<0||RootCenter.Y<0||RootCenter.X>Draw.X||RootCenter.Y>Draw.Y||!Project(AbsoluteCenter,Item.Center))continue;
   for(const FVector2D& Corner:Corners){FVector2D Pixel;if(!Project(Geometry.LocalToAbsolute(Corner),Pixel)){Valid=false;break;}Minimum.X=FMath::Min(Minimum.X,Pixel.X);Minimum.Y=FMath::Min(Minimum.Y,Pixel.Y);Maximum.X=FMath::Max(Maximum.X,Pixel.X);Maximum.Y=FMath::Max(Maximum.Y,Pixel.Y);}
  }else{
   Item.Space=TEXT("screen");bool ScreenRoot=Root&&Root->IsInViewport();
   if(!ScreenRoot&&FSlateApplication::IsInitialized()){const auto Window=FSlateApplication::Get().FindWidgetWindow(Widget->GetCachedWidget().ToSharedRef());ScreenRoot=Window.IsValid()&&Window->IsVisible()&&!Window->IsVirtualWindow();}
   if(!ScreenRoot)continue;
   Item.Center=AbsoluteCenter-WindowOrigin;
   for(const FVector2D& Corner:Corners){const FVector2D Pixel=Geometry.LocalToAbsolute(Corner)-WindowOrigin;Minimum.X=FMath::Min(Minimum.X,Pixel.X);Minimum.Y=FMath::Min(Minimum.Y,Pixel.Y);Maximum.X=FMath::Max(Maximum.X,Pixel.X);Maximum.Y=FMath::Max(Maximum.Y,Pixel.Y);}
  }
  if(!Valid||Item.Center.X<0||Item.Center.Y<0||Item.Center.X>=ViewSize.X||Item.Center.Y>=ViewSize.Y)continue;
  Item.Size=Maximum-Minimum;if(Item.Size.X<1||Item.Size.Y<1)continue;
  Out.Add(MoveTemp(Item));
 }
 TArray<FTO_WidgetGeometry> Captions;
 for(auto& Item:Out){
  if(Item.Text.IsEmpty()||(Item.Kind!=TEXT("text")&&Item.Kind!=TEXT("rich_text")))continue;
  TSet<UWidget*> Seen;
  for(UWidget* Parent=TO_UIParent(Item.Widget);Parent&&!Seen.Contains(Parent);Parent=TO_UIParent(Parent)){
   Seen.Add(Parent);if(!Parent->IsA<UButton>())continue;
   Item.CaptionOfButton=true;
   for(const auto& Button:Out)if(Button.Widget==Parent&&Button.Kind==TEXT("button")){
    FTO_WidgetGeometry Caption=Button;Caption.Text=Item.Text;Caption.Enabled=Caption.Enabled&&Item.Enabled;Captions.Add(MoveTemp(Caption));break;
   }
   break;
  }
 }
 Out.Append(Captions);
 Out.StableSort([](const FTO_WidgetGeometry& A,const FTO_WidgetGeometry& B){
  const int32 AP=A.Kind==TEXT("button")?0:A.Kind==TEXT("editable")?1:2;
  const int32 BP=B.Kind==TEXT("button")?0:B.Kind==TEXT("editable")?1:2;return AP<BP;
 });
 return true;
}

// NEW semantic selectors only. Never change the legacy collector's parent/clip policy.
static UWidget* TO_UIStrictParent(UWidget* Widget)
{
 if(!IsValid(Widget))return nullptr;
 if(UWidget* Parent=Widget->GetParent())return Parent;
 UUserWidget* Owner=Widget->GetTypedOuter<UUserWidget>();
 return Owner&&Owner!=Widget&&Owner->WidgetTree&&Owner->WidgetTree->RootWidget==Widget?Owner:nullptr;
}
static bool TO_UISelectorPointContained(UWidget* Widget,const FVector2D& AbsolutePoint)
{
 if(!IsValid(Widget)||!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return false;
 FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);const auto Window=GEngine->GameViewport->GetWindow();
 if(!Window.IsValid()||ViewSize.X<=0||ViewSize.Y<=0)return false;
 const FVector2D Pixel=AbsolutePoint-Window->GetPositionInScreen();
 if(Pixel.X<0||Pixel.Y<0||Pixel.X>ViewSize.X||Pixel.Y>ViewSize.Y)return false;
 TSet<UWidget*> Seen;bool ViewportRoot=false,BypassNormalClips=false;
 for(UWidget* Node=Widget;Node;Node=TO_UIStrictParent(Node)){
  if(Seen.Num()>=128||Seen.Contains(Node)||!Node->IsVisible()||!Node->GetIsEnabled()||Node->GetRenderOpacity()<=.05f)return false;Seen.Add(Node);
  if(UUserWidget* User=Cast<UUserWidget>(Node))ViewportRoot|=User->IsInViewport();
  EWidgetClipping Clip=Node->GetClipping();
  if(Node==Widget){BypassNormalClips=Clip==EWidgetClipping::ClipToBoundsWithoutIntersecting;continue;}
  if(Clip==EWidgetClipping::Inherit||(BypassNormalClips&&Clip!=EWidgetClipping::ClipToBoundsAlways))continue;
  const FGeometry& Geometry=Node->GetCachedGeometry();const FVector2D Size=Geometry.GetLocalSize();
  if(Clip==EWidgetClipping::OnDemand){const FVector2D Desired=Node->GetDesiredSize();if(Desired.X<=Size.X&&Desired.Y<=Size.Y)continue;}
  const FVector2D Local=Geometry.AbsoluteToLocal(AbsolutePoint);
  if(Size.X<=0||Size.Y<=0||Local.X<0||Local.Y<0||Local.X>Size.X||Local.Y>Size.Y)return false;
  if(Clip==EWidgetClipping::ClipToBoundsWithoutIntersecting)BypassNormalClips=true;
 }
 return ViewportRoot;
}
static bool TO_UIControlContained(UWidget* Widget)
{
 if(!IsValid(Widget)||!Widget->GetCachedWidget().IsValid())return false;
 const FGeometry& Geometry=Widget->GetCachedGeometry();const FVector2D Size=Geometry.GetLocalSize();if(Size.X<1||Size.Y<1)return false;
 for(const FVector2D& Corner:{FVector2D(0,0),FVector2D(Size.X,0),Size,FVector2D(0,Size.Y)})if(!TO_UISelectorPointContained(Widget,Geometry.LocalToAbsolute(Corner)))return false;
 return true;
}
static bool TO_UIScrollAnchorAt(UWidget* Caption,const FVector2D& AbsolutePoint)
{
 if(!TO_UISelectorPointContained(Caption,AbsolutePoint))return false;
 TSet<UWidget*> Seen;
 for(UWidget* Node=Caption;Node&&!Seen.Contains(Node)&&Seen.Num()<128;Node=TO_UIStrictParent(Node)){
  Seen.Add(Node);
  if(Node->IsA<UButton>()||Node->IsA<UScrollBox>())return TO_UIHoverSourceAt(Node,AbsolutePoint);
 }
 return false;
}
