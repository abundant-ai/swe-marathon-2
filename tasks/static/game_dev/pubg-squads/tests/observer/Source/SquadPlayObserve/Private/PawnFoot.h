#pragma once

#include "Components/CapsuleComponent.h"
#include "Components/PrimitiveComponent.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/Pawn.h"

/**
 * Read the lower centre of a player's collision shape in world centimetres.
 * @param Pawn The possessed pawn (Character, Blueprint or another APawn subclass).
 * @param OutFoot Receives the capsule base or the base of the root collision bounds.
 * @return True when a measurable, registered physical shape exists.
 */
inline bool ObservePawnFoot(const APawn* Pawn, FVector& OutFoot)
{
    if (!IsValid(Pawn))
        return false;
    if (const ACharacter* Character = Cast<ACharacter>(Pawn))
    {
        const UCapsuleComponent* Capsule = Character->GetCapsuleComponent();
        if (!IsValid(Capsule))
            return false;
        OutFoot = Capsule->GetComponentLocation() - FVector(0, 0, Capsule->GetScaledCapsuleHalfHeight());
        const UCharacterMovementComponent *Movement = Character->GetCharacterMovement();
        if (Movement->IsMovingOnGround() && Movement->CurrentFloor.IsWalkableFloor())
            OutFoot.Z -= Movement->CurrentFloor.GetDistanceToFloor();
        return true;
    }
    const UPrimitiveComponent* Root = Cast<UPrimitiveComponent>(Pawn->GetRootComponent());
    if (!IsValid(Root) || !Root->IsRegistered())
        return false;
    OutFoot = Root->Bounds.Origin - FVector(0, 0, Root->Bounds.BoxExtent.Z);
    return true;
}
