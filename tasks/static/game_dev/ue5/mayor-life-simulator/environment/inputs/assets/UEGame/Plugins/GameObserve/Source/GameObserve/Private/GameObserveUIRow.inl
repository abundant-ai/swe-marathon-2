// Optional structural row association. No game-specific labels, widget names or callbacks.
#include "Blueprint/WidgetTree.h"
#include "Components/PanelWidget.h"
#include "Layout/WidgetPath.h"

// Observe native keyboard focus only; never assign focus or modify the editable.
static bool TO_UIEditableHasFocus(UWidget* Widget)
{
 if(!IsValid(Widget)||!FSlateApplication::IsInitialized())return false;
 if(UEditableTextBox* Edit=Cast<UEditableTextBox>(Widget)){if(Edit->GetIsReadOnly())return false;}
 else if(UEditableText* InlineEdit=Cast<UEditableText>(Widget)){if(InlineEdit->GetIsReadOnly())return false;}else return false;
 auto& App=FSlateApplication::Get();const int32 User=App.GetUserIndexForKeyboard();const auto Focus=App.GetUserFocusedWidget(User),Cached=Widget->GetCachedWidget();
 if(!Focus.IsValid()||!Cached.IsValid()||Focus->GetType()!=TEXT("SEditableText")||!Focus->IsEnabled()||!Focus->GetVisibility().IsVisible())return false;
 const auto Window=GEngine&&GEngine->GameViewport?GEngine->GameViewport->GetWindow():TSharedPtr<SWindow>();
 if(!Window.IsValid()||App.FindWidgetWindow(Focus.ToSharedRef())!=Window)return false;
 return Focus==Cached||App.HasUserFocusedDescendants(Cached.ToSharedRef(),User);
}

struct FTO_UIRowMatch
{
 FTO_WidgetGeometry Label,Control;
 FVector2D ClickPosition=FVector2D::ZeroVector;
 UWidget* Scope=nullptr;
 FString Reason=TEXT("row_label_not_found");
};

static bool TO_UIRowDescendant(UWidget* Child,UWidget* Parent)
{
 TSet<UWidget*> Seen;
 for(int32 Depth=0;Child&&!Seen.Contains(Child)&&Depth<64;++Depth,Child=TO_UIParent(Child)){
  if(Child==Parent)return true;Seen.Add(Child);
 }
 return false;
}

static bool TO_UIRowFullyVisible(const FTO_WidgetGeometry& Item,const FVector2D& ViewSize)
{
 if(!TO_UIEffectivelyVisible(Item.Widget)||Item.Size.X<1||Item.Size.Y<1)return false;
 if(Item.Center.X-Item.Size.X*.5<0||Item.Center.Y-Item.Size.Y*.5<0||Item.Center.X+Item.Size.X*.5>ViewSize.X||Item.Center.Y+Item.Size.Y*.5>ViewSize.Y)return false;
 const FGeometry& Geometry=Item.Widget->GetCachedGeometry();const FVector2D Size=Geometry.GetLocalSize();
 const FVector2D Corners[]={FVector2D(0,0),FVector2D(Size.X,0),Size,FVector2D(0,Size.Y)};
 for(const FVector2D& Corner:Corners){
  const FVector2D Absolute=Geometry.LocalToAbsolute(Corner);TSet<UWidget*> Seen;
  for(UWidget* Parent=TO_UIParent(Item.Widget);Parent&&!Seen.Contains(Parent);Parent=TO_UIParent(Parent)){
   Seen.Add(Parent);if(Parent->GetClipping()==EWidgetClipping::Inherit)continue;
   const auto& ParentGeometry=Parent->GetCachedGeometry();const FVector2D Local=ParentGeometry.AbsoluteToLocal(Absolute),ParentSize=ParentGeometry.GetLocalSize();
   if(Local.X<0||Local.Y<0||Local.X>ParentSize.X||Local.Y>ParentSize.Y)return false;
  }
 }
 return true;
}

static bool TO_UIRowInteractive(const FTO_WidgetGeometry& Item)
{
 if(!Item.Enabled||!TO_UIEffectivelyEnabled(Item.Widget)||Item.Widget->GetVisibility()!=ESlateVisibility::Visible)return false;
 TSet<UWidget*> Seen;
 for(UWidget* Parent=TO_UIParent(Item.Widget);Parent&&!Seen.Contains(Parent);Parent=TO_UIParent(Parent)){
  Seen.Add(Parent);const ESlateVisibility Visibility=Parent->GetVisibility();
  if(Visibility==ESlateVisibility::Hidden||Visibility==ESlateVisibility::Collapsed||Visibility==ESlateVisibility::HitTestInvisible)return false;
 }
 return true;
}

