// Optional read-only semantic role aliases (observe_roles). Absent configuration: no role, no change to any row.
// A role is a watched public tag name. An actor belongs to it when it carries the tag itself, any configured tags_any
// tag, or (adapter fallback) its class name fully matches class_regex. Nothing here writes actor tags, state or input.
struct FTORoleSpec { FName Role; TArray<FName> TagsAny; FString ClassRegex; bool bHasRegex = false; };
static TArray<FTORoleSpec> GTO_Roles;
static TMap<TWeakObjectPtr<UClass>, TArray<FName>> GTO_RoleClassCache;

static void TO_ResetRoles() { GTO_Roles.Reset(); GTO_RoleClassCache.Reset(); }

// Roles the actor belongs to ONLY through the alias rules (not by carrying the role tag itself).
static void TO_AliasRoles(const AActor* A, TArray<FName>& Out)
{
	Out.Reset();
	if (!A || GTO_Roles.Num() == 0) return;
	UClass* C = A->GetClass();
	const TArray<FName>* ByClass = GTO_RoleClassCache.Find(C);
	if (!ByClass)
	{
		TArray<FName> Matched;
		const FString Name = C ? C->GetName() : FString();
		for (const FTORoleSpec& R : GTO_Roles)
		{
			if (!R.bHasRegex) continue;
			FRegexMatcher M(FRegexPattern(R.ClassRegex), Name);
			if (M.FindNext() && M.GetMatchBeginning() == 0 && M.GetMatchEnding() == Name.Len()) Matched.Add(R.Role);
		}
		ByClass = &GTO_RoleClassCache.Add(C, MoveTemp(Matched));
	}
	for (const FTORoleSpec& R : GTO_Roles)
	{
		if (A->Tags.Contains(R.Role)) continue;   // a real tag is not an alias
		bool bIn = ByClass->Contains(R.Role);
		for (const FName& T : R.TagsAny) if (!bIn && A->Tags.Contains(T)) bIn = true;
		if (bIn) Out.AddUnique(R.Role);
	}
}

// Parse {"observe_roles":{"Role":{"tags_any":["T"],"class_regex":"^X$"}}}. Returns false on a malformed entry (ignored whole).
static bool TO_ParseRoles(const TSharedPtr<FJsonObject>& Obj, TArray<FTORoleSpec>& Out, FString& Error)
{
	Out.Reset();
	if (!Obj.IsValid()) { Error = TEXT("observe_roles must be an object"); return false; }
	for (const auto& KV : Obj->Values)
	{
		const TSharedPtr<FJsonObject>* Spec = nullptr;
		const FString RoleName(*KV.Key);
		if (RoleName.IsEmpty() || !KV.Value.IsValid() || !KV.Value->TryGetObject(Spec) || !Spec || !Spec->IsValid()) { Error = TEXT("role spec must be an object: ") + RoleName; return false; }
		FTORoleSpec R; R.Role = FName(*RoleName);
		for (const auto& F : (*Spec)->Values)
			if (F.Key != TEXT("tags_any") && F.Key != TEXT("class_regex")) { Error = TEXT("unknown role field ") + FString(*F.Key); return false; }
		const TArray<TSharedPtr<FJsonValue>>* TA = nullptr;
		if ((*Spec)->HasField(TEXT("tags_any")))
		{
			if (!(*Spec)->TryGetArrayField(TEXT("tags_any"), TA)) { Error = TEXT("tags_any must be an array"); return false; }
			for (const TSharedPtr<FJsonValue>& V : *TA) { FString T; if (!V.IsValid() || !V->TryGetString(T) || T.IsEmpty()) { Error = TEXT("tags_any entries must be strings"); return false; } R.TagsAny.AddUnique(FName(*T)); }
		}
		if ((*Spec)->HasField(TEXT("class_regex")))
		{
			if (!(*Spec)->TryGetStringField(TEXT("class_regex"), R.ClassRegex) || R.ClassRegex.IsEmpty()) { Error = TEXT("class_regex must be a nonempty string"); return false; }
			R.bHasRegex = true;
		}
		Out.Add(MoveTemp(R));
	}
	return true;
}
