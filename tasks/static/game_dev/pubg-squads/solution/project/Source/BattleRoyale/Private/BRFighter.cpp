#include "BRFighter.h"
#include "../Domain/Loot.h"
#include "../Domain/DinnerPose.h"
#include "BRState.h"
#include "BRFeast.h"

#include "BRGeometry.h"
#include "BRCarryPose.h"
#include "BRDigitPose.h"
#include "BRHumanMotion.h"
#include "Camera/CameraComponent.h"
#include "Camera/PlayerCameraManager.h"
#include "Components/CapsuleComponent.h"
#include "Components/DecalComponent.h"
#include "Components/PoseableMeshComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Materials/MaterialInterface.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/SpringArmComponent.h"
#include "Kismet/GameplayStatics.h"
#include "Net/UnrealNetwork.h"
#include "Sound/SoundWave.h"

namespace
{
const FName PoseNames[] = {TEXT("UpperL"), TEXT("LowerL"), TEXT("ThighL"), TEXT("ShinL"),
                           TEXT("UpperR"), TEXT("LowerR"), TEXT("ThighR"), TEXT("ShinR"),
                           TEXT("HandL"), TEXT("HandR"), TEXT("Torso"), TEXT("Spine"),
                           TEXT("Chest"), TEXT("Head"), TEXT("FootL"), TEXT("FootR")};
} // namespace

ABRFighter::ABRFighter()
{
    PrimaryActorTick.bCanEverTick = true;
    bReplicates = true;
    GetCapsuleComponent()->InitCapsuleSize(34, 92);
    GetCapsuleComponent()->SetCollisionResponseToChannel(ECC_Visibility, ECR_Block);
    GetCapsuleComponent()->SetCollisionResponseToChannel(ECC_Camera, ECR_Ignore);
    GetCharacterMovement()->GetNavAgentPropertiesRef().bCanCrouch = true;
    GetCharacterMovement()->MaxWalkSpeed = 435;
    GetCharacterMovement()->MaxWalkSpeedCrouched = 185;
    GetCharacterMovement()->JumpZVelocity = 440;
    GetCharacterMovement()->MaxAcceleration = 1150;
    GetCharacterMovement()->BrakingDecelerationWalking = 1050;
    GetCharacterMovement()->BrakingFrictionFactor = 1.0f;
    GetCharacterMovement()->AirControl = .24f;
    GetCharacterMovement()->bOrientRotationToMovement = false;
    bUseControllerRotationYaw = true;
    Boom = CreateDefaultSubobject<USpringArmComponent>(TEXT("ShoulderBoom"));
    Boom->SetupAttachment(RootComponent);
    Boom->SetRelativeLocation(FVector(0, 0, 56));
    Boom->TargetArmLength = 265;
    Boom->SocketOffset = FVector(0, 47, 8);
    Boom->bUsePawnControlRotation = true;
    Boom->bDoCollisionTest = true;
    Boom->bEnableCameraLag = true;
    Boom->CameraLagSpeed = 18.0f;
    Boom->CameraLagMaxDistance = 18.0f;
    Boom->bUseCameraLagSubstepping = true;
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("Eyes"));
    Camera->SetupAttachment(Boom, USpringArmComponent::SocketName);
    ViewAnchor = CreateDefaultSubobject<USceneComponent>(TEXT("EyeItemFrame"));
    ViewAnchor->SetupAttachment(Camera);
    Rig = CreateDefaultSubobject<USceneComponent>(TEXT("BodyRig"));
    // CharacterMovement interpolates the inherited mesh between network updates.
    Rig->SetupAttachment(GetMesh());
    Scout = CreateDefaultSubobject<UPoseableMeshComponent>(TEXT("Scout"));
    Scout->SetupAttachment(Rig);
    Scout->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Scout->SetCanEverAffectNavigation(false);
    Arms = CreateDefaultSubobject<UPoseableMeshComponent>(TEXT("LocalSleeves"));
    Arms->SetupAttachment(ViewAnchor);
    Arms->SetOnlyOwnerSee(true);
    Arms->SetVisibility(false);
    Arms->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Arms->SetCastShadow(false);
}

FVector ABRFighter::InteractionFoot() const
{
    FVector Foot = GetActorLocation() -
                   FVector(0, 0, GetCapsuleComponent()->GetScaledCapsuleHalfHeight());
    const UCharacterMovementComponent *Move = GetCharacterMovement();
    if (Move->IsMovingOnGround() && Move->CurrentFloor.IsWalkableFloor())
        Foot.Z -= Move->CurrentFloor.GetDistanceToFloor();
    return Foot;
}

USceneComponent *ABRFighter::Joint(USceneComponent *Parent, FName Name, FVector Pos)
{
    auto *Pivot = NewObject<USceneComponent>(
        this, MakeUniqueObjectName(this, USceneComponent::StaticClass(), Name));
    AddInstanceComponent(Pivot);
    Pivot->SetupAttachment(Parent);
    Pivot->SetRelativeLocation(Pos);
    Pivot->RegisterComponent();
    return Pivot;
}

