#pragma once
#include "Widgets/Input/SEditableText.h"
#include "Widgets/Text/SMultiLineEditableText.h"
#include "GameObserveWorldInput.inl"

// Literal text through the focused editable's normal Slate event path. No focus stealing or text mutation.
static TSharedRef<FJsonObject> TO_DispatchTextInputLegacy(const TSharedPtr<FJsonObject>& Step)
{
 auto J=MakeShared<FJsonObject>();
 J->SetStringField(TEXT("t"),TEXT("text_input"));J->SetStringField(TEXT("src"),TEXT("bot"));
 J->SetBoolField(TEXT("ok"),false);J->SetNumberField(TEXT("dispatched"),0);J->SetNumberField(TEXT("handled"),0);
 auto Fail=[&](const TCHAR* Reason){J->SetStringField(TEXT("reason"),Reason);return J;};
 const TSharedPtr<FJsonObject>* Spec=nullptr;
 if(!Step->TryGetObjectField(TEXT("text_input"),Spec)||!Spec||!Spec->IsValid())return Fail(TEXT("invalid_spec"));
 for(const auto& Pair:(*Spec)->Values)if(Pair.Key!=TEXT("text")&&Pair.Key!=TEXT("clear")&&Pair.Key!=TEXT("allow_custom_focus"))return Fail(TEXT("unknown_field"));
 FString Text;bool Clear=false,AllowCustom=false;
 if(!(*Spec)->HasTypedField<EJson::String>(TEXT("text"))||!(*Spec)->TryGetStringField(TEXT("text"),Text))return Fail(TEXT("invalid_text"));
 if((*Spec)->HasField(TEXT("clear"))&&(!(*Spec)->HasTypedField<EJson::Boolean>(TEXT("clear"))||!(*Spec)->TryGetBoolField(TEXT("clear"),Clear)))return Fail(TEXT("invalid_clear"));
 if((*Spec)->HasField(TEXT("allow_custom_focus"))&&(!(*Spec)->HasTypedField<EJson::Boolean>(TEXT("allow_custom_focus"))||!(*Spec)->TryGetBoolField(TEXT("allow_custom_focus"),AllowCustom)))return Fail(TEXT("invalid_custom_focus"));
 J->SetBoolField(TEXT("allow_custom_focus"),AllowCustom);J->SetBoolField(TEXT("clear"),Clear);J->SetNumberField(TEXT("text_length"),Text.Len());
 if(Text.Len()>1024)return Fail(TEXT("text_too_long"));
 for(TCHAR C:Text)if((uint32)C<32||(uint32)C==127||((uint32)C>=0xD800&&(uint32)C<=0xDFFF)||(uint32)C>0x10FFFF)return Fail(TEXT("invalid_character"));
 if(Text.IsEmpty()&&!Clear)return Fail(TEXT("empty_input"));
 if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return Fail(TEXT("slate_unavailable"));
 FSlateApplication& App=FSlateApplication::Get();const int32 User=App.GetUserIndexForKeyboard();
 J->SetNumberField(TEXT("user"),User);
 const auto Focus=App.GetUserFocusedWidget(User);const auto Window=GEngine->GameViewport->GetWindow();
 if(!Focus.IsValid())return Fail(TEXT("missing_focus"));
 J->SetStringField(TEXT("focused_type"),Focus->GetTypeAsString());
 const FName Type=Focus->GetType();
 const bool Native=Type==TEXT("SEditableText")||Type==TEXT("SMultiLineEditableText");
 if(!Native&&(!AllowCustom||Type==TEXT("SViewport")||Type==TEXT("SWindow")))return Fail(TEXT("focus_not_editable"));
 if(!Window.IsValid()||!Window->GetNativeWindow().IsValid()||App.FindWidgetWindow(Focus.ToSharedRef())!=Window)return Fail(TEXT("wrong_window"));
 if(!Focus->IsEnabled()||!Focus->GetVisibility().IsVisible())return Fail(TEXT("editable_unavailable"));
 const bool ReadOnly=Native&&(Type==TEXT("SEditableText")?StaticCastSharedPtr<SEditableText>(Focus)->IsTextReadOnly():StaticCastSharedPtr<SMultiLineEditableText>(Focus)->IsTextReadOnly());
 if(ReadOnly)return Fail(TEXT("read_only"));
 const auto Mods=App.GetModifierKeys();
 if(Mods.IsControlDown()||Mods.IsAltDown()||Mods.IsCommandDown()||Mods.IsShiftDown())return Fail(TEXT("modifier_active"));
 auto SameFocus=[&](){return App.GetUserFocusedWidget(User)==Focus&&App.FindWidgetWindow(Focus.ToSharedRef())==Window&&Focus->IsEnabled()&&Focus->GetVisibility().IsVisible();};
 auto Key=[&](const FKey& K,bool Down,const FModifierKeysState& M){const uint32* KC=nullptr;const uint32* CC=nullptr;FInputKeyManager::Get().GetCodesFromKey(K,KC,CC);const FKeyEvent Ev(K,M,User,false,CC?*CC:0,KC?*KC:0);return Down?App.ProcessKeyDownEvent(Ev):App.ProcessKeyUpEvent(Ev);};
 if(Clear){
  const FModifierKeysState Ctrl(false,false,true,false,false,false,false,false,false);
  // Native Ctrl+A, followed by Backspace key plus its native character event (UE deletes on char8).
  Key(EKeys::LeftControl,true,Ctrl);bool Selected=false;
  if(SameFocus())Selected=Key(EKeys::A,true,Ctrl);
  Key(EKeys::A,false,Ctrl);Key(EKeys::LeftControl,false,Mods);
  if(!SameFocus())return Fail(TEXT("focus_changed"));
  if(!Selected)return Fail(TEXT("clear_unhandled"));
  Key(EKeys::BackSpace,true,Mods);
  bool Erased=false;if(SameFocus())Erased=App.ProcessKeyCharEvent(FCharacterEvent(TCHAR(8),Mods,User,false));
  Key(EKeys::BackSpace,false,Mods);
  J->SetBoolField(TEXT("clear_dispatched"),true);J->SetBoolField(TEXT("clear_handled"),Erased);
  if(!SameFocus())return Fail(TEXT("focus_changed"));
  if(!Erased)return Fail(TEXT("clear_unhandled"));
 }
 int32 Dispatched=0,Handled=0;
 for(TCHAR C:Text){
  if(!SameFocus())return Fail(TEXT("focus_changed"));
  ++Dispatched;J->SetNumberField(TEXT("dispatched"),Dispatched);
  const bool Accepted=App.ProcessKeyCharEvent(FCharacterEvent(C,Mods,User,false));
  if(Accepted)++Handled;J->SetNumberField(TEXT("handled"),Handled);
  if(!Accepted)return Fail(TEXT("character_unhandled"));
 }
 if(!SameFocus())return Fail(TEXT("focus_changed"));
 J->SetBoolField(TEXT("ok"),true);J->SetStringField(TEXT("reason"),TEXT("dispatched"));return J;
}

