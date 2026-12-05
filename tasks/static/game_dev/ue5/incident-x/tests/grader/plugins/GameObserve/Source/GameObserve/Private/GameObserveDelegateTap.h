#pragma once
// Optional passive listener for an actor's own reflected multicast delegate (observe_damage_delegates).
// It subscribes like any other listener; it never invokes, replaces or edits the delegate, the actor or its class.
#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "UObject/ScriptDelegates.h"
#include "GameObserveDelegateTap.generated.h"

class FMulticastDelegateProperty;

UCLASS(Transient)
class UGameObserveDelegateTap : public UObject
{
	GENERATED_BODY()
public:
	using FReceive = TFunction<void(AActor*, UFunction*, void*)>;
	// Required: amount field (float/double). Optional actor fields may be empty names. False + Error on any mismatch.
	bool BindPassive(AActor* Actor, FName DelegateName, const TArray<FName>& RequiredNumeric, const TArray<FName>& OptionalObjects, FReceive InReceive, FString& Error);
	void UnbindPassive();
	virtual void ProcessEvent(UFunction* Function, void* Params) override;
	virtual void BeginDestroy() override;
private:
	TWeakObjectPtr<AActor> Victim;
	UPROPERTY(Transient) TObjectPtr<UFunction> CallbackFunction;
	FMulticastDelegateProperty* DelegateProperty = nullptr;
	FScriptDelegate Subscription;
	FReceive Receive;
};
