// Standalone aim is opt-in. It never approaches or dispatches gameplay keys.
void UGameObserveSubsystem::StartStandaloneAim(APlayerController* PC)
{
 if(bGotoActive)EndGoto(PC,false);
 AimActor.Reset();AimUntil=0;
 for(const FName K:TArray<FName>(HeldKeys.Array()))SetKey(PC,K,false);
 KeyReleaseFrames.Reset();StandaloneAimLastFrame=-1;
 const TSet<FString> Allowed={TEXT("target"),TEXT("tag"),TEXT("class"),TEXT("name"),TEXT("timeout_s"),TEXT("max_frames"),TEXT("max_aim_error_degrees"),TEXT("settle_frames"),TEXT("on_failure")};
 for(const auto& Field:GoalSpec->Values)if(!Allowed.Contains(FString(*Field.Key))){FinishGoal(PC,false,TEXT("invalid_aim_spec"));return;}
 const TSharedPtr<FJsonObject>* Nested=nullptr;TSharedPtr<FJsonObject> Selector=GoalSpec;
 if(GoalSpec->HasField(TEXT("target"))){if(!GoalSpec->TryGetObjectField(TEXT("target"),Nested)){FinishGoal(PC,false,TEXT("invalid_aim_target"));return;}Selector=*Nested;}
 bool HasSelector=false;
 for(const TCHAR* Key:{TEXT("tag"),TEXT("class"),TEXT("name")})if(Selector->HasField(Key)){FString Value;if(!Selector->TryGetStringField(Key,Value)||Value.IsEmpty()){FinishGoal(PC,false,TEXT("invalid_aim_target"));return;}HasSelector=true;}
 if(!HasSelector){FinishGoal(PC,false,TEXT("invalid_aim_target"));return;}
 if(Nested)for(const auto& Field:Selector->Values)if(Field.Key!=TEXT("tag")&&Field.Key!=TEXT("class")&&Field.Key!=TEXT("name")){FinishGoal(PC,false,TEXT("invalid_aim_target"));return;}
 double Seconds=15,Frames=450,Error=8,Settle=3;
 if((GoalSpec->HasField(TEXT("timeout_s"))&&!GoalSpec->TryGetNumberField(TEXT("timeout_s"),Seconds))||!FMath::IsFinite(Seconds)||Seconds<=0||Seconds>10800){FinishGoal(PC,false,TEXT("invalid_aim_budget"));return;}
 Frames=Seconds*30;
 if((GoalSpec->HasField(TEXT("max_frames"))&&!GoalSpec->TryGetNumberField(TEXT("max_frames"),Frames))||!FMath::IsFinite(Frames)||Frames<1||Frames>324000||(GoalSpec->HasField(TEXT("max_frames"))&&Frames!=FMath::FloorToDouble(Frames))){FinishGoal(PC,false,TEXT("invalid_aim_budget"));return;}
 if((GoalSpec->HasField(TEXT("max_aim_error_degrees"))&&!GoalSpec->TryGetNumberField(TEXT("max_aim_error_degrees"),Error))||!FMath::IsFinite(Error)||Error<=0||Error>180||(GoalSpec->HasField(TEXT("settle_frames"))&&!GoalSpec->TryGetNumberField(TEXT("settle_frames"),Settle))||!FMath::IsFinite(Settle)||Settle<1||Settle>300||Settle!=FMath::FloorToDouble(Settle)){FinishGoal(PC,false,TEXT("invalid_aim_tolerance"));return;}
 GoalDeadline=Frame+FMath::Max<int64>(1,(int64)Frames);
}
void UGameObserveSubsystem::TickStandaloneAim(UWorld* World,APlayerController* PC)
{
 if(Frame>=GoalDeadline){FinishGoal(PC,false,bGoalSawTarget?TEXT("timeout"):TEXT("missing_target"));return;}
 if(!World||!PC||!PC->GetPawn()||World->IsPaused())return;
 // Allow queued raw key events from the start frame to reach native player-input state.
 if(Frame<=GoalStart)return;
 TArray<FKey> Keys;EKeys::GetAllKeys(Keys);
 for(const FKey& Key:Keys)if(!Key.IsAxis1D()&&!Key.IsAxis2D()&&!Key.IsAxis3D()&&PC->IsInputKeyDown(Key)){FinishGoal(PC,false,TEXT("held_input"));return;}
 const TSharedPtr<FJsonObject>* Nested=nullptr;TSharedPtr<FJsonObject> Selector=GoalSpec;if(GoalSpec->TryGetObjectField(TEXT("target"),Nested))Selector=*Nested;
 TArray<AActor*> Candidates;ResolveActor(World,Selector,true,&Candidates);AActor* Target=nullptr;double Best=1e300;
 for(AActor* Candidate:Candidates){if(!IsValid(Candidate)||Candidate==PC->GetPawn()||Candidate->GetWorld()!=World||Candidate->IsHidden())continue;const double Distance=FVector::DistSquared(Candidate->GetActorLocation(),PC->GetPawn()->GetActorLocation());if(Distance<Best){Best=Distance;Target=Candidate;}}
 if(!Target){GoalActor.Reset();GoalAimStableFrames=0;return;}
 if(GoalActor.Get()!=Target){GoalActor=Target;GoalAimStableFrames=0;GoalLastAimFrame=-1;}
 bGoalSawTarget=true;
 FVector Point;if(!TO_ActorBodyAimPoint(Target,Point)||Point.ContainsNaN()){FinishGoal(PC,false,TEXT("no_collision_body"));return;}
 FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);const FVector Delta=Point-Eye;
 if(Eye.ContainsNaN()||View.ContainsNaN()||Delta.IsNearlyZero()){GoalAimStableFrames=0;return;}
 const FRotator Want=Delta.Rotation();double Error=8,Settle=3;GoalSpec->TryGetNumberField(TEXT("max_aim_error_degrees"),Error);GoalSpec->TryGetNumberField(TEXT("settle_frames"),Settle);
 const bool Aligned=FMath::Abs(FMath::FindDeltaAngleDegrees(View.Yaw,Want.Yaw))<=Error&&FMath::Abs(FMath::FindDeltaAngleDegrees(View.Pitch,Want.Pitch))<=Error;
 if(StandaloneAimLastFrame!=Frame){GoalAimStableFrames=Aligned?(StandaloneAimLastFrame==Frame-1?GoalAimStableFrames+1:1):0;StandaloneAimLastFrame=Frame;}
 if(GoalAimStableFrames>=(int32)Settle){FinishGoal(PC,true,TEXT("aligned"));return;}
 // Feedback and dispatch use only the existing adaptive real MouseX/MouseY helper.
 GoalAim(PC,Point);
}
