// Editor-side source fixture for the policy reader. These input routes, source classes and
// claim methods are separate. The two source types happen to use the same distance limit.
void AIslandMode::PostLogin(APlayerController* NewPlayer)
{
    Super::PostLogin(NewPlayer);
    CastChecked<AIslandController>(NewPlayer)->SetGameplayMode(this);
}

FVector AIslandCharacter::Sole() const
{
    return GetActorLocation() - FVector(0, 0, GetCapsuleComponent()->GetScaledCapsuleHalfHeight());
}

bool ALootPile::CanCollect(const AIslandCharacter* Player) const
{
    const FVector Foot = Player->Sole();
    const FVector Anchor = PickupFloor->GetComponentLocation();
    return Player->IsAlive() && !Player->CurrentVehicle &&
           FVector::Dist(Foot, Anchor) <= 200.0 &&
           !GetWorld()->LineTraceTestByChannel(Foot, Anchor, ECC_WorldStatic);
}

bool ADeathCache::CanSearch(const AIslandCharacter* Player) const
{
    if (!Player->IsAlive() || Player->CurrentVehicle) return false;
    const FVector Sole = Player->Sole();
    const FVector Point = BodyGround->GetComponentLocation();
    if (FVector::DistSquared(Sole, Point) > 40000.0) return false;
    return !GetWorld()->LineTraceTestByChannel(Sole, Point, ECC_WorldStatic);
}

void AIslandMode::OnDeath(AIslandCharacter* Player)
{
    ADeathCache* Body = GetWorld()->SpawnActor<ADeathCache>(ADeathCache::StaticClass(),
        Player->Sole(), FRotator::ZeroRotator);
    Body->Possessions = MoveTemp(Player->Inventory);
}

void AIslandController::ServerOpenPile_Implementation(ALootPile* Pile)
{
    if (Pile && Pile->CanCollect(Character())) OpenPile = Pile;
}

void AIslandController::ServerTakeFromPile_Implementation(int32 Row)
{
    if (IsValid(OpenPile) && OpenPile->CanCollect(Character()))
        OpenPile->Stock.Transfer(Row, Character()->Inventory);
}

void AIslandController::ServerSearchBody_Implementation(ADeathCache* Body)
{
    if (Body && Body->CanSearch(Character())) OpenBody = Body;
}

void AIslandController::ServerClaimPossession_Implementation(int32 Row)
{
    if (IsValid(OpenBody) && OpenBody->CanSearch(Character()))
        OpenBody->Possessions.Transfer(Row, Character()->Inventory);
}

void AIslandController::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (!HasAuthority()) return;
    if (OpenPile && !OpenPile->CanCollect(Character())) OpenPile = nullptr;
    if (OpenBody && !OpenBody->CanSearch(Character())) OpenBody = nullptr;
}
