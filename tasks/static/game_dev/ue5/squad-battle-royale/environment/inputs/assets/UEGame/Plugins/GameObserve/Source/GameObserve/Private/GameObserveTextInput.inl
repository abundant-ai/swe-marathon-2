#pragma once
#include "Widgets/Input/SEditableText.h"
#include "Widgets/Text/SMultiLineEditableText.h"

// Literal text through the focused editable's normal Slate event path. No focus stealing or text mutation.
static TSharedRef<FJsonObject> TO_DispatchTextInput(const TSharedPtr<FJsonObject>& Step)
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