void ABRFighter::BeginPlay()
{
    Super::BeginPlay();
    auto *Skin = LoadObject<USkeletalMesh>(nullptr, TEXT("/Game/RidgeArt/RidgeScout.RidgeScout"));
    if (!ensureMsgf(Skin && Skin->GetSkeleton(), TEXT("The player requires the cooked scout mesh and its skeleton")))
        return;
    Scout->SetSkinnedAssetAndUpdate(Skin, true);
    Arms->SetSkinnedAssetAndUpdate(LoadObject<USkeletalMesh>(nullptr, TEXT("/Game/RidgeArt/ScoutArms.ScoutArms")), true);
    ApplyUniform();
    for (const FName &Name : PoseNames)
    {
        if (!ensureMsgf(Scout->GetBoneIndex(Name) != INDEX_NONE, TEXT("Missing scout joint %s"), *Name.ToString())) return;
        RestBones.Add(Scout->GetBoneTransformByName(Name, EBoneSpaces::ComponentSpace));
    }
    for (const TCHAR* Side : {TEXT("L"), TEXT("R")})
        for (int32 Digit = 1; Digit <= 5; ++Digit)
            for (int32 Segment = 1; Segment <= 3; ++Segment)
            {
                const FName Name(*FString::Printf(TEXT("Digit%s%d%d"), Side, Digit, Segment));
                if (!ensureMsgf(Scout->GetBoneIndex(Name) != INDEX_NONE, TEXT("Missing hand joint %s"), *Name.ToString())) return;
                DigitBones.Add(Name);
                RestDigitBones.Add(Scout->GetBoneTransformByName(Name, EBoneSpaces::ComponentSpace));
            }
    // Align the artist's right shoulder with the controller's right side.
    const FVector Right = RestBones[4].GetLocation() - RestBones[0].GetLocation();
    Scout->SetRelativeRotation(FRotator(0, 90.0 - Right.Rotation().Yaw, 0));
    Scout->SetRelativeLocation(FVector(0, 0, -92));
    const FTransform Local = Scout->GetRelativeTransform();
    const FVector HipsAt = Local.TransformPosition(RestBones[10].GetLocation());
    const FVector SpineAt = Local.TransformPosition(RestBones[11].GetLocation());
    const FVector ChestAt = Local.TransformPosition(RestBones[12].GetLocation());
    Pelvis = Joint(Rig, TEXT("Hips"), HipsAt);
    Spine = Joint(Pelvis, TEXT("Back"), SpineAt - HipsAt);
    Chest = Joint(Spine, TEXT("Ribcage"), ChestAt - SpineAt);
    Head = Joint(Chest, TEXT("Neck"), Local.TransformPosition(RestBones[13].GetLocation()) - ChestAt);
    for (int32 I = 0; I < 2; ++I)
    {
        const int32 Offset = I * 4;
        const FVector Shoulder = Local.TransformPosition(RestBones[Offset].GetLocation());
        const FVector Elbow = Local.TransformPosition(RestBones[Offset + 1].GetLocation());
        const FVector Hip = Local.TransformPosition(RestBones[Offset + 2].GetLocation());
        const FVector Knee = Local.TransformPosition(RestBones[Offset + 3].GetLocation());
        Upper[I] = Joint(Chest, TEXT("Shoulder"), Shoulder - ChestAt);
        Lower[I] = Joint(Upper[I], TEXT("Elbow"), Elbow - Shoulder);
        const FVector Wrist = Local.TransformPosition(RestBones[8 + I].GetLocation());
        Hands[I] = Joint(Lower[I], TEXT("Wrist"), Wrist - Elbow);
        Thigh[I] = Joint(Pelvis, TEXT("Hip"), Hip - HipsAt);
        Shin[I] = Joint(Thigh[I], TEXT("Knee"), Knee - Hip);
        Feet[I] = Joint(Shin[I], TEXT("Ankle"), Local.TransformPosition(RestBones[14 + I].GetLocation()) - Knee);
    }
    FitContact(Rig, FVector(0, 0, -8), FVector(0, 0, 41), 17, TEXT("Vest"));
    FitContact(Rig, FVector(5, 0, 66), FVector(5, 0, 77), 11, TEXT("Helmet"));
    for (int32 Side = 0; Side < 2; ++Side)
    {
        FitContact(Upper[Side], FVector::ZeroVector, Lower[Side]->GetRelativeLocation(), 6, NAME_None);
        const FTransform Hand = Scout->GetBoneTransformByName(TEXT("GripR"), EBoneSpaces::ComponentSpace);
        FVector Forearm = Local.TransformPosition(Hand.GetLocation()) - Local.TransformPosition(RestBones[5].GetLocation());
        if (Side == 0)
            Forearm.Y *= -1;
        FitContact(Lower[Side], FVector::ZeroVector, Forearm, 5, NAME_None);
        FitContact(Thigh[Side], FVector::ZeroVector, Shin[Side]->GetRelativeLocation(), 9, NAME_None);
        FitContact(Shin[Side], FVector::ZeroVector, FVector(0, 0, -37), 6, NAME_None);
    }
    GetCapsuleComponent()->SetCollisionResponseToChannel(ECC_Visibility, ECR_Ignore);
    Grip = Joint(Hands[1], TEXT("RightHand"), FVector::ZeroVector);
    CarryAnchor = Joint(Rig, TEXT("CarriedItem"), FVector::ZeroVector);
    Supper = BRGeometry::DinnerProp(this, Grip, TEXT("ChickenPortion"), FVector(9.69265, -.73574, -4.09051));
    if (Supper)
    {
        const auto Bounds = Supper->GetStaticMesh()->GetBounds();
        const FVector Axis = Bounds.BoxExtent.X >= Bounds.BoxExtent.Y
            ? FVector(FMath::Sign(Bounds.Origin.X),0,0) : FVector(0,FMath::Sign(Bounds.Origin.Y),0);
        const FQuat InPalm(.00466160, -.34607176, -.30684178, .88660066);
        Supper->SetRelativeRotation(InPalm * FRotator(0, -Axis.Rotation().Yaw, 0).Quaternion());
        Supper->SetVisibility(false);
    }
    EquipVisual();
    DressGear();
    PaintMarks();
}

void ABRFighter::FitContact(USceneComponent *Parent, FVector Start, FVector End, float Radius, FName Garment)
{
    auto *BodyPart = NewObject<UCapsuleComponent>(this);
    AddInstanceComponent(BodyPart);
    BodyPart->SetupAttachment(Parent);
    const FVector Axis = End - Start;
    BodyPart->InitCapsuleSize(Radius, Radius + Axis.Size() * .5);
    BodyPart->SetRelativeLocation((Start + End) * .5);
    BodyPart->SetRelativeRotation(FQuat::FindBetweenNormals(FVector::UpVector, Axis.GetSafeNormal()));
    BodyPart->SetCollisionEnabled(ECollisionEnabled::QueryOnly);
    BodyPart->SetCollisionResponseToAllChannels(ECR_Ignore);
    BodyPart->SetCollisionResponseToChannel(ECC_Visibility, ECR_Block);
    BodyPart->SetGenerateOverlapEvents(false);
    BodyPart->SetCanEverAffectNavigation(false);
    if (!Garment.IsNone())
        BodyPart->ComponentTags.Add(Garment);
    BodyPart->RegisterComponent();
}

