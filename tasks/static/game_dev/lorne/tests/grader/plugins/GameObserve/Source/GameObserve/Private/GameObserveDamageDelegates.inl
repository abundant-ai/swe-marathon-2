// Optional observe_damage_delegates: passive damage evidence from an actor's own reflected multicast delegate.
// Absent configuration: nothing is bound and no row changes. Rows are engine damage rows with hook "delegate"; they never claim
// OnTakeAnyDamage fired. Missing delegate, signature mismatch or missing fields give no evidence (one probe row per class).
#include "GameObserveDelegateTap.h"
#include "UObject/StrongObjectPtr.h"

struct FTODamageDelegateSpec
{
	TArray<FName> TagsAny; FString ClassRegex; bool bHasRegex = false;
	FName Delegate, Amount, Instigator, Causer, CauserOwner;
};
struct FTODamageDelegates
{
	TArray<FTODamageDelegateSpec> Specs;
	TMap<TWeakObjectPtr<AActor>, TStrongObjectPtr<UGameObserveDelegateTap>> Bound;
	TSet<TWeakObjectPtr<AActor>> Seen;
	TSet<TWeakObjectPtr<UClass>> ReportedFailure;
	void ResetBindings() { for (auto& KV : Bound) if (KV.Value.IsValid()) KV.Value->UnbindPassive(); Bound.Reset(); Seen.Reset(); ReportedFailure.Reset(); }
	void Reset() { ResetBindings(); Specs.Reset(); }
	const FTODamageDelegateSpec* Match(const AActor* A) const
	{
		const FString Name = A->GetClass()->GetName();
		for (const FTODamageDelegateSpec& S : Specs)
		{
			bool bIn = false;
			for (const FName& T : S.TagsAny) if (A->Tags.Contains(T)) { bIn = true; break; }
			if (!bIn && S.bHasRegex) { FRegexMatcher M(FRegexPattern(S.ClassRegex), Name); bIn = M.FindNext() && M.GetMatchBeginning() == 0 && M.GetMatchEnding() == Name.Len(); }
			if (bIn) return &S;
		}
		return nullptr;
	}
};
static FTODamageDelegates GTO_DamageDelegates;

static bool TO_ParseDamageDelegates(const TArray<TSharedPtr<FJsonValue>>& Arr, TArray<FTODamageDelegateSpec>& Out, FString& Error)
{
	Out.Reset();
	static const TSet<FString> Allowed = {TEXT("tags_any"), TEXT("class_regex"), TEXT("delegate"), TEXT("amount_field"), TEXT("instigator_field"), TEXT("causer_field"), TEXT("causer_owner_field")};
	for (const TSharedPtr<FJsonValue>& V : Arr)
	{
		const TSharedPtr<FJsonObject>* O = nullptr;
		if (!V.IsValid() || !V->TryGetObject(O) || !O || !O->IsValid()) { Error = TEXT("entries must be objects"); return false; }
		for (const auto& F : (*O)->Values) if (!Allowed.Contains(FString(*F.Key))) { Error = TEXT("unknown field ") + FString(*F.Key); return false; }
		FTODamageDelegateSpec S; FString Str;
		const TArray<TSharedPtr<FJsonValue>>* TA = nullptr;
		if ((*O)->HasField(TEXT("tags_any")))
		{
			if (!(*O)->TryGetArrayField(TEXT("tags_any"), TA)) { Error = TEXT("tags_any must be an array"); return false; }
			for (const TSharedPtr<FJsonValue>& T : *TA) { FString X; if (!T.IsValid() || !T->TryGetString(X) || X.IsEmpty()) { Error = TEXT("tags_any entries must be strings"); return false; } S.TagsAny.AddUnique(FName(*X)); }
		}
		if ((*O)->HasField(TEXT("class_regex"))) { if (!(*O)->TryGetStringField(TEXT("class_regex"), S.ClassRegex) || S.ClassRegex.IsEmpty()) { Error = TEXT("class_regex must be a nonempty string"); return false; } S.bHasRegex = true; }
		if (!S.TagsAny.Num() && !S.bHasRegex) { Error = TEXT("an actor selector (tags_any or class_regex) is required"); return false; }
		auto Field = [&](const TCHAR* K, FName& Dst, bool bRequired) -> bool
		{
			if (!(*O)->HasField(K)) return !bRequired;
			FString X; if (!(*O)->TryGetStringField(K, X) || X.IsEmpty()) return false; Dst = FName(*X); return true;
		};
		if (!Field(TEXT("delegate"), S.Delegate, true) || !Field(TEXT("amount_field"), S.Amount, true)) { Error = TEXT("delegate and amount_field are required strings"); return false; }
		if (!Field(TEXT("instigator_field"), S.Instigator, false) || !Field(TEXT("causer_field"), S.Causer, false) || !Field(TEXT("causer_owner_field"), S.CauserOwner, false)) { Error = TEXT("actor field names must be strings"); return false; }
		Out.Add(MoveTemp(S));
	}
	return true;
}

static AActor* TO_TapActor(UFunction* F, void* Params, FName Field)
{
	if (Field.IsNone()) return nullptr;
	FObjectPropertyBase* P = FindFProperty<FObjectPropertyBase>(F, Field);
	UObject* O = P ? P->GetObjectPropertyValue_InContainer(Params) : nullptr;
	if (AController* C = Cast<AController>(O)) return C->GetPawn() ? (AActor*)C->GetPawn() : (AActor*)C;
	return Cast<AActor>(O);
}
