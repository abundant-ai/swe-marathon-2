#pragma once
#include "CoreMinimal.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "Tickable.h"
#include "Engine/World.h"
#include "GenericPlatform/GenericPlatformFile.h"
#include "GameObserveSubsystem.generated.h"

class UInputAction;
class UWidget;

/**
 * Contract between a game and its playtest tooling.
 *
 * The game REPORTS its logical state with ReportNumber/ReportString/ReportEvent (Blueprint-callable).
 * Independently, the playtest tooling OBSERVES the engine (pawn, vehicle, attachments, on-screen text, audio,
 * animation, frame times) and never trusts reported values alone.
 *
 * Command line (all optional):
 *   -GameObserveOut=<file.jsonl>   write reported state + observations (one JSON object per line)
 *   -GameObserveEvery=<frames>     observation period in frames (default 15)
 *   -GameInputTrace=<file.json>    play an input trace: [{"frame":N,"action":"/Game/Input/IA_Move","value":[x,y,z]} |
 *                                                        {"frame":N,"key":"E","event":"press|release"} |
 *                                                        {"frame":N,"shot":"name"} | {"frame":N,"quit":true} |
 *                                                        {"wait":N, ...}  (N frames after the previous step finished) |
 *                                                        {"goto":[x,y,z],"radius":250,"max_frames":3000}  input-only autopilot:
 *                                                         aims the camera (control rotation) and holds W (on foot) or W+A/D
 *                                                         steering (in a vehicle); never moves actors directly. |
 *                                                        {"camera":[x,y,z,pitch,yaw]} spectator view for keyframes (player is not moved) |
 *                                                        {"camera_release":true} back to the player's own camera]
 *                                                        any step may carry {"unless":{"key":K,"min":V}} or {"unless":{"key":K,"max":V}}:
 *                                                         skipped while the reported number K is >= min / <= max (its wait still
 *                                                         counts; an unreported K never skips)
 *   -GameShotDir=<dir>             where keyframe screenshots are written
 *
 * Engine-measured facts (observed by this plugin, independent of what the game reports):
 *   rows {"t":"engine_event","name":"spawn|destroy|damage|hit|overlap|possess|pause|map_loaded|save_file",...} written when they
 *   happen; {"t":"track",...} per-frame player samples flushed with every observation; "census" in every obs row;
 *   automation steps damage / goto_actor / look_at_actor / sweep / nav_path / capture / wait_until, each logging a {"t":"probe",...}
 *   result row ("probe" is the row type name).
 */
UCLASS()
class GAMEOBSERVE_API UGameObserveSubsystem : public UGameInstanceSubsystem, public FTickableGameObject
{
	GENERATED_BODY()
public:
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;
	virtual void Deinitialize() override;

	/** Report a numeric state value, e.g. ("money", 1250), ("fuel", 0.42). */
	UFUNCTION(BlueprintCallable, Category = "GameObserve", meta = (WorldContext = "WorldContextObject"))
	static void ReportNumber(const UObject* WorldContextObject, FName Key, double Value);

	/** Report a string state value, e.g. ("activity", "taxi_on_duty"). */
	UFUNCTION(BlueprintCallable, Category = "GameObserve", meta = (WorldContext = "WorldContextObject"))
	static void ReportString(const UObject* WorldContextObject, FName Key, const FString& Value);

	/** Scenario override (-GameScenario=<file.json>), e.g. ("start_money", 450). Returns Default if absent.
	 *  Games must apply documented overrides when a NEW game starts. */
	UFUNCTION(BlueprintCallable, BlueprintPure, Category = "GameObserve")
	static double GetScenarioNumber(FName Key, double Default);