// Opt-in existing current-world virtual/hardware focus only; genuine native chars/keys.
static TSharedRef<FJsonObject> TO_DispatchWorldTextInput(const TSharedPtr<FJsonObject>& Step)
{
 auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("text_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetBoolField(TEXT("ok"),false);J->SetNumberField(TEXT("dispatched"),0);J->SetNumberField(TEXT("handled"),0);J->SetBoolField(TEXT("allow_world_focus"),true);
 auto Fail=[&](const TCHAR* Reason){J->SetStringField(TEXT("reason"),Reason);return J;};
 const TSharedPtr<FJsonObject>* Spec=nullptr;if(!Step->TryGetObjectField(TEXT("text_input"),Spec)||!Spec||!Spec->IsValid())return Fail(TEXT("invalid_spec"));
 for(const auto& P:(*Spec)->Values)if(P.Key!=TEXT("text")&&P.Key!=TEXT("clear")&&P.Key!=TEXT("allow_custom_focus")&&P.Key!=TEXT("allow_world_focus")&&P.Key!=TEXT("commit"))return Fail(TEXT("unknown_field"));
 FString Text;bool Clear=false,Commit=false,AllowCustom=false;
 if(!(*Spec)->HasTypedField<EJson::String>(TEXT("text"))||!(*Spec)->TryGetStringField(TEXT("text"),Text))return Fail(TEXT("invalid_text"));
 for(const TCHAR* Name:{TEXT("clear"),TEXT("commit"),TEXT("allow_custom_focus")})if((*Spec)->HasField(Name)&&!(*Spec)->HasTypedField<EJson::Boolean>(Name))return Fail(TEXT("invalid_spec"));
 (*Spec)->TryGetBoolField(TEXT("clear"),Clear);(*Spec)->TryGetBoolField(TEXT("commit"),Commit);(*Spec)->TryGetBoolField(TEXT("allow_custom_focus"),AllowCustom);
 J->SetBoolField(TEXT("clear"),Clear);J->SetBoolField(TEXT("commit"),Commit);J->SetNumberField(TEXT("text_length"),Text.Len());
 if(Text.Len()>1024)return Fail(TEXT("text_too_long"));
 for(TCHAR C:Text)if((uint32)C<32||(uint32)C==127||((uint32)C>=0xD800&&(uint32)C<=0xDFFF)||(uint32)C>0x10FFFF)return Fail(TEXT("invalid_character"));
 if(Text.IsEmpty()&&!Clear)return Fail(TEXT("empty_input"));
 if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return Fail(TEXT("slate_unavailable"));
 UWorld* World=GEngine->GameViewport->GetWorld();APlayerController* PC=World?World->GetFirstPlayerController():nullptr;if(!IsValid(World)||World->bIsTearingDown||!IsValid(PC))return Fail(TEXT("no_current_player"));
 const TWeakObjectPtr<UWorld> WeakWorld=World;const TWeakObjectPtr<APlayerController> WeakPC=PC;
 FSlateApplication& App=FSlateApplication::Get();const int32 KeyboardUser=App.GetUserIndexForKeyboard();
 struct FCandidate {int32 User=-1;bool Virtual=false;TSharedPtr<SWidget> Focus;TWeakObjectPtr<UWidgetComponent> Component;TWeakObjectPtr<UWidgetInteractionComponent> Interaction;TWeakObjectPtr<UWidget> Field;TWeakPtr<FSlateVirtualUserHandle> UserHandle;TWeakPtr<FSlateUser> SlateUser;};
 TArray<FCandidate> Candidates;bool EnumerationUnavailable=false;int32 Interactions=0,UserVisits=0,WidgetVisits=0;
 for(TObjectIterator<UWidgetInteractionComponent> It;It;++It){
  if(++Interactions>100000){EnumerationUnavailable=true;break;}UWidgetInteractionComponent* Interaction=*It;
  if(!TO_WorldInputPlayerRouted(PC,Interaction))continue;
  UWidgetComponent* Component=Interaction->GetHoveredWidgetComponent();if(!TO_WorldInputComponentReady(World,Component))continue;
  const auto Window=Component->GetSlateWindow();
  App.ForEachUser([&](FSlateUser& User){
   if(++UserVisits>100000){EnumerationUnavailable=true;return;}
   if(!User.IsVirtualUser()&&User.GetUserIndex()!=KeyboardUser)return;
   const auto RoutedUser=FTO_WorldInputNativeAccess::ExistingUser(Interaction);
   if(User.IsVirtualUser()&&(!RoutedUser.IsValid()||RoutedUser->GetUserIndex()!=User.GetUserIndex()))return;
   const auto Focus=App.GetUserFocusedWidget(User.GetUserIndex());if(!Focus.IsValid()||App.FindWidgetWindow(Focus.ToSharedRef())!=Window||!Focus->IsEnabled()||!Focus->GetVisibility().IsVisible())return;
   const FName Type=Focus->GetType();if(Type!=TEXT("SEditableText")&&Type!=TEXT("SMultiLineEditableText"))return;
   if(!TO_WorldInputContains(Component->GetUserWidgetObject()->GetCachedWidget(),Focus))return;
   for(const auto& Existing:Candidates)if(Existing.User==User.GetUserIndex()&&Existing.Focus==Focus&&Existing.Component.Get()==Component)return;
   UWidget* Field=nullptr;
   for(TObjectIterator<UWidget> WidgetIt;WidgetIt;++WidgetIt){
    if(++WidgetVisits>100000){EnumerationUnavailable=true;return;}UWidget* Widget=*WidgetIt;
    if(Widget->GetWorld()!=World||(!Widget->IsA<UEditableText>()&&!Widget->IsA<UEditableTextBox>()&&!Widget->IsA<UMultiLineEditableText>()&&!Widget->IsA<UMultiLineEditableTextBox>())||!TO_UIEffectivelyVisible(Widget)||!TO_UIEffectivelyEnabled(Widget))continue;
    if(!TO_WorldInputContains(Widget->GetCachedWidget(),Focus)||!TO_WorldInputContains(Component->GetUserWidgetObject()->GetCachedWidget(),Widget->GetCachedWidget()))continue;
    if(Field&&Field!=Widget){EnumerationUnavailable=true;return;}Field=Widget;
   }
   if(!Field)return;
   for(const auto& Existing:Candidates)if(Existing.User==User.GetUserIndex()&&Existing.Focus==Focus&&Existing.Component.Get()==Component)return;
   FCandidate C;C.User=User.GetUserIndex();C.Virtual=User.IsVirtualUser();C.Focus=Focus;C.Component=Component;C.Interaction=Interaction;C.Field=Field;C.SlateUser=App.GetUser(User.GetUserIndex());if(C.Virtual)C.UserHandle=RoutedUser;Candidates.Add(C);
  },true); // Enumerate ONLY existing registered users; never FindOrCreateVirtualUser/SetFocus.
 }
 if(EnumerationUnavailable)return Fail(TEXT("observer_world_focus_unavailable"));
 if(Candidates.Num()!=1)return Fail(Candidates.Num()>1?TEXT("ambiguous_world_focus"):TEXT("missing_world_focus"));
 const FCandidate Chosen=Candidates[0];const auto Focus=Chosen.Focus;const int32 User=Chosen.User;const FName Type=Focus->GetType();
 auto ReadOnly=[&](){return Type==TEXT("SEditableText")?StaticCastSharedPtr<SEditableText>(Focus)->IsTextReadOnly():StaticCastSharedPtr<SMultiLineEditableText>(Focus)->IsTextReadOnly();};
 if(ReadOnly())return Fail(TEXT("read_only"));
 const auto Mods=App.GetModifierKeys();if(Mods.IsControlDown()||Mods.IsAltDown()||Mods.IsCommandDown()||Mods.IsShiftDown())return Fail(TEXT("modifier_active"));
 auto SameUser=[&](){
  const auto Registered=App.GetUser(User);if(!Registered.IsValid()||Registered!=Chosen.SlateUser.Pin()||Registered->IsVirtualUser()!=Chosen.Virtual)return false;
  if(!Chosen.Virtual)return User==App.GetUserIndexForKeyboard();
  const auto Handle=Chosen.Interaction.IsValid()?FTO_WorldInputNativeAccess::ExistingUser(Chosen.Interaction.Get()):TSharedPtr<FSlateVirtualUserHandle>();
  return Handle.IsValid()&&Handle==Chosen.UserHandle.Pin()&&Handle->GetUserIndex()==User;
 };
 auto SameFocus=[&](){
  return SameUser()&&WeakWorld.IsValid()&&!WeakWorld->bIsTearingDown&&WeakPC.IsValid()&&WeakPC->GetWorld()==World&&World->GetFirstPlayerController()==PC&&GEngine&&GEngine->GameViewport&&GEngine->GameViewport->GetWorld()==World&&Chosen.Component.IsValid()&&Chosen.Interaction.IsValid()&&Chosen.Field.IsValid()&&TO_WorldInputPlayerRouted(PC,Chosen.Interaction.Get())&&Chosen.Interaction->GetHoveredWidgetComponent()==Chosen.Component.Get()&&TO_WorldInputComponentReady(World,Chosen.Component.Get())&&App.GetUser(User).IsValid()&&App.GetUserFocusedWidget(User)==Focus&&App.FindWidgetWindow(Focus.ToSharedRef())==Chosen.Component->GetSlateWindow()&&Focus->IsEnabled()&&Focus->GetVisibility().IsVisible()&&Chosen.Field->GetWorld()==World&&TO_UIEffectivelyVisible(Chosen.Field.Get())&&TO_UIEffectivelyEnabled(Chosen.Field.Get())&&!ReadOnly()&&TO_WorldInputContains(Chosen.Component->GetUserWidgetObject()->GetCachedWidget(),Focus)&&TO_WorldInputContains(Chosen.Field->GetCachedWidget(),Focus);
 };
 auto Key=[&](const FKey& K,bool Down,const FModifierKeysState& M){const uint32* KC=nullptr;const uint32* CC=nullptr;FInputKeyManager::Get().GetCodesFromKey(K,KC,CC);const FKeyEvent Ev(K,M,User,false,CC?*CC:0,KC?*KC:0);return Down?App.ProcessKeyDownEvent(Ev):App.ProcessKeyUpEvent(Ev);};
 if(!SameFocus())return Fail(TEXT("focus_changed"));
 J->SetNumberField(TEXT("user"),User);J->SetBoolField(TEXT("virtual_user"),Chosen.Virtual);J->SetStringField(TEXT("focused_type"),Focus->GetTypeAsString());J->SetStringField(TEXT("component"),Chosen.Component->GetPathName());J->SetStringField(TEXT("interaction"),Chosen.Interaction->GetPathName());
 if(Clear){
  const FModifierKeysState Ctrl(false,false,true,false,false,false,false,false,false);
  Key(EKeys::LeftControl,true,Ctrl);bool Selected=false;if(SameFocus())Selected=Key(EKeys::A,true,Ctrl);Key(EKeys::A,false,Ctrl);Key(EKeys::LeftControl,false,Mods);
  if(!SameFocus())return Fail(TEXT("focus_changed"));if(!Selected)return Fail(TEXT("clear_unhandled"));
  Key(EKeys::BackSpace,true,Mods);bool Erased=false;if(SameFocus())Erased=App.ProcessKeyCharEvent(FCharacterEvent(TCHAR(8),Mods,User,false));Key(EKeys::BackSpace,false,Mods);
  J->SetBoolField(TEXT("clear_dispatched"),true);J->SetBoolField(TEXT("clear_handled"),Erased);if(!SameFocus())return Fail(TEXT("focus_changed"));if(!Erased)return Fail(TEXT("clear_unhandled"));
 }
 int32 Dispatched=0,Handled=0;
 for(TCHAR C:Text){if(!SameFocus())return Fail(TEXT("focus_changed"));++Dispatched;J->SetNumberField(TEXT("dispatched"),Dispatched);const bool Accepted=App.ProcessKeyCharEvent(FCharacterEvent(C,Mods,User,false));if(Accepted)++Handled;J->SetNumberField(TEXT("handled"),Handled);if(!Accepted)return Fail(TEXT("character_unhandled"));}
 if(!SameFocus())return Fail(TEXT("focus_changed"));
 if(Commit){const bool Accepted=Key(EKeys::Enter,true,Mods);Key(EKeys::Enter,false,Mods);J->SetBoolField(TEXT("commit_handled"),Accepted);if(!Accepted)return Fail(TEXT("commit_unhandled"));}
 J->SetBoolField(TEXT("ok"),true);J->SetStringField(TEXT("reason"),TEXT("dispatched"));return J;
}

static TSharedRef<FJsonObject> TO_DispatchTextInput(const TSharedPtr<FJsonObject>& Step)
{
 const TSharedPtr<FJsonObject>* Spec=nullptr;
 if(Step->TryGetObjectField(TEXT("text_input"),Spec)&&Spec&&Spec->IsValid()&&(*Spec)->HasField(TEXT("allow_world_focus"))){
  bool Allow=false;if(!(*Spec)->HasTypedField<EJson::Boolean>(TEXT("allow_world_focus"))||!(*Spec)->TryGetBoolField(TEXT("allow_world_focus"),Allow)){auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("text_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("invalid_world_focus"));return J;}
  if(Allow)return TO_DispatchWorldTextInput(Step);
  auto LegacySpec=MakeShared<FJsonObject>();LegacySpec->Values=(*Spec)->Values;LegacySpec->RemoveField(TEXT("allow_world_focus"));auto LegacyStep=MakeShared<FJsonObject>();LegacyStep->Values=Step->Values;LegacyStep->SetObjectField(TEXT("text_input"),LegacySpec);return TO_DispatchTextInputLegacy(LegacyStep);
 }
 return TO_DispatchTextInputLegacy(Step);
}
