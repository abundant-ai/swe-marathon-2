#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Character.h"
#include "../Domain/Locomotion.h"
#include "BRFighter.generated.h"

class UCameraComponent;
class UPoseableMeshComponent;
class USpringArmComponent;
class UStaticMeshComponent;
struct FBRMotionSample;

USTRUCT()
struct FBRClothMark
{
    GENERATED_BODY()
    UPROPERTY() FName Bone;
    UPROPERTY() FVector_NetQuantize10 Offset;
    UPROPERTY() FVector_NetQuantizeNormal Normal;
    UPROPERTY() int32 Serial = 0;
    UPROPERTY() float MatchTime = 0.f;
};

UCLASS()
class BATTLEROYALE_API ABRFighter : public ACharacter
{
    GENERATED_BODY()
  public:
    /** Set the capsule, third-person camera and network-predicted movement defaults. */
    ABRFighter();
    /** Build the visible articulated character and prepare its local audio layer. */
    virtual void BeginPlay() override;
    /** Animate foot placement, held gear and the dinner pose for this rendered frame. */
    virtual void Tick(float DeltaSeconds) override;
    /** A seated winner keeps facing their plate when their controller still has its old yaw. */
    virtual void FaceRotation(FRotator NewControlRotation, float DeltaTime = 0.f) override;
    /** Replicate those actions which nearby players can see or hear. */
    virtual void GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const override;
    /** Rebuild just the selected handheld model after a remote slot selection. */
    UFUNCTION() void EquipVisual();
    /** Store a short-lived puff separately from the persistent puncture on the moving character. */
    void MarkClothing(FVector WorldPoint, FVector WorldNormal);
    /** Fit currently worn gear to the moving render rig. */
    UFUNCTION() void DressGear();
    /** Switch this local player's camera without changing the replicated character. */
    void TogglePerspective();
    /** Return this player's active optical view, with zero meaning the regular camera. */
    int32 AimedSightPower() const;
    UPROPERTY(ReplicatedUsing = DressGear) int32 Helmet = 0;
    UPROPERTY(ReplicatedUsing = DressGear) int32 Vest = 0;
    /** Apply the replicated survivor's body, matching first-person sleeves and dinner outfit to this client. */
    UFUNCTION() void ApplyUniform();
    /** Display a client-visible effect and action sound for a confirmed game event. */
    UFUNCTION(NetMulticast, Unreliable) void ActionCue(int32 Cue, FVector_NetQuantize Target);
    /** Blend between close aim and the regular third-person view for this local player. */
    void Aim(bool bEnabled);
    /** Point at the world position from which this character presents a held item. */
    FVector HeldLocation() const;
    /** Read the equipped mesh's barrel frame for one shot.
     * @param Kind The weapon on the shot, so a later slot switch cannot move its origin.
     * @param bDisplayed Choose the owner's visible first-person model when available.
     * @param OutMuzzle Receives the mesh tip and its forward axis in world space on success.
     * @return Whether this weapon's posed mesh is available.
     */
    bool GetMuzzleFrame(int32 Kind, bool bDisplayed, FTransform& OutMuzzle) const;
    /** Return the shoe contact with the walking surface, or the airborne bottom of the capsule. */
    FVector InteractionFoot() const;
    UPROPERTY(Replicated) int32 Health = 100;
    UPROPERTY(ReplicatedUsing = EquipVisual) int32 Held = -1;
    UPROPERTY(ReplicatedUsing = EquipVisual) int32 Slung = -1;
    UPROPERTY(ReplicatedUsing = EquipVisual) int32 Sight = -1;
    UPROPERTY(ReplicatedUsing = EquipVisual) int32 SlungSight = -1;
    UPROPERTY(Replicated) int32 Squad = -1;
    UPROPERTY(ReplicatedUsing = ApplyUniform) uint8 Uniform = 0;
    UPROPERTY(ReplicatedUsing = DressGear) bool bEating = false;
    UPROPERTY(Replicated) int32 DinnerSeat = 0;
    UPROPERTY(Replicated) bool bDriving = false;
    UPROPERTY(Replicated) bool bReload = false;