void ABRFighter::EquipVisual()
{
    if (!Grip)
        return;
    WorldFlash = nullptr;
    ViewFlash = nullptr;
    if (WorldMuzzle) WorldMuzzle->DestroyComponent();
    if (ViewMuzzle) ViewMuzzle->DestroyComponent();
    WorldMuzzle = nullptr;
    ViewMuzzle = nullptr;
    for (auto *Parts : {&WeaponParts, &BackParts, &ViewParts})
    {
        for (int32 I = Parts->Num() - 1; I >= 0; --I)
            if ((*Parts)[I]) (*Parts)[I]->DestroyComponent();
        Parts->Reset();
    }
    if (Slung >= 0 && Slung <= 3)
    {
        if (auto *BackWeapon = BRGeometry::WeaponProp(this, Chest, Slung, false))
        {
            const FQuat AcrossBack = FRotator(58, 90, 90).Quaternion();
            const FQuat Rotation = AcrossBack * BackWeapon->GetRelativeRotation().Quaternion();
            BackWeapon->SetRelativeRotation(Rotation);
            const FVector ChestRest = Scout->GetRelativeTransform().TransformPosition(RestBones[12].GetLocation());
            BackWeapon->SetRelativeLocation(FVector(-20, 0, 32) - ChestRest -
                Rotation.RotateVector(BackWeapon->GetStaticMesh()->GetBounds().Origin));
            BackParts.Add(BackWeapon);
            BRGeometry::AddSight(this, BackWeapon, SlungSight, true, BackParts);
        }
    }
    if (Held < 0 || Held > 3)
        return;
    auto *Prop = BRGeometry::WeaponProp(this, CarryAnchor, Held, false);
    if (!Prop) return;
    Prop->SetRelativeLocation(FVector::ZeroVector);
    WorldMuzzle = MakeMuzzle(Prop);
    // A newly equipped mesh can fire before the next animation tick.
    PoseCarriedItem(FRotator::NormalizeAxis(GetBaseAimRotation().Pitch), FMath::Sin(Gait.Stride) * MoveBlend, 0.);
    WeaponParts.Add(Prop);
    BRGeometry::AddSight(this, Prop, Sight, true, WeaponParts);
    if (GetNetMode() != NM_DedicatedServer)
    {
        WorldFlash = MakeFlash(WorldMuzzle);
        if (WorldFlash) WeaponParts.Add(WorldFlash);
    }
}

USceneComponent* ABRFighter::MakeMuzzle(UStaticMeshComponent* Prop)
{
    const FTransform& MeshInCarryFrame = Prop->GetRelativeTransform();
    auto* Muzzle = Joint(Prop, TEXT("BarrelTip"),
        MeshInCarryFrame.InverseTransformPosition(BRCarryFits[Held].Muzzle));
    Muzzle->SetRelativeRotation(MeshInCarryFrame.GetRotation().Inverse());
    return Muzzle;
}

bool ABRFighter::GetMuzzleFrame(int32 Kind, bool bDisplayed, FTransform& OutMuzzle) const
{
    if (Kind != Held || !WorldMuzzle || bEating || bDriving) return false;
    const bool Eye = bDisplayed && IsLocallyControlled() && bFirstPerson && !AimedSightPower() && ViewMuzzle;
    OutMuzzle = (Eye ? ViewMuzzle : WorldMuzzle)->GetComponentTransform();
    return true;
}

UStaticMeshComponent *ABRFighter::MakeFlash(USceneComponent *Parent)
{
    auto *Material = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_ShotPulse.M_ShotPulse"));
    if (!Material) return nullptr;
    const double Width = Held == 3 ? 37. : Held == 0 ? 25. : 22.;
    auto *Flash = BRGeometry::Part(this, Parent, TEXT("Shot light"), TEXT("Plane"), FVector::ZeroVector,
                                   FVector(Width), FLinearColor::White);
    if (Flash)
    {
        Flash->SetCastShadow(false);
        Flash->SetMaterial(0, Material);
        Flash->SetVisibility(false);
    }
    return Flash;
}

void ABRFighter::UpdateViewItem(bool Visible, double Step, double Kick)
{
    if (Visible && ViewParts.IsEmpty())
    {
        if (auto *Prop = BRGeometry::WeaponProp(this, ViewAnchor, Held, false))
        {
            Prop->SetRelativeLocation(FVector::ZeroVector);
            ViewParts.Add(Prop);
            BRGeometry::AddSight(this, Prop, Sight, true, ViewParts);
            ViewMuzzle = MakeMuzzle(Prop);
            ViewFlash = MakeFlash(ViewMuzzle);
            if (ViewFlash) ViewParts.Add(ViewFlash);
            for (const auto &Part : ViewParts)
            {
                Part->SetOnlyOwnerSee(true);
                Part->SetCastShadow(false);
            }
        }
    }
    Arms->SetVisibility(Visible);
    for (const auto &Part : ViewParts)
        if (Part != ViewFlash) Part->SetVisibility(Visible);
    if (ViewFlash && !Visible) ViewFlash->SetVisibility(false);
    if (!Visible) return;

    const FQuat Rotation = FRotator(1.5 + 2.8 * Kick - 7. * ReloadBlend - 6. * SprintBlend,
                                    -9. + 2. * Step, -5. - 15. * ReloadBlend - 5. * SprintBlend).Quaternion();
    const FVector WorldContact = CarryAnchor->GetComponentTransform().TransformPosition(BRCarryFits[Held].RearFace);
    const FVector EyeContact = Camera->GetComponentTransform().InverseTransformPosition(WorldContact);
    // Keep the near shoulder outside the frustum when a steep look turns the camera through the torso.
    const FVector Rear(FMath::Clamp(EyeContact.X, -14., 8.), FMath::Clamp(EyeContact.Y, 14., 26.),
                       FMath::Clamp(EyeContact.Z, -26., -10.));
    ViewAnchor->SetRelativeLocationAndRotation(Rear - Rotation.RotateVector(BRCarryFits[Held].RearFace), Rotation);
    Arms->SetRelativeTransform(Scout->GetComponentTransform().GetRelativeTransform(CarryAnchor->GetComponentTransform()));
}

void ABRFighter::MarkClothing(FVector WorldPoint, FVector WorldNormal)
{
    if (!Scout || !Scout->GetSkinnedAsset()) return;
    FBRClothMark Mark;
    Mark.Bone = Scout->FindClosestBone(WorldPoint, nullptr, 0.0f, false);
    const FTransform Anchor = Scout->GetSocketTransform(Mark.Bone);
    Mark.Offset = Anchor.InverseTransformPosition(WorldPoint);
    Mark.Normal = Anchor.InverseTransformVectorNoScale(WorldNormal).GetSafeNormal();
    Mark.Serial = Marks.IsEmpty() ? 1 : Marks.Last().Serial + 1;
    if (const auto *State = GetWorld()->GetGameState<ABRState>())
        Mark.MatchTime = State->GetServerWorldTimeSeconds();
    if (Marks.Num() >= 12) Marks.RemoveAt(0);
    Marks.Add(Mark);
    PaintMarks();
    ForceNetUpdate();
}

void ABRFighter::PaintMarks()
{
    if (GetNetMode() == NM_DedicatedServer || !Scout || !Scout->GetSkinnedAsset()) return;
    auto *Ink = LoadObject<UMaterialInterface>(nullptr,TEXT("/Game/BRMaterials/M_ClothPuncture.M_ClothPuncture"));
    if (!Ink) return;
    for (const auto &Mark : Marks)
    {
        if (Mark.Serial <= LastMark) continue;
        if (const auto *State = GetWorld()->GetGameState<ABRState>())
        {
            const double Remaining = .24 - (State->GetServerWorldTimeSeconds() - Mark.MatchTime);
            if (Remaining > 0.) FlinchUntil = GetWorld()->GetTimeSeconds() + FMath::Min(Remaining, .24);
        }
        auto *Decal = UGameplayStatics::SpawnDecalAttached(Ink, FVector(24, 5, 5), Scout,
            Mark.Bone, Mark.Offset, FVector(Mark.Normal).Rotation(), EAttachLocation::KeepRelativeOffset);
        if (Decal)
        {
            Decal->SetFadeScreenSize(.0002f);
            Decals.Add(Decal);
            if (Decals.Num() > 12)
            {
                if (Decals[0]) Decals[0]->DestroyComponent();
                Decals.RemoveAt(0);
            }
        }
        LastMark = Mark.Serial;
    }
}

