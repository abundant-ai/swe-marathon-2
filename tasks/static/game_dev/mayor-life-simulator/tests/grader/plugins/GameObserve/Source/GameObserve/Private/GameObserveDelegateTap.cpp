#include "GameObserveDelegateTap.h"
#include "GameFramework/Actor.h"
#include "UObject/UnrealType.h"
#include "UObject/UObjectGlobals.h"

static bool TO_ValidateTapSignature(UFunction* F, const TArray<FName>& Numeric, const TArray<FName>& Objects, FString& Error)
{
	if (!F) { Error = TEXT("delegate has no signature"); return false; }
	for (TFieldIterator<FProperty> It(F); It; ++It)
	{
		FProperty* P = *It; if (!P->HasAnyPropertyFlags(CPF_Parm)) continue;
		if (P->HasAnyPropertyFlags(CPF_ReturnParm) || (P->HasAnyPropertyFlags(CPF_OutParm) && !P->HasAnyPropertyFlags(CPF_ConstParm))) { Error = TEXT("output/return parameter ") + P->GetName(); return false; }
		if (P->GetOffset_ForUFunction() < 0 || P->GetOffset_ForUFunction() + P->GetSize() > F->ParmsSize) { Error = TEXT("parameter layout ") + P->GetName(); return false; }
	}
	for (const FName& N : Numeric)
	{
		FNumericProperty* P = FindFProperty<FNumericProperty>(F, N);
		if (!P || !P->HasAnyPropertyFlags(CPF_Parm) || !P->IsFloatingPoint()) { Error = TEXT("missing floating-point field ") + N.ToString(); return false; }
	}
	for (const FName& N : Objects)
	{
		if (N.IsNone()) continue;
		FObjectPropertyBase* P = FindFProperty<FObjectPropertyBase>(F, N);
		if (!P || !P->HasAnyPropertyFlags(CPF_Parm) || !P->PropertyClass || !P->PropertyClass->IsChildOf(AActor::StaticClass())) { Error = TEXT("missing object field ") + N.ToString(); return false; }
	}
	return true;
}

bool UGameObserveDelegateTap::BindPassive(AActor* Actor, FName DelegateName, const TArray<FName>& Numeric, const TArray<FName>& Objects, FReceive InReceive, FString& Error)
{
	if (!Actor || Victim.IsValid()) { Error = TEXT("invalid or already bound actor"); return false; }
	FMulticastDelegateProperty* Property = FindFProperty<FMulticastDelegateProperty>(Actor->GetClass(), DelegateName);
	if (!Property) { Error = TEXT("no multicast delegate ") + DelegateName.ToString(); return false; }
	UFunction* Signature = Property->SignatureFunction.Get();
	if (!TO_ValidateTapSignature(Signature, Numeric, Objects, Error)) return false;
	// One private receiver per signature: a metadata copy owned by this class. The game's class, function and data are untouched.
	static TMap<TWeakObjectPtr<UFunction>, TWeakObjectPtr<UFunction>> Receivers;
	UFunction* Receiver = Receivers.FindRef(Signature).Get();
	if (!Receiver)
	{
		const FName Name = *FString::Printf(TEXT("GameObservedDelegate_%d"), Receivers.Num());
		Receiver = DuplicateObject<UFunction>(Signature, StaticClass(), Name);
		if (!Receiver) { Error = TEXT("signature copy failed"); return false; }
		Receiver->SetFlags(RF_Transient);
		Receiver->FunctionFlags &= ~(FUNC_Delegate | FUNC_MulticastDelegate | FUNC_Native);
		Receiver->FunctionFlags |= FUNC_Event | FUNC_Public;
		Receiver->StaticLink(true);   // recompute the copy's own parameter layout
		if (Signature->ParmsSize != Receiver->ParmsSize || !Signature->IsSignatureCompatibleWith(Receiver)) { Error = FString::Printf(TEXT("copied signature mismatch (%d/%d bytes, compatible %d)"), Signature->ParmsSize, Receiver->ParmsSize, Signature->IsSignatureCompatibleWith(Receiver) ? 1 : 0); return false; }
		for (TFieldIterator<FProperty> It(Signature); It; ++It) if (It->HasAnyPropertyFlags(CPF_Parm))
		{
			FProperty* Other = FindFProperty<FProperty>(Receiver, It->GetFName());
			if (!Other || !It->SameType(Other) || It->GetOffset_ForUFunction() != Other->GetOffset_ForUFunction() || It->GetSize() != Other->GetSize()) { Error = TEXT("copied parameter mismatch"); return false; }
		}
		StaticClass()->AddFunctionToFunctionMap(Receiver, Name);
		Receivers.Add(Signature, Receiver);
	}
	CallbackFunction = Receiver; Victim = Actor; DelegateProperty = Property; Receive = MoveTemp(InReceive);
	Subscription.BindUFunction(this, Receiver->GetFName());
	if (!Subscription.IsBound()) { Error = TEXT("receiver not bound"); UnbindPassive(); return false; }
	Property->AddDelegate(Subscription, Actor, Property->ContainerPtrToValuePtr<void>(Actor));
	return true;
}

void UGameObserveDelegateTap::ProcessEvent(UFunction* Function, void* Params)
{
	if (Function && Function == CallbackFunction && Params)
	{
		if (AActor* A = Victim.Get()) if (Receive) Receive(A, Function, Params);
		return;   // our own listener received the game's broadcast; nothing is forwarded or invoked
	}
	Super::ProcessEvent(Function, Params);
}

void UGameObserveDelegateTap::UnbindPassive()
{
	if (AActor* A = Victim.Get()) if (DelegateProperty && Subscription.IsBound()) DelegateProperty->RemoveDelegate(Subscription, A, DelegateProperty->ContainerPtrToValuePtr<void>(A));
	Subscription.Unbind(); Receive = nullptr; DelegateProperty = nullptr; Victim.Reset(); CallbackFunction = nullptr;
}

void UGameObserveDelegateTap::BeginDestroy() { UnbindPassive(); Super::BeginDestroy(); }
