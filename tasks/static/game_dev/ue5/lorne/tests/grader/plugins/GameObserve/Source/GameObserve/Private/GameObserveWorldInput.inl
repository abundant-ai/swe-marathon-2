#pragma once
#include "Components/WidgetInteractionComponent.h"
#include "Components/WidgetComponent.h"
#include "Components/EditableText.h"
#include "Components/EditableTextBox.h"
#include "Components/MultiLineEditableText.h"
#include "Components/MultiLineEditableTextBox.h"
#include "Framework/Application/SlateUser.h"
#include "Layout/Children.h"

// Read the actual existing native handle. UE5.8 exposes no public const getter.
// Protected-member POINTER is compiler-checked against the installed declaration;
// no object is instantiated, cast, reinterpreted, offset or modified.
struct FTO_WorldInputNativeAccess : UWidgetInteractionComponent
{
 static TSharedPtr<FSlateVirtualUserHandle> ExistingUser(const UWidgetInteractionComponent* Interaction)
 {
  const auto Member=&FTO_WorldInputNativeAccess::VirtualUser;
  return Interaction?Interaction->*Member:TSharedPtr<FSlateVirtualUserHandle>();
 }
};

// Read-only ownership/routing and actual Slate-tree membership. No user/focus creation.
static bool TO_WorldInputPlayerRouted(APlayerController* PC,UWidgetInteractionComponent* Interaction)
{
 if(!IsValid(PC)||!IsValid(Interaction)||!Interaction->IsActive()||Interaction->GetWorld()!=PC->GetWorld())return false;
 AActor* Owner=Interaction->GetOwner();TSet<AActor*> Seen;
 for(AActor* A=Owner;A&&!Seen.Contains(A);A=A->GetOwner()){Seen.Add(A);if(A==PC||A==PC->GetPawn())return true;}
 return IsValid(Owner)&&Owner->InputComponent&&PC->IsInputComponentInStack(Owner->InputComponent);
}
static bool TO_WorldInputContains(const TSharedPtr<SWidget>& Root,const TSharedPtr<SWidget>& Target)
{
 if(!Root.IsValid()||!Target.IsValid())return false;
 TArray<TSharedPtr<SWidget>> Pending;Pending.Add(Root);TSet<const SWidget*> Seen;int32 Budget=0;
 while(Pending.Num()){
  if(Pending.Num()>10000)return false;
  const auto Current=Pending.Pop(EAllowShrinking::No);if(!Current.IsValid()||Seen.Contains(Current.Get()))continue;
  if(++Budget>10000)return false;Seen.Add(Current.Get());if(Current==Target)return true;
  FChildren* Children=Current->GetChildren();if(Children)for(int32 I=0;I<Children->Num();++I)Pending.Add(Children->GetChildAt(I));
 }
 return false;
}
static bool TO_WorldInputComponentReady(UWorld* World,UWidgetComponent* Component)
{
 return IsValid(World)&&!World->bIsTearingDown&&IsValid(Component)&&Component->GetWorld()==World&&Component->IsVisible()&&Component->GetWidgetSpace()==EWidgetSpace::World&&(!Component->GetOwner()||!Component->GetOwner()->IsHidden())&&IsValid(Component->GetUserWidgetObject())&&Component->GetUserWidgetObject()->GetWorld()==World&&TO_UIEffectivelyVisible(Component->GetUserWidgetObject())&&TO_UIEffectivelyEnabled(Component->GetUserWidgetObject())&&Component->GetSlateWindow().IsValid();
}
static bool TO_WorldInputHasPlayerRoute(UWorld* World,APlayerController* PC,UWidgetComponent* Component,UWidget* Target=nullptr)
{
 if(!IsValid(PC)||PC->GetWorld()!=World||!TO_WorldInputComponentReady(World,Component))return false;
 if(Target&&(!IsValid(Target)||Target->GetWorld()!=World||!TO_UIEffectivelyVisible(Target)||!TO_UIEffectivelyEnabled(Target)||!TO_WorldInputContains(Component->GetUserWidgetObject()->GetCachedWidget(),Target->GetCachedWidget())))return false;
 int32 Budget=0;
 for(TObjectIterator<UWidgetInteractionComponent> It;It;++It){if(++Budget>100000)return false;if(TO_WorldInputPlayerRouted(PC,*It)&&It->GetHoveredWidgetComponent()==Component){if(!Target)return true;const auto Cached=Target->GetCachedWidget();const FWidgetPath Path=It->GetHoveredWidgetPath().ToWidgetPath(FWeakWidgetPath::EInterruptedPathHandling::ReturnInvalid);if(Cached.IsValid()&&Path.IsValid()&&Path.ContainsWidget(Cached.Get()))return true;}}
 return false;
}
static UWidgetComponent* TO_WorldInputComponentForWidget(UWorld* World,UWidget* Widget)
{
 if(!IsValid(World)||!IsValid(Widget)||Widget->GetWorld()!=World)return nullptr;
 UWidgetComponent* Found=nullptr;int32 Budget=0;
 for(TObjectIterator<UWidgetComponent> It;It;++It){
  if(++Budget>100000)return nullptr;UWidgetComponent* Component=*It;
  if(!TO_WorldInputComponentReady(World,Component)||!TO_WorldInputContains(Component->GetUserWidgetObject()->GetCachedWidget(),Widget->GetCachedWidget()))continue;
  if(Found&&Found!=Component)return nullptr;Found=Component;
 }
 return Found;
}