void ABRFighter::DressGear()
{
    if (!Scout || !Scout->GetSkinnedAsset())
        return;
    if (bDinnerMesh != bEating) ApplyUniform();
    for (UStaticMeshComponent *Piece : Gear)
        if (Piece) Piece->DestroyComponent();
    Gear.Reset();
    for (const int32 Kind : {Helmet ? 6 + Helmet : -1, Vest ? 9 + Vest : -1})
        if (Kind >= 0)
        {
            const bool BesideChair = bEating && Kind <= 9;
            USceneComponent *Parent = BesideChair ? GetRootComponent() : static_cast<USceneComponent *>(Scout.Get());
            if (auto *Piece = BRGeometry::Wearable(this, Parent, Kind, BesideChair))
            {
                if (BesideChair)
                    Piece->AddRelativeLocation(FVector(-15, 39, -Dinner::SeatPawnHeight));
                else if (RestBones.Num() == UE_ARRAY_COUNT(PoseNames))
                {
                    // Worn assets are authored around the complete survivor in the reference pose.
                    const int32 Bone = Kind <= 9 ? 13 : 12;
                    Piece->AttachToComponent(Scout, FAttachmentTransformRules::KeepRelativeTransform, PoseNames[Bone]);
                    Piece->SetRelativeTransform(RestBones[Bone].Inverse());
                }
                Piece->SetOwnerNoSee(bFirstPerson && !bEating);
                Gear.Add(Piece);
            }
        }
}

void ABRFighter::TogglePerspective()
{
    bFirstPerson = !bFirstPerson;
}

int32 ABRFighter::AimedSightPower() const
{
    return bAiming && !bDriving && !bEating && Health > 0 && Held >= 0 && Held < 3
        ? Dinner::SightPower(Sight) : 0;
}

void ABRFighter::ApplyUniform()
{
    if (!Scout || !Arms || !Scout->GetSkinnedAsset()) return;
    static const TCHAR* Names[][4] = {
        {TEXT("RidgeScout"), TEXT("RidgeDiner"), TEXT("ScoutArms"), TEXT("Scout")},
        {TEXT("ScoutSlate"), TEXT("DinerSlate"), TEXT("ArmsSlate"), TEXT("Slate")},
        {TEXT("ScoutSage"), TEXT("DinerSage"), TEXT("ArmsSage"), TEXT("Sage")},
        {TEXT("ScoutClay"), TEXT("DinerClay"), TEXT("ArmsClay"), TEXT("Clay")}
    };
    const auto& Outfit = Names[Uniform % UE_ARRAY_COUNT(Names)];
    const TCHAR* BodyName = Outfit[bEating ? 1 : 0];
    auto* Body = LoadObject<USkeletalMesh>(nullptr, *FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), BodyName, BodyName));
    auto* Sleeves = LoadObject<USkeletalMesh>(nullptr, *FString::Printf(TEXT("/Game/RidgeArt/%s.%s"), Outfit[2], Outfit[2]));
    auto* Material = LoadObject<UMaterialInterface>(nullptr, *FString::Printf(TEXT("/Game/BRMaterials/M_%sFabric.M_%sFabric"), Outfit[3], Outfit[3]));
    if (!ensure(Body && Sleeves && Material)) return;
    if (Scout->GetSkinnedAsset() != Body) Scout->SetSkinnedAssetAndUpdate(Body, true);
    if (Arms->GetSkinnedAsset() != Sleeves) Arms->SetSkinnedAssetAndUpdate(Sleeves, true);
    Scout->SetMaterial(0, Material);
    Arms->SetMaterial(0, Material);
    bDinnerMesh = bEating;
    LastHandShape = INDEX_NONE;
}

void ABRFighter::FaceRotation(FRotator NewControlRotation, float DeltaTime)
{
    if (!bEating) Super::FaceRotation(NewControlRotation, DeltaTime);
}

void ABRFighter::PoseDinnerArm(int32 Side, double Progress, const FTransform& Chair)
{
    const auto Pose = Dinner::HandAtDinner(Progress, Side == 1);
    const FTransform RigSpace = Rig->GetComponentTransform();
    const FVector Goal = Chair.TransformPosition(FVector(Pose.X, Pose.Y, Pose.Z));
    PoseArm(Side, RigSpace.InverseTransformPosition(Goal), FQuat(Pose.Qx, Pose.Qy, Pose.Qz, Pose.Qw),
            true, Pose.ElbowSwivel);
}

void ABRFighter::PoseArm(int32 Side, const FVector& Wrist, const FQuat& HandRotation, bool Meal, double Swivel)
{
    const FTransform RigSpace = Rig->GetComponentTransform();
    const FVector S = RigSpace.InverseTransformPosition(Upper[Side]->GetComponentLocation());
    const FVector RestUpper = Lower[Side]->GetRelativeLocation();
    const FVector RestLower = Hands[Side]->GetRelativeLocation();
    const FVector ToGoal = Wrist - S;
    const double A = RestUpper.Size(), B = RestLower.Size();
    const double D = FMath::Clamp(ToGoal.Size(), FMath::Abs(A-B) + .01, A + B - .01);
    const FVector Reach = ToGoal.GetSafeNormal();
    const FVector RestPole = Meal ? FVector(-.14, Side ? .44 : -.44, -1.)
                                  : FVector(-.16, Side ? .31 : -.42, -1.);
    const FVector Outward = Meal ? RestPole : RigSpace.InverseTransformVectorNoScale(
        Chest->GetComponentQuat().RotateVector(RestPole));
    const FVector Pole = (Outward - Reach * FVector::DotProduct(Outward, Reach)).GetSafeNormal();
    if (!Meal)
    {
        // Rotate the elbow around its reach circle so that the hand continues the forearm.
        const FVector Forearm = HandRotation.RotateVector(RestLower.GetSafeNormal());
        const FVector Relaxed = (-Forearm + Reach * FVector::DotProduct(Reach, Forearm)).GetSafeNormal();
        const double Turn = FMath::Atan2(FVector::DotProduct(Reach, FVector::CrossProduct(Pole, Relaxed)),
                                          FVector::DotProduct(Pole, Relaxed));
        Swivel += FMath::Clamp(Turn, -.52, .52);
    }
    const FVector Bend = FQuat(Reach, Swivel).RotateVector(Pole);
    const double Along = (A*A - B*B + D*D) / (2.*D);
    const FVector Elbow = Reach * Along + Bend * FMath::Sqrt(FMath::Max(0., A*A - Along*Along));
    const FQuat Base = RigSpace.GetRotation();
    Upper[Side]->SetWorldRotation(Base * FQuat::FindBetweenNormals(RestUpper.GetSafeNormal(), Elbow.GetSafeNormal()));
    const FVector Forearm = (Reach * D - Elbow).GetSafeNormal();
    FQuat LowerRotation = FQuat::FindBetweenNormals(RestLower.GetSafeNormal(), Forearm);
    FQuat Swing, Twist;
    (HandRotation * LowerRotation.Inverse()).ToSwingTwist(Forearm, Swing, Twist);
    LowerRotation = FQuat::Slerp(FQuat::Identity, Twist, Meal ? .82 : .55) * LowerRotation;
    Lower[Side]->SetWorldRotation(Base * LowerRotation);
    Hands[Side]->SetWorldRotation(Base * HandRotation);
}

