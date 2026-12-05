// Optional read-only collision delegates. Never enable collision or manufacture contacts.
void UGameObserveSubsystem::ClearContactBindings()
{
 for (auto& Weak : ContactComponents) if (UPrimitiveComponent* C = Weak.Get()) {
  C->OnComponentBeginOverlap.RemoveDynamic(this, &UGameObserveSubsystem::OnObservedOverlap);
  C->OnComponentHit.RemoveDynamic(this, &UGameObserveSubsystem::OnObservedHit);
 }
 ContactComponents.Reset(); bContactLimitReported = false;
}
void UGameObserveSubsystem::BindContactActor(AActor* A)
{
 if (!IsValid(A) || ContactPairs.IsEmpty()) return;
 bool Relevant = false;
 for (const auto& Pair : ContactPairs) if (A->ActorHasTag(Pair.Key) || A->ActorHasTag(Pair.Value)) Relevant = true;
 if (!Relevant) return;
 if (ContactComponents.Num() >= 4096 && !bContactLimitReported) {
  bContactLimitReported = true;
  TSharedRef<FJsonObject> Limit = MakeShared<FJsonObject>(); Limit->SetStringField(TEXT("reason"), TEXT("contact_component_limit"));
  WriteEngineEvent(TEXT("observer_limit"), Limit);
 }
 TInlineComponentArray<UPrimitiveComponent*> Components(A);
 for (UPrimitiveComponent* C : Components) if (IsValid(C) && !ContactComponents.Contains(C) && ContactComponents.Num() < 4096) {
  C->OnComponentBeginOverlap.AddUniqueDynamic(this, &UGameObserveSubsystem::OnObservedOverlap);
  C->OnComponentHit.AddUniqueDynamic(this, &UGameObserveSubsystem::OnObservedHit);
  ContactComponents.Add(C);
 }
}
void UGameObserveSubsystem::EmitObservedContact(const TCHAR* Kind, UPrimitiveComponent* SelfComponent, AActor* Other, UPrimitiveComponent* OtherComponent, const FHitResult& Hit, bool bSweep, const FVector& Impulse)
{
 AActor* Self = SelfComponent ? SelfComponent->GetOwner() : nullptr;
 if (!IsValid(Self) || !Other || Self == Other || Self->GetWorld() != BoundWorld.Get() || Other->GetWorld() != Self->GetWorld()) return;
 bool Match = false;
 for (const auto& Pair : ContactPairs) if ((Self->ActorHasTag(Pair.Key) && Other->ActorHasTag(Pair.Value)) || (Other->ActorHasTag(Pair.Key) && Self->ActorHasTag(Pair.Value))) Match = true;
 if (!Match || !EventBudget()) return;
 TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
 J->SetStringField(TEXT("kind"), Kind);
 J->SetStringField(TEXT("self"), Self->GetName()); J->SetStringField(TEXT("self_class"), TO_Class(Self)); J->SetArrayField(TEXT("self_tags"), TO_Tags(Self));
 J->SetStringField(TEXT("other"), Other->GetName()); J->SetStringField(TEXT("other_class"), TO_Class(Other)); J->SetArrayField(TEXT("other_tags"), TO_Tags(Other));
 J->SetStringField(TEXT("self_component"), SelfComponent->GetName()); J->SetStringField(TEXT("other_component"), OtherComponent ? OtherComponent->GetName() : FString());
 J->SetStringField(TEXT("self_owner"), Self->GetOwner() ? Self->GetOwner()->GetName() : FString()); J->SetArrayField(TEXT("self_owner_tags"), TO_Tags(Self->GetOwner()));
 J->SetStringField(TEXT("other_owner"), Other->GetOwner() ? Other->GetOwner()->GetName() : FString()); J->SetArrayField(TEXT("other_owner_tags"), TO_Tags(Other->GetOwner()));
 J->SetStringField(TEXT("self_instigator"), Self->GetInstigator() ? Self->GetInstigator()->GetName() : FString()); J->SetArrayField(TEXT("self_instigator_tags"), TO_Tags(Self->GetInstigator()));
 J->SetStringField(TEXT("other_instigator"), Other->GetInstigator() ? Other->GetInstigator()->GetName() : FString()); J->SetArrayField(TEXT("other_instigator_tags"), TO_Tags(Other->GetInstigator()));
 J->SetBoolField(TEXT("from_sweep"), bSweep); J->SetField(TEXT("at"), TO_Vec(Hit.ImpactPoint)); J->SetNumberField(TEXT("impulse"), Impulse.Size());
 J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(Self->GetWorld()));
 WriteEngineEvent(TEXT("contact"), J);
}
void UGameObserveSubsystem::OnObservedOverlap(UPrimitiveComponent* SelfComponent, AActor* Other, UPrimitiveComponent* OtherComponent, int32 OtherBodyIndex, bool bFromSweep, const FHitResult& Hit)
{
 EmitObservedContact(TEXT("overlap_begin"), SelfComponent, Other, OtherComponent, Hit, bFromSweep, FVector::ZeroVector);
}
void UGameObserveSubsystem::OnObservedHit(UPrimitiveComponent* SelfComponent, AActor* Other, UPrimitiveComponent* OtherComponent, FVector Impulse, const FHitResult& Hit)
{
 EmitObservedContact(TEXT("hit"), SelfComponent, Other, OtherComponent, Hit, false, Impulse);
}