// A structural row is one visible horizontal band, not a viewport/list/grid spanning rows.
// This derives its band from actual child geometry, with no fixed coordinates or spacing guess.
static bool TO_UIRowSingleBand(UWidget* Scope)
{
 UPanelWidget* Panel=Cast<UPanelWidget>(Scope);if(!Panel)return false;
 int32 Children=0;double Top=-1e30,Bottom=1e30;
 for(int32 Index=0;Index<Panel->GetChildrenCount();++Index){
  UWidget* Child=Panel->GetChildAt(Index);if(!TO_UIEffectivelyVisible(Child))continue;
  const auto& Geometry=Child->GetCachedGeometry();const FVector2D Size=Geometry.GetLocalSize();if(Size.X<1||Size.Y<1)continue;
  const double A=Geometry.LocalToAbsolute(FVector2D(0,0)).Y,B=Geometry.LocalToAbsolute(Size).Y;
  Top=FMath::Max(Top,FMath::Min(A,B));Bottom=FMath::Min(Bottom,FMath::Max(A,B));++Children;
 }
 return Children>=2&&Bottom>Top;
}

static bool TO_ResolveUIRow(UWorld* World,APlayerController* PC,const TArray<FString>& Patterns,const FString& Role,const FString& Space,const FString& Mode,FTO_UIRowMatch& Out,bool VisiblePoint=false)
{
 TArray<FTO_WidgetGeometry> Geometry;FString GeometryFailure;if(!TO_CollectWidgetGeometryEligible(World,PC,Geometry,true,&GeometryFailure)){Out.Reason=GeometryFailure;return false;}
 FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);
 TArray<const FTO_WidgetGeometry*> Labels;TSet<UWidget*> LabelWidgets;
 for(const auto& Item:Geometry){
  if((Item.Kind!=TEXT("text")&&Item.Kind!=TEXT("rich_text"))||Item.Text.IsEmpty()||LabelWidgets.Contains(Item.Widget))continue;
  if(!Space.IsEmpty()&&Space!=TEXT("any")&&Space!=Item.Space)continue;
  if(!TO_UIRowFullyVisible(Item,ViewSize))continue;
  bool Matches=false;for(const auto& Pattern:Patterns){FRegexMatcher Match(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),Item.Text);if(Match.FindNext()){Matches=true;break;}}
  if(Matches){Labels.Add(&Item);LabelWidgets.Add(Item.Widget);}
 }
 if(Labels.Num()==0)return false;
 if(Labels.Num()!=1){Out.Reason=TEXT("ambiguous_row_label");return false;}
 Out.Label=*Labels[0];
 TArray<UWidget*> Controls;
 int32 Traversed=0,Eligible=0;
 for(TObjectIterator<UWidget> It;It;++It){
  if(++Traversed>100000){Out.Reason=TEXT("observer_row_traversal_budget");return false;}
  UWidget* Widget=*It;if(Widget->GetWorld()!=World)continue;
  if((Role==TEXT("checkbox")&&Widget->IsA<UCheckBox>())||(Role==TEXT("button")&&Widget->IsA<UButton>())||(Role==TEXT("editable")&&(Widget->IsA<UEditableText>()||Widget->IsA<UEditableTextBox>()))){
   // Keep hidden/disabled controls in ambiguity inventory; only world and role filter its work budget.
   if(++Eligible>10000){Out.Reason=TEXT("observer_row_work_budget");return false;}Controls.Add(Widget);
  }
 }
 UUserWidget* Root=TO_UIOwningRoot(Out.Label.Widget);UWidget* RootTree=Root&&Root->WidgetTree?Root->WidgetTree->RootWidget:nullptr;
 TSet<UWidget*> Seen;
 for(UWidget* Scope=TO_UIParent(Out.Label.Widget);Scope&&!Seen.Contains(Scope)&&Seen.Num()<8;Scope=TO_UIParent(Scope)){
  Seen.Add(Scope);if((Scope==Root||Scope==RootTree)&&Mode==TEXT("structural"))break;
  TArray<UWidget*> InRow;for(UWidget* Control:Controls)if(TO_UIRowDescendant(Control,Scope))InRow.Add(Control);
  if(InRow.Num()==0)continue;
  // Fix the nearest structural scope even if its control is disabled/hidden; never search another row.
  UWidget* Control=nullptr;
  if(Mode==TEXT("visual_band")){
   // Keep every role-bearing control, including disabled/hidden/clipped controls, when
   // detecting ambiguity. Current rectangles define the band; there is no distance guess.
   TArray<UWidget*> Band;
   const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
   for(UWidget* Candidate:InRow){
    const FTO_WidgetGeometry* Item=nullptr;for(const auto& Existing:Geometry)if(Existing.Widget==Candidate&&Existing.Kind==Role){Item=&Existing;break;}
    FTO_WidgetGeometry Raw;
    if(!Item){
     if(Out.Label.Space!=TEXT("screen")||!Candidate->GetCachedWidget().IsValid()){Out.Reason=TEXT("row_control_geometry_unavailable");return false;}
     const auto& Cached=Candidate->GetCachedGeometry();const FVector2D Size=Cached.GetLocalSize();if(Size.X<1||Size.Y<1){Out.Reason=TEXT("row_control_geometry_unavailable");return false;}
     FVector2D Minimum(1e30,1e30),Maximum(-1e30,-1e30);const FVector2D Corners[]={FVector2D(0,0),FVector2D(Size.X,0),Size,FVector2D(0,Size.Y)};
     for(const auto& Corner:Corners){const FVector2D At=Cached.LocalToAbsolute(Corner)-Origin;Minimum.X=FMath::Min(Minimum.X,At.X);Minimum.Y=FMath::Min(Minimum.Y,At.Y);Maximum.X=FMath::Max(Maximum.X,At.X);Maximum.Y=FMath::Max(Maximum.Y,At.Y);}
     Raw.Center=(Minimum+Maximum)*.5;Raw.Size=Maximum-Minimum;Item=&Raw;
    }
    const double Top=FMath::Max(Out.Label.Center.Y-Out.Label.Size.Y*.5,Item->Center.Y-Item->Size.Y*.5),Bottom=FMath::Min(Out.Label.Center.Y+Out.Label.Size.Y*.5,Item->Center.Y+Item->Size.Y*.5);
    if(Bottom>Top)Band.Add(Candidate);
   }
   if(Band.Num()!=1){Out.Reason=Band.Num()>1?TEXT("ambiguous_row_control"):TEXT("row_band_control_unavailable");return false;}
   Control=Band[0];
  }else{
   if(InRow.Num()!=1){Out.Reason=TEXT("ambiguous_row_control");return false;}
   Control=InRow[0];
   if(!TO_UIRowDescendant(Out.Label.Widget,Control)&&!TO_UIRowSingleBand(Scope)){Out.Reason=TEXT("row_not_single_band");return false;}
  }
  const FTO_WidgetGeometry* Target=nullptr;for(const auto& Item:Geometry)if(Item.Widget==Control&&Item.Kind==Role){Target=&Item;break;}
  if(!Target||!TO_UIRowFullyVisible(*Target,ViewSize)||!TO_UIRowInteractive(*Target)){Out.Reason=TEXT("row_control_unavailable");return false;}
  if(!FSlateApplication::IsInitialized()){Out.Reason=TEXT("row_hit_path_unavailable");return false;}
  auto& App=FSlateApplication::Get();const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
  const auto Slate=Control->GetCachedWidget();if(VisiblePoint){
   if(Target->Space!=TEXT("screen")||!Slate.IsValid()||!TO_UIControlContained(Control)){Out.Reason=TEXT("row_control_unavailable");return false;}
   const FGeometry& Actual=Control->GetCachedGeometry();const FVector2D Size=Actual.GetLocalSize();
   auto HitsControl=[&](const FVector2D& Position){
    const FVector2D Absolute=Origin+Position;
    if(!TO_UISelectorPointContained(Control,Absolute))return false;
    const FWidgetPath Current=App.LocateWindowUnderMouse(Absolute,App.GetInteractiveTopLevelWindows(),false,App.GetUserIndexForMouse());
    if(!Current.ContainsWidget(Slate.Get()))return false;
    // An editable box's decorative border may hit its parent without reaching the text field.
    if(Role==TEXT("editable")){for(int32 Index=0;Index<Current.Widgets.Num();++Index)if(Current.Widgets[Index].Widget->GetType()==TEXT("SEditableText"))return true;return false;}
    return true;
   };
   FVector2D Click=Target->Center;bool Found=HitsControl(Click);
   if(!Found){
    const double Fractions[]={.1,.3,.5,.7,.9};
    for(double Y:Fractions){for(double X:Fractions){
     if(X==.5&&Y==.5)continue;
     const FVector2D Point=Actual.LocalToAbsolute(FVector2D(Size.X*X,Size.Y*Y))-Origin;
     if(HitsControl(Point)){Click=Point;Found=true;break;}
    }if(Found)break;}
   }
   if(!Found){Out.Reason=TEXT("row_hit_path_unavailable");return false;}
   Out.Scope=Scope;Out.Control=*Target;Out.ClickPosition=Click;Out.Reason.Reset();return true;
  }
  const FWidgetPath Path=App.LocateWindowUnderMouse(Origin+Target->Center,App.GetInteractiveTopLevelWindows(),false,App.GetUserIndexForMouse());
  if(!Slate.IsValid()||!Path.ContainsWidget(Slate.Get())){Out.Reason=TEXT("row_hit_path_unavailable");return false;}
  Out.Scope=Scope;Out.Control=*Target;Out.Reason.Reset();return true;
 }
 Out.Reason=TEXT("row_association_unavailable");return false;
}