void ABRFighter::PoseCarriedItem(double Pitch, double Travel, double Kick)
{
    const FBRCarryFit& Fit = BRCarryFits[Held];
    const FTransform RigFrame = Rig->GetComponentTransform();
    const FQuat Body = Rig->GetComponentQuat().Inverse() * Chest->GetComponentQuat();
    const FQuat RestYaw = FRotator(0, Fit.Yaw, 0).Quaternion();
    const double Lowering = 3.5 * (1. - ReadyBlend) + 8. * SprintBlend;
    const double PitchRange = FMath::Lerp(45., 24., static_cast<double>(SprintBlend));
    const FQuat Tilt = FRotator(FMath::Clamp(Pitch - Body.Rotator().Pitch, -PitchRange, PitchRange) - Lowering - 12. * ReloadBlend + 3. * Kick,
                                SprintBlend * 4., -15. * ReloadBlend + (1. + 1.5 * SprintBlend) * Travel).Quaternion();
    const FVector Shoulder = RigFrame.InverseTransformPosition(Upper[1]->GetComponentLocation());
    const FVector Relax(1.8 * SprintBlend + .85 * ReloadBlend, Travel * (.25 * SprintBlend + .15 * ReloadBlend),
                        -1.5 * SprintBlend - .9 * ReloadBlend);
    const FQuat Rotation = (Body * Tilt * RestYaw).GetNormalized();
    const FVector Seat = Shoulder + Body.RotateVector(Fit.ShoulderContact + Relax);
    FTransform Pose(Rotation, Seat - Rotation.RotateVector(Fit.RearFace));
    // Keep both contact points on the displayed mesh when a long pose reaches the end of an arm.
    const FVector Wrists[] = {Fit.Left.Wrist, Fit.Right.Wrist};
    for (int32 Pass = 0; Pass < 2; ++Pass)
        for (int32 Side = 0; Side < 2; ++Side)
        {
            const FVector ArmRoot = RigFrame.InverseTransformPosition(Upper[Side]->GetComponentLocation());
            const FVector Arm = Pose.TransformPosition(Wrists[Side]) - ArmRoot;
            const double Available = Lower[Side]->GetRelativeLocation().Size() + Hands[Side]->GetRelativeLocation().Size() - .04;
            const double Distance = Arm.Size();
            if (Distance > Available)
                Pose.AddToTranslation(Arm * (Available / Distance - 1.));
        }
    CarryAnchor->SetRelativeTransform(Pose);
    PoseArm(0, Pose.TransformPosition(Fit.Left.Wrist), Pose.GetRotation() * Fit.Left.Rotation, false, Fit.Left.ElbowOffset);
    PoseArm(1, Pose.TransformPosition(Fit.Right.Wrist), Pose.GetRotation() * Fit.Right.Rotation, false, Fit.Right.ElbowOffset);
}