  private:
    UPROPERTY() TObjectPtr<USpringArmComponent> Boom;
    UPROPERTY() TObjectPtr<UCameraComponent> Camera;
    UPROPERTY() TObjectPtr<USceneComponent> ViewAnchor;
    UPROPERTY() TObjectPtr<USceneComponent> Rig;
    UPROPERTY() TObjectPtr<USceneComponent> Grip;
    UPROPERTY() TObjectPtr<USceneComponent> CarryAnchor;
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> BackParts;
    UPROPERTY() TObjectPtr<UPoseableMeshComponent> Scout;
    UPROPERTY() TObjectPtr<UPoseableMeshComponent> Arms;
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> Gear;
    UPROPERTY(ReplicatedUsing=PaintMarks) TArray<FBRClothMark> Marks;
    UPROPERTY() TArray<TObjectPtr<class UDecalComponent>> Decals;
    int32 LastMark = 0;
    /** Project replicated contact marks onto the corresponding moving bone and its gear. */
    UFUNCTION() void PaintMarks();
    bool bFirstPerson = false;
    TArray<FTransform> RestBones;
    TArray<FName> DigitBones;
    TArray<FTransform> RestDigitBones;
    int32 LastHandShape = INDEX_NONE;
    double LastFingerPress = -1.;
    bool bLastHandEyeView = false;
    /** Copy the rig to the third-person mesh and the visible first-person sleeves.
     * @param Press Current index animation weight during an in-game shot.
     */
    void UpdateScoutPose(double Press);
    /** Apply each digit's authored local shape after the wrist has moved.
     * @param Press Interpolation from the resting index to the rendered shot pose.
     */
    void UpdateHandShape(double Press);
    UPROPERTY() TObjectPtr<UStaticMeshComponent> Supper;
    UPROPERTY() TObjectPtr<USceneComponent> Upper[2];
    UPROPERTY() TObjectPtr<USceneComponent> Lower[2];
    UPROPERTY() TObjectPtr<USceneComponent> Hands[2];
    UPROPERTY() TObjectPtr<USceneComponent> Pelvis;
    UPROPERTY() TObjectPtr<USceneComponent> Spine;
    UPROPERTY() TObjectPtr<USceneComponent> Chest;
    UPROPERTY() TObjectPtr<USceneComponent> Head;
    UPROPERTY() TObjectPtr<USceneComponent> Feet[2];
    FVector PlantedAt[2]{}, PlantedNormal[2]{}, SmoothedVelocity = FVector::ZeroVector;
    bool FootPlanted[2]{};
    double MoveBlend = 0., CrouchBlend = 0., ForwardLean = 0., SideLean = 0., CarryTurn = 0.;
    bool bDinnerMesh = false;
    /** Use the chair floor as the reference for the full eating cycle.
     * @param Side Zero for the free hand, one for the hand holding the chicken.
     * @param Progress Position along the shared plate-to-mouth arc.
     * @param Chair Physical seat frame in the world.
     */
    void PoseDinnerArm(int32 Side, double Progress, const FTransform& Chair);
    /** Solve the elbow to reach Wrist in rig space and turn the palm to HandRotation.
     * @param Side Zero for the left arm and one for the right.
     * @param Wrist Desired wrist position in the rig's local centimetres.
     * @param HandRotation Rest-to-posed rotation of the hand in the same space.
     * @param Meal True when using the relaxed elbow plane at the table.
     * @param Swivel Rotation around the shoulder-to-wrist line in radians.
     */
    void PoseArm(int32 Side, const FVector& Wrist, const FQuat& HandRotation, bool Meal, double Swivel = 0.);
    /** Move the equipped mesh and both hand targets together for the current animation frame.
     * @param Pitch Character's replicated view pitch in degrees.
     * @param Travel Forward stride and lateral sway of the player's upper body.
     * @param Kick Current recovery weight of the virtual item's movement.
     */
    void PoseCarriedItem(double Pitch, double Travel, double Kick);
    /** Follow a captured ankle target and hold a grounded boot at its contact point.
     * @param Side Left or right leg index.
     * @param Motion Interpolated motion-capture sample for this frame.
     * @param Travel Local heading of horizontal movement.
     * @param Blend Weight of the moving or airborne pose against standing.
     * @param Loading Whether the ankle has reached the back-moving part of its stride.
     * @param Seated Whether the character is in a chair or vehicle.
     */
    void PoseLeg(int32 Side, const FBRMotionSample& Motion, const FVector2D& Travel,
                 double Blend, bool Loading, bool Seated);
    UPROPERTY() TObjectPtr<USceneComponent> Thigh[2];
    UPROPERTY() TObjectPtr<USceneComponent> Shin[2];
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> WeaponParts;
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> ViewParts;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> WorldFlash;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> ViewFlash;
    UPROPERTY() TObjectPtr<USceneComponent> WorldMuzzle;
    UPROPERTY() TObjectPtr<USceneComponent> ViewMuzzle;
    /** Attach a marker at the measured end of an aligned world or first-person mesh.
     * @param Prop The active mesh with its import-axis correction already applied.
     * @return A marker whose X axis runs out of the visible barrel.
     */
    USceneComponent* MakeMuzzle(UStaticMeshComponent* Prop);
    /** Centre the short-lived flash on its weapon's moving marker.
     * @param Parent The barrel marker for this copy of the equipped mesh.
     * @return Unlit sprite component, hidden between displayed shots.
     */
    UStaticMeshComponent *MakeFlash(USceneComponent *Parent);
    /** Frame the local sleeves and their prop through the eye camera.
     * @param Visible True when the player sees a held item in first person.
     * @param Step Upper-body motion from the character's current stride.
     * @param Kick Current visual recovery from a shot.
     */
    void UpdateViewItem(bool Visible, double Step, double Kick);
    Dinner::Locomotion Gait;
    double KickUntil = -1.0, ReadyUntil = -1.0, FlashUntil = -1.0, FlinchUntil = -1.0;
    float ReloadBlend = 0.f;
    float SprintBlend = 0.f, ReadyBlend = 0.f;
    UPROPERTY(Replicated) bool bAiming = false;
    /** Share a change of aiming pose with the other players in the room. */
    UFUNCTION(Server, Reliable) void ServerAim(bool bEnabled);
    /** Fit a query capsule between two joints in parent space. Tag identifies the covered garment. */
    void FitContact(USceneComponent *Parent, FVector Start, FVector End, float Radius, FName Garment);
    /** Create one local skeleton pivot with a stable rest transform. */
    USceneComponent *Joint(USceneComponent *Parent, FName Name, FVector Position);
};