 /** Strict context-aware scalar scenario readers. False means absent, null opt-out, invalid type or unavailable request.
  * Output resets to 0/empty/false on failure. Reads never apply state or report an outcome. */
 UFUNCTION(BlueprintCallable, BlueprintPure, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static bool TryGetScenarioNumber(const UObject* WorldContextObject,FName Key,double& Value);
 UFUNCTION(BlueprintCallable, BlueprintPure, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static bool TryGetScenarioString(const UObject* WorldContextObject,FName Key,FString& Value);
 UFUNCTION(BlueprintCallable, BlueprintPure, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static bool TryGetScenarioBool(const UObject* WorldContextObject,FName Key,bool& Value);

 /** Call AFTER the game applies a public start key and reads back its own field. These log GAME-REPORTED setup claims,
  * not independent application proof or gameplay evidence; they never change reported state, actors or input. */
 UFUNCTION(BlueprintCallable, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static void ReportScenarioAppliedNumber(const UObject* WorldContextObject,FName Key,double Actual);
 UFUNCTION(BlueprintCallable, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static void ReportScenarioAppliedString(const UObject* WorldContextObject,FName Key,const FString& Actual);
 UFUNCTION(BlueprintCallable, Category="GameObserve", meta=(WorldContext="WorldContextObject"))
 static void ReportScenarioAppliedBool(const UObject* WorldContextObject,FName Key,bool Actual);

	/** Report a discrete game event, e.g. ("fare_paid", "{\"amount\":42}"). */
	UFUNCTION(BlueprintCallable, Category = "GameObserve", meta = (WorldContext = "WorldContextObject"))
	static void ReportEvent(const UObject* WorldContextObject, FName Name, const FString& PayloadJson);

	// FTickableGameObject
	virtual void Tick(float DeltaTime) override;
	virtual TStatId GetStatId() const override { RETURN_QUICK_DECLARE_CYCLE_STAT(UGameObserveSubsystem, STATGROUP_Tickables); }
	virtual bool IsTickable() const override { return !IsTemplate(); }
	virtual bool IsTickableWhenPaused() const override { return bCompletion || bGoalActive || bDragActive; }
	virtual ETickableTickType GetTickableTickType() const override { return ETickableTickType::Conditional; }

private:
 static void RecordScenarioApplication(const UObject* WorldContextObject,FName Key,const FString& ValueType,const TSharedPtr<class FJsonValue>& Actual,bool ActualValid);
	static UGameObserveSubsystem* Get(const UObject* WorldContextObject);
	void WriteLine(const FString& Line);
	void Observe();
	void PlayTrace();
	void CollectScreenText(TArray<FString>& Out) const;

	TMap<FName, double> Numbers;
	TMap<FName, FString> Strings;
    TMap<FName, TSharedPtr<class FJsonObject>> ReportOrigins;
    TMap<TWeakObjectPtr<UWorld>, int64> ReportWorldTokens;
    int64 NextReportWorldToken = 0;
    int64 ReportWorldToken(UWorld* World);
    void RecordReportOrigin(const UObject* Context, FName Key);
	TUniquePtr<FArchive> OutFile;
	TUniquePtr<IFileHandle> OutHandle;   // observe.jsonl: plain write() per line (no fdatasync per line)
	int64 Frame = 0;
	double SimTime = 0.0;
	int32 ObserveEvery = 15;
	FString ShotDir;
	TArray<TSharedPtr<class FJsonObject>> Trace;
	int32 TraceIdx = 0;
	TArray<float> RealFrameMs;
	double LastRealTime = 0.0;
	// [VERSION 10] render-asset wait before shot / capture steps (wall seconds spent, removed from the real frame time of that frame)
	double AssetWaitSec = 0.0; int32 AssetHoldIdx = -1; int64 AssetHoldUntil = -1; int32 AssetRounds = 0;
	// [VERSION 12] frames rendered after a long wait (exposure / lighting settle) are left out of the real frame-time windows
	TMap<FString,double> AssetWaitSpent; bool bAssetWaitFailed=false;
	double LastAssetWaitWall = 0.0; int64 AssetSettleUntil = -1;
	UPROPERTY() TMap<FString, TObjectPtr<UInputAction>> ActionCache;
	TMap<FString, FVector> HeldActions;
	// Closed-loop goal execution; all policy comes from the trace contract.
	bool bDragActive=false; FVector2D DragFrom=FVector2D::ZeroVector,DragTo=FVector2D::ZeroVector; FName DragButton; int64 DragStart=0,DragEnd=0;
	void TickDrag(bool bCancel=false);
	int64 GoalLastAimFrame=-1; FRotator GoalPreviousAimRotation=FRotator::ZeroRotator; double GoalLastAxisX=0,GoalLastAxisY=0,GoalMouseGainX=4,GoalMouseGainY=-4;
	int32 GoalAimStableFrames=0; FString GoalAimTargetName;
	TSharedPtr<class FJsonObject> GoalSpec; FString GoalKind, GoalName;
	int64 GoalStart=0, GoalDeadline=0, GoalNextInput=0, GoalLastProgress=0;
	bool bCompletion=false, bGoalActive=false, bGoalApproaching=false;
	bool bGoalSawTarget=false; int64 GoalLastAttackFrame=-1, GoalDamageCursor=0, GoalInputCheckFrame=0;
	double GoalLearnedRange=0, GoalLastAttackDistance=0; FString GoalLastAttackActor; FVector GoalInputCheckPosition=FVector::ZeroVector;
	TWeakObjectPtr<AActor> GoalActor; FVector GoalLastPosition=FVector::ZeroVector;
	TWeakObjectPtr<UWidget> GoalDropRetrySource,GoalDropRetryDestination;
 TWeakObjectPtr<UWorld> GoalDropRetryWorld;
 TSet<TWeakObjectPtr<UWidget>> GoalDropRetryTried;
 FString GoalDropRetryTooltipKey;
 bool bGoalDropRetryArmed=false,bGoalDropRetryAwaitingRelease=false,bGoalDropRetryReleased=false;
 int64 GoalDropRetryOffCursorFrame=-1;
 void ResetGoalDropRetry();
	int32 GoalHoverIndex=0; int64 GoalHoverReadyFrame=0; FVector2D GoalHoverPosition=FVector2D::ZeroVector; bool bGoalHoverPending=false; TArray<FString> GoalHoverBaselineTexts;
	TWeakObjectPtr<UWidget> GoalHoverWallWidget; TWeakObjectPtr<UWorld> GoalHoverWallWorld; double GoalHoverWallStartedSeconds=-1; int64 GoalHoverWallStartedFrame=-1;
 void ResetGoalHoverSeconds();
	TWeakObjectPtr<UWidget> GoalUIClickWidget; FVector2D GoalUIClickPosition=FVector2D::ZeroVector; int64 GoalUIClickReadyFrame=-1,GoalUIRouteAttempt=0;
	bool DispatchGoalUIClick(APlayerController* PC,UWidget* Widget,const FVector2D& Position,const FKey& Button,FString& ActualRoute);
	TMap<FName,double> GoalLastNumbers;
	TMap<FString,int64> GoalMarks;
	struct FGoalNumberBaseline { TWeakObjectPtr<UWorld> World; TMap<FName,double> Values; };
	TMap<FString,FGoalNumberBaseline> GoalNumberBaselines;
	void SnapshotGoalNumbers(const FString& Mark, UWorld* World);
	TArray<TSharedPtr<class FJsonObject>> GoalEvents;
	TArray<FString> ActorFields, SaveFields;
	TMap<FString,TArray<TSharedPtr<class FJsonValue>>> Procedures; TSet<FString> ActiveCalls;
	void TickGoal(UWorld* World, class APlayerController* PC);
	void FinishGoal(class APlayerController* PC, bool bOk, const FString& Reason);
	void GoalAim(class APlayerController* PC, const FVector& Target);
	void StartStandaloneAim(class APlayerController* PC);
	void TickStandaloneAim(class UWorld* World,class APlayerController* PC);
	int64 StandaloneAimLastFrame=-1;
	void GoalInput(class APlayerController* PC, const FName& Key, int64 HoldFrames);
	TSharedRef<class FJsonObject> NumericFields(UObject* Object) const;
	// sequential trace / autopilot state
	double QuitCaptureWaitStart = -1; // only armed by quit while a screenshot is queued
	int64 StepReadyFrame = 0;
	TMap<FName, int64> KeyReleaseFrames; int64 HoldKeyUntil = 0;
	bool bGotoActive = false;
	FVector GotoTarget = FVector::ZeroVector;
	float GotoRadius = 250.f;
 double GotoFightVerticalTolerance=-1; bool bGotoFightLOS=false,bGotoFightCompletePathRequired=false,bGotoNativePathComplete=false;
 TWeakObjectPtr<AActor> GoalLOSHeldTarget;
 int64 GoalFightAttackReleaseFrame=-1,GoalCombatAimNextFrame=-1,GoalCombatAimPressFrame=-1; bool bGoalCombatAimRepressPending=false;
	int64 GotoDeadline = 0, GotoStart = 0, LastProgressFrame = 0;
	float BestDist = 1e30f;
	TSet<FName> HeldKeys;
	TArray<FVector> PathPoints; int32 PathIdx = 0;
	void TickGoto(class APlayerController* PC);
	void SetKey(class APlayerController* PC, const FName& Key, bool bDown);
	void EndGoto(class APlayerController* PC, bool bOk);
	UPROPERTY() TObjectPtr<class ACameraActor> ShotCamera;
	// last observed location of every other pawn (for `pawns_displaced`)
	TMap<TWeakObjectPtr<class APawn>, FVector> LastPawnLoc;
	// armed screenshots: {"arm_shots": [["name", delay_frames], ...], "when": {"key": "xp", "min": 5}} takes each named shot once,
	// delay_frames after the first frame on which the game's reported number `key` satisfies min/max (independent of the trace position)
	struct FArmedShot { FString Name; int32 Delay = 0; FName Key; bool bMin = false, bMax = false; double Min = 0.0, Max = 0.0; int64 FireAt = -1; bool bDone = false; int32 AssetRounds = 0; };
	TArray<FArmedShot> ArmedShots;
	void TickArmedShots();

	// ------------------------------------------------------------------ engine-measured facts and automation steps
	UFUNCTION() void OnAnyDamage(AActor* DamagedActor, float Damage, const class UDamageType* DamageType, class AController* InstigatedBy, AActor* DamageCauser);
	UFUNCTION() void OnPawnHit(AActor* SelfActor, AActor* OtherActor, FVector NormalImpulse, const FHitResult& Hit);
	UFUNCTION() void OnPawnOverlap(AActor* OverlappedActor, AActor* OtherActor);
 bool bContactLimitReported = false;
 TArray<TPair<FName,FName>> ContactPairs;
 TSet<TWeakObjectPtr<class UPrimitiveComponent>> ContactComponents;
 void ClearContactBindings();
 void BindContactActor(AActor* Actor);
 void EmitObservedContact(const TCHAR* Kind, class UPrimitiveComponent* SelfComponent, AActor* Other, class UPrimitiveComponent* OtherComponent, const FHitResult& Hit, bool bSweep, const FVector& Impulse);
 UFUNCTION() void OnObservedOverlap(class UPrimitiveComponent* SelfComponent, AActor* Other, class UPrimitiveComponent* OtherComponent, int32 OtherBodyIndex, bool bFromSweep, const FHitResult& Hit);
 UFUNCTION() void OnObservedHit(class UPrimitiveComponent* SelfComponent, AActor* Other, class UPrimitiveComponent* OtherComponent, FVector Impulse, const FHitResult& Hit);
	void OnWorldInit(UWorld* World, const UWorld::InitializationValues IVS);
	void OnWorldCleanup(UWorld* World, bool bSessionEnded, bool bCleanupResources);
	void BindWorld(UWorld* World);
	void UnbindWorld();
	void HandleActorSpawned(AActor* Actor);
	void HandleActorDestroyed(AActor* Actor);
	void BindActorDamage(AActor* Actor);
	void SweepDamageBindings(UWorld* World, bool bAllActors);
	bool EventBudget();
	void WriteEngineEvent(const TCHAR* Name, const TSharedRef<class FJsonObject>& J);
	void WriteProbe(const TCHAR* Step, const TSharedRef<class FJsonObject>& J);
	void TickProbe(UWorld* World);
	void RecordTrack(class APlayerController* PC, class APawn* P);
	void FlushTrack();
	void ScanSaveGames(bool bEmit);
	void AddCensus(const TSharedRef<class FJsonObject>& J, UWorld* World);
	float PoseDeviation(class USkinnedMeshComponent* C);
	AActor* ResolveActor(UWorld* World, const TSharedPtr<class FJsonObject>& Spec, bool bDefaultNearest, TArray<AActor*>* OutAll) const;
	bool ResolvePoint(UWorld* World, const TSharedPtr<class FJsonValue>& V, FVector& Out, FString& Desc) const;
	void StartGoto(UWorld* World, class APlayerController* PC, const FVector& Target, float Radius, int64 MaxFrames, bool bUseNav);
	TSharedPtr<struct FTOFloorGraph> FloorGraph;
	bool bFloorGraphWorldLost = false;
	void TickFloorGraph(UWorld* World, class APlayerController* PC);
	void ResetFloorGraph(class APlayerController* PC, bool WorldLost = false);
	void TickCapture(UWorld* World);
	bool WaitRenderAssets(const FString& Name, const TCHAR* Step);
	int32 AssetSettleFrames() const;

	TWeakObjectPtr<UWorld> BoundWorld, LastTickWorld;
	FDelegateHandle SpawnHandle, DestroyHandle, WorldInitHandle, WorldCleanupHandle;
	TArray<TPair<TWeakObjectPtr<AActor>, int64>> PendingSpawns;
	TSet<TWeakObjectPtr<AActor>> DamageBound;
	TMap<FName, int32> SpawnRowsPerClass;
	int64 EventsFrame = -1; int32 EventsThisFrame = 0; int32 EventsDropped = 0;
	int32 MaxEventsPerFrame = 1024; int32 MaxSpawnRowsPerClass = 5000;
	TWeakObjectPtr<class APawn> LastPlayerPawn; FString LastPlayerPawnClass, LastPlayerPawnName; bool bPossessKnown = false;
	TWeakObjectPtr<class APawn> HitBoundPawn;
	bool bLastPaused = false; bool bPauseKnown = false;
	TMap<TWeakObjectPtr<AActor>, int64> LastHitFrame, LastOverlapFrame, RecentlyDamaged;
	TArray<TSharedPtr<class FJsonValue>> TrackRows; TArray<TSharedPtr<class FJsonValue>> TrackAnims; FString LastTrackAnim;
	TArray<FVector> PrevPose; TWeakObjectPtr<class USkinnedMeshComponent> PrevPoseComp;
	TMap<TWeakObjectPtr<class USkinnedAsset>, TArray<FVector>> RefPoseCache;
	TMap<TWeakObjectPtr<class APawn>, TArray<FVector>> CensusPose;
	TMap<FString, TPair<int64, int64>> SaveFiles; bool bSaveScanned = false;
	// goto_actor: follow a moving actor
	TWeakObjectPtr<AActor> GotoActor; int64 GotoRepathFrame = 0; FVector GotoPathTarget = FVector::ZeroVector; bool bGotoNav = true;
	// goto_actor vehicle options: speed limit, stop phase, keep creeping until on navmesh, end when gone
	float GotoMaxSpeed = 0.f, GotoStopSpeed = 5.f, GotoMinRadius = 0.f; bool bGotoStop = false, bGotoStopping = false, bGotoStopOnNav = false;
	bool bGotoEndWhenGone = false, bGotoHadActor = false, bGotoGone = false; int32 GotoStopFrames = 0;
	// look_at_actor {"track": N}: keep re-aiming at the actor for N frames (non-blocking)
	TWeakObjectPtr<AActor> AimActor; int64 AimUntil = 0;
	// wait_until
	bool bWaitUntil = false; TSharedPtr<class FJsonObject> WaitSpec; int64 WaitDeadline = 0, WaitStart = 0; int32 WaitHold = 1, WaitHeld = 0; FString WaitName;
	bool CheckWaitCondition(UWorld* World, const TSharedPtr<class FJsonObject>& C) const;
 bool CheckWaitConditionEligible(UWorld* World,const TSharedPtr<FJsonObject>& C,bool& Available) const;
	void TickWaitUntil(UWorld* World);
	// watched public tags: lifecycle rows (tag_gained / tag_lost) and an all-actor tag census
	TArray<FName> WatchTags;
	FString CensusPriority; // empty/legacy preserves existing bounded-list order
	TMap<TWeakObjectPtr<AActor>, uint32> WatchedMask;
	void ScanWatchedTags(UWorld* World);
	void BindDamageDelegateTaps(UWorld* World);
	uint32 WatchMaskOf(const AActor* A) const;
	void EmitTagRow(AActor* A, int32 Bit, bool bGained, bool bDestroyed);
	int32 CensusMax = 32; bool bForceAnimUpdate = false;   // census list length; force bone updates of off-screen pawns (measurement only)
	bool bNotifyRigidHits = false; uint32 TagBaselineBits = 0xFFFFFFFFu;   // watched-tag bits whose next scan is a silent baseline
	double ProbeSecAccum = 0.0, ProbeSecMax = 0.0; int32 ProbeFrames = 0;
	TSet<TWeakObjectPtr<AActor>> HitBoundTagged;
	UFUNCTION() void OnTaggedHit(AActor* SelfActor, AActor* OtherActor, FVector NormalImpulse, const FHitResult& Hit);
	TMap<uint64, int64> PairHitFrame;
	bool bProbeDamage = false;
	FString CurStepName;
	void WriteSpawnRow(AActor* A, int64 SpawnFrame);
	// capture: scene capture owned by this plugin (fixed camera pose)
	bool bCaptureActive = false; int32 CaptureFramesLeft = 0; FString CaptureName; int32 CaptureW = 1280, CaptureH = 720;
	UPROPERTY() TObjectPtr<class ASceneCapture2D> CaptureActor;
	UPROPERTY() TObjectPtr<class UTextureRenderTarget2D> CaptureRT;
	// vehicle stall recovery state (goto / goto_actor in a vehicle)
	int32 StuckEpisode = 0; bool bWasStuck = false;
};