void ABRFighter::PoseLeg(int32 Side, const FBRMotionSample& Motion, const FVector2D& Travel,
                         double Blend, bool Loading, bool Seated)
{
    if (Seated)
    {
        FootPlanted[Side] = false;
        const double Pitch = bEating ? Dinner::SeatedThighPitch : 85.;
        Thigh[Side]->SetRelativeRotation(FRotator(Pitch, 0., 0.));
        Shin[Side]->SetRelativeRotation(FRotator(bEating ? -Pitch : -82., 0., 0.));
        Feet[Side]->SetRelativeRotation(FRotator::ZeroRotator);
        return;
    }
    const FTransform Space = Rig->GetComponentTransform();
    const float* Leg = Motion.Limb[Side];
    const double Speed = SmoothedVelocity.Size2D();
    const double CaptureStride = Speed < 350.
        ? FMath::Lerp(129.4, 222.1, FMath::Clamp((Speed-170.)/180.,0.,1.))
        : FMath::Lerp(222.1, 171.7, FMath::Clamp((Speed-350.)/290.,0.,1.));
    const double Scale = GetCharacterMovement()->IsMovingOnGround()
        ? Dinner::Locomotion::StrideLength(Speed) / CaptureStride : 1.;
    const double GroundOffset = FMath::Lerp(-10., 0., FMath::Clamp((Speed-195.)/155.,0.,1.))
        + 30. * FMath::Clamp((Speed-485.)/155.,0.,1.);
    const double Step = (Leg[FBRMotionSample::Forward] * Scale + GroundOffset*(1.-Gait.AirWeight))
        * Blend * (1. - .32 * CrouchBlend);
    const double Width = (Side ? 1. : -1.) * (12. + 2. * CrouchBlend);
    const double Lift = Leg[FBRMotionSample::Lift] * Blend;
    FVector Target = Space.TransformPosition(FVector(3. + Step * Travel.X,
        Width + Leg[FBRMotionSample::Across] * Blend * .55 + Step * Travel.Y, 0.));
    const bool Grounded = GetCharacterMovement()->IsMovingOnGround();
    double Floor = GetActorLocation().Z - GetCapsuleComponent()->GetScaledCapsuleHalfHeight();
    FVector Normal = FVector::UpVector;
    const bool Contact = Grounded && (MoveBlend < .12 || (Loading && Lift < 4.3));
    if (FootPlanted[Side] && Contact && FVector::DistSquared2D(Target, PlantedAt[Side]) < 105.*105.)
    {
        Target.X = PlantedAt[Side].X;
        Target.Y = PlantedAt[Side].Y;
        Floor = PlantedAt[Side].Z;
        Normal = PlantedNormal[Side];
    }
    else
    {
        FootPlanted[Side] = false;
        if (Grounded)
        {
            FHitResult Ground;
            const FVector Start(Target.X, Target.Y, Floor + 38.);
            FCollisionQueryParams Query(SCENE_QUERY_STAT(ScoutFoot), false, this);
            if (GetWorld()->LineTraceSingleByObjectType(Ground, Start, Start - FVector(0,0,94.),
                    FCollisionObjectQueryParams(ECC_WorldStatic), Query) && Ground.ImpactNormal.Z > .55)
            {
                Floor = Ground.ImpactPoint.Z;
                Normal = Ground.ImpactNormal;
            }
        }
        if (Contact)
        {
            PlantedAt[Side] = FVector(Target.X, Target.Y, Floor);
            PlantedNormal[Side] = Normal;
            FootPlanted[Side] = true;
        }
    }
    const FVector LocalNormal = Space.InverseTransformVectorNoScale(Normal);
    const double Slope = FMath::RadiansToDegrees(FMath::Atan2(-LocalNormal.X, LocalNormal.Z));
    const double Bank = FMath::RadiansToDegrees(FMath::Atan2(LocalNormal.Y, LocalNormal.Z));
    const FQuat Shoe = FRotator(Slope + Leg[FBRMotionSample::FootPitch] * Blend, 0., Bank).Quaternion();
    const FVector BootNormal = Shoe.UnrotateVector(LocalNormal);
    const double Sole = BRBootSupport(Side, BootNormal.X, BootNormal.Y, BootNormal.Z) / FMath::Max(.55, Normal.Z);
    Target.Z = Floor + (Grounded ? FMath::Max(9.1 + Lift, Sole) : 9.1 + Lift);
    const FVector Hip = Space.InverseTransformPosition(Thigh[Side]->GetComponentLocation());
    const FVector RestUpper = Shin[Side]->GetRelativeLocation();
    const FVector RestLower = Feet[Side]->GetRelativeLocation();
    const FVector Goal = Space.InverseTransformPosition(Target) - Hip;
    const double A = RestUpper.Size(), B = RestLower.Size();
    const double D = FMath::Clamp(Goal.Size(), FMath::Abs(A-B) + .01, A+B-.01);
    const FVector Direction = Goal.GetSafeNormal();
    const FVector Pole(1., Side ? .13 : -.13, .03);
    const FVector Bend = (Pole - Direction * FVector::DotProduct(Pole, Direction)).GetSafeNormal();
    const double Along = (A*A - B*B + D*D) / (2.*D);
    const FVector Knee = Direction * Along + Bend * FMath::Sqrt(FMath::Max(0., A*A - Along*Along));
    const FQuat Base = Space.GetRotation();
    Thigh[Side]->SetWorldRotation(Base * FQuat::FindBetweenNormals(RestUpper.GetSafeNormal(), Knee.GetSafeNormal()));
    Shin[Side]->SetWorldRotation(Base * FQuat::FindBetweenNormals(RestLower.GetSafeNormal(),
                                    (Direction*D - Knee).GetSafeNormal()));
    Feet[Side]->SetWorldRotation(Base * Shoe);
}

void ABRFighter::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (!Grip)
        return;
    if (Supper)
        Supper->SetVisibility(bEating, true);
    const bool Seated = bEating || bDriving;
    const FVector Velocity = GetVelocity();
    const double Speed = Velocity.Size2D();
    Gait.Advance(DeltaSeconds, Speed, GetCharacterMovement()->IsFalling(), Seated);
    const FVector Before = SmoothedVelocity;
    SmoothedVelocity = FMath::VInterpTo(SmoothedVelocity, Velocity, DeltaSeconds, 9.f);
    const FVector LocalMotion = GetActorRotation().UnrotateVector(SmoothedVelocity);
    const FVector Change = GetActorRotation().UnrotateVector((SmoothedVelocity - Before) / FMath::Max(.001f, DeltaSeconds));
    ForwardLean = FMath::FInterpTo(ForwardLean, FMath::Clamp(Change.X * .009, -9., 9.), DeltaSeconds, 5.);
    SideLean = FMath::FInterpTo(SideLean, FMath::Clamp(Change.Y * .009, -8., 8.), DeltaSeconds, 6.);
    const FVector2D GroundDirection(LocalMotion.X, LocalMotion.Y);
    const FVector2D Travel = GroundDirection.IsNearlyZero(1.) ? FVector2D(1.,0.) : GroundDirection.GetSafeNormal();
    MoveBlend = FMath::FInterpTo(MoveBlend, FMath::Clamp(Speed / 110., 0., 1.), DeltaSeconds, 10.);
    CrouchBlend = FMath::FInterpTo(CrouchBlend, bIsCrouched ? 1. : 0., DeltaSeconds, 12.);
    const double Air = FMath::Max(Gait.AirWeight, Gait.LandingWeight);
    const double JumpPhase = GetCharacterMovement()->IsFalling()
        ? .10 + .56 * FMath::Clamp(.5 - Velocity.Z / (2. * GetCharacterMovement()->JumpZVelocity), 0., 1.)
        : 1. - .32 * Gait.LandingWeight;
    const double Phase = Gait.Stride / (2.*PI);
    const auto Motion = BRSampleMotion(Phase, LocalMotion.Size2D(), Air, JumpPhase);
    const auto Next = BRSampleMotion(Phase+.002, LocalMotion.Size2D(), Air, JumpPhase);
    const double Weight = Seated ? 0. : FMath::Max(MoveBlend, Air);
    const double Wave = FMath::Sin(Gait.Stride);
    const double Kick = FMath::Clamp((KickUntil - GetWorld()->GetTimeSeconds()) * 9.0, 0.0, 1.0);
    const ABRState *Round = bEating ? GetWorld()->GetGameState<ABRState>() : nullptr;
    const double MealTime = Round ? Round->GetServerWorldTimeSeconds() - Round->ResultSeconds : 0.0;
    const double Bite = bEating ? Dinner::MealProgress(MealTime, DinnerSeat) : 0.;
    FTransform Chair = FTransform::Identity;
    const bool HasProp = Held >= 0 && Held < UE_ARRAY_COUNT(BRCarryFits) && !Seated;
    CarryTurn = FMath::FInterpTo(CarryTurn, HasProp ? -BRCarryFits[Held].Yaw : 0., DeltaSeconds, 9.);
    const double StanceYaw = Seated ? 0. : CarryTurn;
    const auto& B = Motion.Body;
    const double Idle = Seated ? 0. : (1.-Weight) * FMath::Sin(GetWorld()->GetTimeSeconds()*1.65 + Uniform);
    const FVector RestCentre = GetActorLocation() + FVector(0., 0., 92. - GetCapsuleComponent()->GetScaledCapsuleHalfHeight());
    const double BaseZ = GetMesh()->GetComponentTransform().InverseTransformPosition(RestCentre).Z;
    const double StanceDepth = 4. + 2. * FMath::Clamp((330.-LocalMotion.Size2D())/110.,0.,1.);
    if (bEating)
    {
        Chair = Round && Round->Feast ? Round->Feast->SeatFrame(DinnerSeat) :
            FTransform(GetActorQuat(), GetActorLocation() - FVector(0., 0., Dinner::SeatPawnHeight));
        const FVector At = Chair.TransformPosition(FVector(Dinner::SeatSetback, 0., Dinner::SeatRigHeight));
        Rig->SetWorldLocationAndRotation(At, Chair.GetRotation());
    }
    else
    {
        Rig->SetRelativeLocationAndRotation(FVector(0., B[FBRMotionSample::Sway]*Weight*.72, bDriving ? -35. :
            BaseZ - 30.*CrouchBlend + B[FBRMotionSample::Height]*Weight*.64
            - StanceDepth*MoveBlend*(1.-Air) - 3.*Gait.LandingWeight), FQuat::Identity);
    }
    Pelvis->SetRelativeRotation(Seated ? FRotator::ZeroRotator :
        FRotator(-2.*CrouchBlend, .20*StanceYaw + B[FBRMotionSample::HipYaw]*Weight*.78,
                 B[FBRMotionSample::HipRoll]*Weight*.7));
    const double Lean = Seated ? 0. : B[FBRMotionSample::ChestLean]*Weight*.76 + 15.*CrouchBlend + ForwardLean;
    const double Twist = .80*StanceYaw + (B[FBRMotionSample::ChestYaw] - B[FBRMotionSample::HipYaw]) * Weight;
    const double Roll = Seated ? 0. : (B[FBRMotionSample::ChestRoll] - B[FBRMotionSample::HipRoll]) * Weight + SideLean;
    const double ViewPitch = FRotator::NormalizeAxis(GetBaseAimRotation().Pitch);
    const double ReactionAge = .24 - (FlinchUntil - GetWorld()->GetTimeSeconds());
    const double Flinch = !Seated && ReactionAge > 0. && ReactionAge < .24
        ? FMath::Sin(PI * ReactionAge / .24) * (1. - ReactionAge / .24) : 0.;
    const double Look = (HasProp ? .48 * FMath::Clamp(ViewPitch, -84., 84.) + 1.6*Kick : 0.) + 8. * Flinch;
    Spine->SetRelativeRotation(FRotator(bEating ? -2.-2.*Bite : .38*Look-.46*Lean-.55*Idle, .42*Twist, .42*Roll));
    Chest->SetRelativeRotation(FRotator(bEating ? -2.-2.*Bite : .62*Look-.54*Lean-.45*Idle, .58*Twist, .58*Roll));
    Head->SetRelativeRotation(FRotator(bEating ? -8.+4.*Bite : .26*Look+.72*Lean+.7*Idle, -.82*StanceYaw +
        (B[FBRMotionSample::HeadYaw] - B[FBRMotionSample::ChestYaw])*Weight*.75, -.68*Roll));
    ReloadBlend = FMath::FInterpTo(ReloadBlend, bReload ? 1.f : 0.f, DeltaSeconds, 8.f);
    const bool Ready = bAiming || ReadyUntil > GetWorld()->GetTimeSeconds();
    ReadyBlend = FMath::FInterpTo(ReadyBlend, Ready ? 1.f : 0.f, DeltaSeconds, 11.f);
    const float Sprint = !Seated && !Ready && !bReload && !bIsCrouched
        ? FMath::Clamp(static_cast<float>((LocalMotion.Size2D() - 400.) / 170.), 0.f, 1.f) : 0.f;
    SprintBlend = FMath::FInterpTo(SprintBlend, Sprint, DeltaSeconds, 7.f);
    if (HasProp)
        PoseCarriedItem(ViewPitch, Wave * Weight, Kick);
    for (int I = 0; I < 2; ++I)
    {
        PoseLeg(I, Motion, Travel, Weight,
                Next.Limb[I][FBRMotionSample::Forward] <= Motion.Limb[I][FBRMotionSample::Forward] + .003, Seated);
        if (bEating)
        {
            PoseDinnerArm(I, Bite, Chair);
            continue;
        }
        if (HasProp) continue;
        Hands[I]->SetRelativeRotation(FRotator::ZeroRotator);
        const double Shoulder = Seated ? 48.0 : 6. + Weight * Motion.Limb[I][FBRMotionSample::ArmPitch];
        const double ElbowIn = (I ? 1. : -1.) * (Seated ? 18. : 24.);
        Upper[I]->SetRelativeRotation(FRotator(Shoulder, I ? -10 : 14, ElbowIn));
        Lower[I]->SetRelativeRotation(FRotator(13. + Weight * Motion.Limb[I][FBRMotionSample::ElbowBend], 0., 0.));
    }
    UpdateScoutPose(Kick);
    if (IsLocallyControlled())
    {
        const int32 Power = AimedSightPower();
        const bool EyeView = bFirstPerson || Power > 0;
        Boom->bEnableCameraLag = !EyeView;
        Boom->bDoCollisionTest = !EyeView;
        Boom->SocketOffset = EyeView ? FVector::ZeroVector : FVector(0, 47, 8);
        Boom->SetRelativeLocation(EyeView ? FVector(4, 0, BaseEyeHeight) : FVector(0, 0, 56));
        Boom->TargetArmLength = EyeView ? 0.0f :
            FMath::FInterpTo(Boom->TargetArmLength, bAiming ? 100.0f : 265.0f, DeltaSeconds, 12);
        const bool CameraInsideBody =
            FVector::DistSquared2D(Camera->GetComponentLocation(), GetActorLocation()) < FMath::Square(70.0);
        Scout->SetOwnerNoSee(!bEating && (EyeView || CameraInsideBody));
        UpdateViewItem(HasProp && bFirstPerson && !Power, Wave * Weight, Kick);
        for (const auto &Part : WeaponParts)
            if (Part) Part->SetOwnerNoSee(EyeView);
        for (const auto &Part : BackParts)
            if (Part) Part->SetOwnerNoSee(!bEating && (EyeView || CameraInsideBody));
        for (const auto &Part : Gear)
            if (Part) Part->SetOwnerNoSee(!bEating && (EyeView || CameraInsideBody));
        const float AimFov = Power > 0
            ? 2.f * FMath::RadiansToDegrees(FMath::Atan(FMath::Tan(FMath::DegreesToRadians(44.5f)) / Power))
            : 64.f;
        Camera->SetFieldOfView(FMath::FInterpTo(Camera->FieldOfView, bAiming ? AimFov : 89.f, DeltaSeconds, 14));
    }
    const bool FlashOn = HasProp && GetWorld()->GetTimeSeconds() < FlashUntil;
    if (WorldFlash) WorldFlash->SetVisibility(FlashOn);
    if (ViewFlash) ViewFlash->SetVisibility(FlashOn && IsLocallyControlled() && bFirstPerson && !AimedSightPower());
    if (FlashOn)
        if (const auto *View = UGameplayStatics::GetPlayerCameraManager(this, 0))
            for (UStaticMeshComponent *Flash : {WorldFlash.Get(), ViewFlash.Get()})
                if (Flash && Flash->IsVisible())
                    Flash->SetWorldRotation(FRotationMatrix::MakeFromZ(View->GetCameraLocation() - Flash->GetComponentLocation()).Rotator());
}

void ABRFighter::UpdateScoutPose(double Press)
{
    if (RestBones.Num() != UE_ARRAY_COUNT(PoseNames)) return;
    const FTransform Body = Scout->GetComponentTransform();
    const FQuat RestOrientation = Rig->GetComponentTransform().GetRelativeTransform(Body).GetRotation();
    USceneComponent *Joints[] = {Upper[0], Lower[0], Thigh[0], Shin[0],
                                 Upper[1], Lower[1], Thigh[1], Shin[1], Hands[0], Hands[1],
                                 Pelvis, Spine, Chest, Head, Feet[0], Feet[1]};
    // Write parents first so a child receives its final component-space transform this frame.
    for (const int32 Index : {10, 11, 12, 13, 0, 1, 8, 4, 5, 9, 2, 3, 14, 6, 7, 15})
    {
        const FTransform Joint = Joints[Index]->GetComponentTransform().GetRelativeTransform(Body);
        FTransform Bone = RestBones[Index];
        Bone.SetLocation(Joint.GetLocation());
        Bone.SetRotation((Joint.GetRotation() * RestOrientation.Inverse() * Bone.GetRotation()).GetNormalized());
        Scout->SetBoneTransformByName(PoseNames[Index], Bone, EBoneSpaces::ComponentSpace);
        if (bFirstPerson && Arms->GetSkinnedAsset())
            Arms->SetBoneTransformByName(PoseNames[Index], Bone, EBoneSpaces::ComponentSpace);
    }
    UpdateHandShape(Press);
}

void ABRFighter::UpdateHandShape(double Press)
{
    if (bEating || DigitBones.Num() != 30 || GetNetMode() == NM_DedicatedServer) return;
    const int32 Shape = !bDriving && Held >= 0 && Held < 4 ? Held : 4;
    const bool Eye = bFirstPerson && Arms->GetSkinnedAsset();
    const bool Changed = Shape != LastHandShape || Eye != bLastHandEyeView;
    Press = Shape == 4 ? 0. : FMath::Clamp(Press, 0., 1.);
    if (!Changed && FMath::IsNearlyEqual(Press, LastFingerPress, .005)) return;
    const FTransform Body = Scout->GetComponentTransform();
    const FQuat ToRig = Rig->GetComponentTransform().GetRelativeTransform(Body).GetRotation().Inverse();
    for (int32 Side = 0; Side < 2; ++Side)
    {
        const FTransform Wrist = Hands[Side]->GetComponentTransform().GetRelativeTransform(Body);
        for (int32 Joint = 0; Joint < 15; ++Joint)
        {
            const bool Index = Side == 1 && Joint >= 3 && Joint < 6 && Shape < 4;
            if (!Changed && !Index) continue;
            const auto& Rest = BRHandShapes[Shape][Side][Joint];
            FVector Position = Rest.Position;
            FQuat Rotation = Rest.Rotation;
            if (Index)
            {
                const auto& Down = BRPressedIndex[Shape][Joint - 3];
                Position = FMath::Lerp(Position, Down.Position, Press);
                Rotation = FQuat::Slerp(Rotation, Down.Rotation, Press);
            }
            const int32 I = Side * 15 + Joint;
            // The imported skeleton carries its centimetre conversion in the component-space scale.
            FTransform Bone = RestDigitBones[I];
            Bone.SetRotation((Wrist.GetRotation() * Rotation * ToRig * Bone.GetRotation()).GetNormalized());
            Bone.SetLocation(Wrist.TransformPosition(Position));
            Scout->SetBoneTransformByName(DigitBones[I], Bone, EBoneSpaces::ComponentSpace);
            if (Eye) Arms->SetBoneTransformByName(DigitBones[I], Bone, EBoneSpaces::ComponentSpace);
        }
    }
    LastHandShape = Shape;
    bLastHandEyeView = Eye;
    LastFingerPress = Press;
}

void ABRFighter::Aim(bool bEnabled)
{
    bAiming = bEnabled && Health > 0 && !bDriving && !bEating;
    if (!HasAuthority())
        ServerAim(bEnabled);
}

void ABRFighter::ServerAim_Implementation(bool bEnabled)
{
    bAiming = bEnabled && Health > 0 && !bDriving && !bEating;
}
FVector ABRFighter::HeldLocation() const
{
    return Grip ? Grip->GetComponentLocation() : GetActorLocation() + FVector(0, 0, 28);
}

void ABRFighter::ActionCue_Implementation(int32 Cue, FVector_NetQuantize Target)
{
    if (Cue >= 0 && Cue < 4)
    {
        const double Now = GetWorld()->GetTimeSeconds();
        KickUntil = Now + .12;
        FlashUntil = Now + .070;
        ReadyUntil = Now + .40;
    }
    const FString Name = FString::Printf(TEXT("/Game/Audio/Cue%d.Cue%d"), Cue, Cue);
    if (auto *Wave = LoadObject<USoundWave>(nullptr, *Name))
        UGameplayStatics::PlaySoundAtLocation(this, Wave, GetActorLocation(), .8f);

}

void ABRFighter::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRFighter, Health);
    DOREPLIFETIME(ABRFighter, Marks);
    DOREPLIFETIME(ABRFighter, Helmet);
    DOREPLIFETIME(ABRFighter, Vest);
    DOREPLIFETIME(ABRFighter, Held);
    DOREPLIFETIME(ABRFighter, Slung);
    DOREPLIFETIME(ABRFighter, Sight);
    DOREPLIFETIME(ABRFighter, SlungSight);
    DOREPLIFETIME(ABRFighter, Squad);
    DOREPLIFETIME(ABRFighter, Uniform);
    DOREPLIFETIME(ABRFighter, bEating);
    DOREPLIFETIME(ABRFighter, DinnerSeat);
    DOREPLIFETIME(ABRFighter, bDriving);
    DOREPLIFETIME(ABRFighter, bReload);
    DOREPLIFETIME_CONDITION(ABRFighter, bAiming, COND_SkipOwner);
}
