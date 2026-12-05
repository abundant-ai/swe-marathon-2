// Generic goal interpreter. Policy, bindings, radii and budgets are trace data.
void UGameObserveSubsystem::ResetGoalHoverSeconds()
{
 if(GoalHoverWallWidget.IsValid()||GoalHoverWallStartedSeconds>=0){bGoalHoverPending=false;GoalHoverIndex=0;}
 GoalHoverWallWidget.Reset();GoalHoverWallWorld.Reset();GoalHoverWallStartedSeconds=-1;GoalHoverWallStartedFrame=-1;
}
void UGameObserveSubsystem::ResetGoalDropRetry()
{
 if(bGoalDropRetryArmed){bGoalHoverPending=false;GoalHoverIndex=0;}
 GoalDropRetrySource.Reset();GoalDropRetryDestination.Reset();GoalDropRetryWorld.Reset();GoalDropRetryTried.Reset();GoalDropRetryTooltipKey.Reset();bGoalDropRetryArmed=bGoalDropRetryAwaitingRelease=bGoalDropRetryReleased=false;GoalDropRetryOffCursorFrame=-1;
}
void UGameObserveSubsystem::TickDrag(bool Cancel)
{
 if(!bDragActive)return;
 const bool WasRetry=bGoalDropRetryArmed;if(WasRetry&&Cancel)bDragActive=false;
 if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport){bDragActive=false;auto J=MakeShared<FJsonObject>();J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("no_viewport"));WriteProbe(TEXT("drag"),J);return;}
 auto& App=FSlateApplication::Get();FVector2D Size;GEngine->GameViewport->GetViewportSize(Size);const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
 const double Alpha=FMath::Clamp((double)(Frame-DragStart)/(double)FMath::Max<int64>(1,DragEnd-DragStart),0.0,1.0);const FVector2D Point=DragFrom+(DragTo-DragFrom)*Alpha;const FVector2D Position=Origin+FVector2D(Point.X*Size.X/1280.0,Point.Y*Size.Y/720.0);const FKey Button(DragButton);const FVector2D Last=App.GetCursorPos();App.SetCursorPos(Position);
 FPointerEvent Move(0,Position,Last,Frame==DragStart?TSet<FKey>():TSet<FKey>({Button}),EKeys::Invalid,0.f,App.GetModifierKeys());App.ProcessMouseMoveEvent(Move);
 if(WasRetry&&!Cancel&&!bDragActive)return; // A nested world cleanup already released this gesture.
 const bool Start=Frame==DragStart&&!Cancel,End=Frame>=DragEnd||Cancel;bool Handled=false;
 if(Start){FPointerEvent Down(0,Position,Position,TSet<FKey>({Button}),Button,0.f,App.GetModifierKeys());Handled=App.ProcessMouseButtonDownEvent(Window.IsValid()?Window->GetNativeWindow():nullptr,Down);}
 if(End){if(bGoalDropRetryArmed)bDragActive=false;FPointerEvent Up(0,Position,Position,TSet<FKey>(),Button,0.f,App.GetModifierKeys());Handled=App.ProcessMouseButtonUpEvent(Up);bDragActive=false;StepReadyFrame=Frame;if(bGoalDropRetryAwaitingRelease&&!Cancel)bGoalDropRetryReleased=true;}
 auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("drag"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("phase"),Cancel?TEXT("cancelled"):End?TEXT("release"):Start?TEXT("press"):TEXT("move"));J->SetStringField(TEXT("button"),Button.ToString());J->SetNumberField(TEXT("frame"),(double)Frame);J->SetNumberField(TEXT("x"),Point.X);J->SetNumberField(TEXT("y"),Point.Y);J->SetBoolField(TEXT("handled"),Handled);WriteLine(ToJson(J));
}

TSharedRef<FJsonObject> UGameObserveSubsystem::NumericFields(UObject* Object) const
{
 TSharedRef<FJsonObject> Out=MakeShared<FJsonObject>();
 if(!Object)return Out;
 auto Read=[&](UObject* O,const FString& Prefix) {for(const FString& Name:ActorFields)if(FNumericProperty* P=FindFProperty<FNumericProperty>(O->GetClass(),FName(*Name))) {const void* Ptr=P->ContainerPtrToValuePtr<void>(O); Out->SetNumberField(Prefix+Name,P->IsFloatingPoint()?P->GetFloatingPointPropertyValue(Ptr):(double)P->GetSignedIntPropertyValue(Ptr));}};
 Read(Object,TEXT("")); if(AActor* A=Cast<AActor>(Object)) {TArray<UActorComponent*> Components; A->GetComponents(Components); for(UActorComponent* C:Components)if(C)Read(C,C->GetName()+TEXT("."));} return Out;
}
void UGameObserveSubsystem::GoalInput(APlayerController* PC,const FName& Key,int64 Frames)
{
 if(!PC)return;const FName Canonical(*TO_CanonicalGoalKey(Key.ToString()));const FKey Validated(Canonical);
 if(!Validated.IsValid()){TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("invalid_key"));J->SetStringField(TEXT("key"),Key.ToString());J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));FinishGoal(PC,false,TEXT("invalid_key"));return;}
 SetKey(PC,Canonical,true);KeyReleaseFrames.Add(Canonical,Frame+FMath::Max<int64>(1,Frames));

}
void UGameObserveSubsystem::GoalAim(APlayerController* PC,const FVector& Target)
{
 if(!PC)return;FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);const FRotator Control=PC->GetControlRotation(),Want=(Target-Eye).Rotation();
 // Learn actual binding scale/sign from the previous input's observed response. Camera orbit may lag,
 // so calibrate against control rotation while still aiming from the current real player view.
 if(GoalLastAimFrame>=0&&Frame>GoalLastAimFrame&&Frame-GoalLastAimFrame<=3){
  const double YawDelta=FMath::FindDeltaAngleDegrees(GoalPreviousAimRotation.Yaw,Control.Yaw),PitchDelta=FMath::FindDeltaAngleDegrees(GoalPreviousAimRotation.Pitch,Control.Pitch);
  if(FMath::Abs(GoalLastAxisX)>.001){const double Gain=YawDelta/GoalLastAxisX;if(FMath::Abs(Gain)>.0001&&FMath::Abs(Gain)<100)GoalMouseGainX=Gain;}
  if(FMath::Abs(GoalLastAxisY)>.001){const double Gain=PitchDelta/GoalLastAxisY;if(FMath::Abs(Gain)>.0001&&FMath::Abs(Gain)<100)GoalMouseGainY=Gain;}
 }
 const double DX=FMath::Clamp((double)FMath::FindDeltaAngleDegrees(View.Yaw,Want.Yaw)/GoalMouseGainX,-15.0,15.0),DY=FMath::Clamp((double)FMath::FindDeltaAngleDegrees(View.Pitch,Want.Pitch)/GoalMouseGainY,-15.0,15.0);
 FViewport* VP=GEngine&&GEngine->GameViewport?GEngine->GameViewport->Viewport:nullptr;
 PC->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::MouseX,IE_Axis,(float)DX,-1,INPUTDEVICEID_NONE,false,VP));PC->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::MouseY,IE_Axis,(float)DY,-1,INPUTDEVICEID_NONE,false,VP));
 GoalLastAimFrame=Frame;GoalPreviousAimRotation=Control;GoalLastAxisX=DX;GoalLastAxisY=DY;
 auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("key"),TEXT("MouseAxis"));J->SetStringField(TEXT("event"),TEXT("axis"));J->SetBoolField(TEXT("ok"),true);J->SetNumberField(TEXT("dx"),DX);J->SetNumberField(TEXT("dy"),DY);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));
}

void UGameObserveSubsystem::FinishGoal(APlayerController* PC,bool Ok,const FString& Reason)
{
 if(FloorGraph.IsValid()||bFloorGraphWorldLost)ResetFloorGraph(PC);
 if(bGotoActive)EndGoto(PC,false);
 for(const FName K:TArray<FName>(HeldKeys.Array()))SetKey(PC,K,false); KeyReleaseFrames.Reset();
 TSharedRef<FJsonObject> J=MakeShared<FJsonObject>(); J->SetStringField(TEXT("t"),TEXT("goal_result")); J->SetStringField(TEXT("src"),TEXT("bot")); J->SetStringField(TEXT("goal"),GoalKind); J->SetStringField(TEXT("name"),GoalName); J->SetStringField(TEXT("outcome"),Ok?TEXT("passed"):TEXT("failed")); J->SetBoolField(TEXT("ok"),Ok); J->SetStringField(TEXT("reason"),Reason); J->SetNumberField(TEXT("frame"),(double)Frame); J->SetNumberField(TEXT("start_frame"),(double)GoalStart); J->SetNumberField(TEXT("ms"),SimTime*1000); WriteLine(ToJson(J));
 ResetGoalHoverSeconds();ResetGoalDropRetry();GoalLOSHeldTarget.Reset();GoalFightAttackReleaseFrame=-1;GoalCombatAimNextFrame=GoalCombatAimPressFrame=-1;bGoalCombatAimRepressPending=false;bGoalActive=false; GoalActor.Reset(); GoalUIClickWidget.Reset();GoalUIClickReadyFrame=-1;StepReadyFrame=Frame;
 // A handler is ordinary trace code, so it cannot manufacture audit evidence.
 if(!Ok&&GoalSpec.IsValid()) {const TArray<TSharedPtr<FJsonValue>>* Handler=nullptr; if(GoalSpec->TryGetArrayField(TEXT("on_failure"),Handler)){int32 At=TraceIdx; for(auto& V:*Handler)if(V->Type==EJson::Object)Trace.Insert(TO_CloneJson(V->AsObject()),At++);}}
}
void UGameObserveSubsystem::TickGoal(UWorld* World,APlayerController* PC)
{
 if(!bGoalActive||!GoalSpec.IsValid())return;
 if(GoalSpec->HasField(TEXT("button_region"))&&GoalKind!=TEXT("ui")){FinishGoal(PC,false,TEXT("invalid_button_region"));return;}
 bool FloorMode=false;
 if(GoalSpec->HasField(TEXT("floor_graph"))){const auto Flag=GoalSpec->TryGetField(TEXT("floor_graph"));if(GoalKind!=TEXT("reach")||!Flag.IsValid()||Flag->Type!=EJson::Boolean){FinishGoal(PC,false,TEXT("invalid_floor_graph"));return;}FloorMode=Flag->AsBool();}
 if(FloorMode){
  if(bFloorGraphWorldLost){FinishGoal(PC,false,TEXT("floor_graph_world_changed"));return;}
  if(GoalSpec->HasField(TEXT("radius"))){const auto V=GoalSpec->TryGetField(TEXT("radius"));if(!V.IsValid()||V->Type!=EJson::Number||!FMath::IsFinite(V->AsNumber())||V->AsNumber()<=0){FinishGoal(PC,false,TEXT("invalid_floor_graph"));return;}}
  for(const TCHAR* Name:{TEXT("jump_key"),TEXT("sprint_key")})if(GoalSpec->HasField(Name)){const auto V=GoalSpec->TryGetField(Name);if(!V.IsValid()||V->Type!=EJson::String||V->AsString().IsEmpty()||!FKey(FName(*TO_CanonicalGoalKey(V->AsString()))).IsValid()){FinishGoal(PC,false,TEXT("invalid_floor_graph_key"));return;}}
 }
 if(GoalSpec->HasField(TEXT("focus_only"))&&GoalKind!=TEXT("ui")){FinishGoal(PC,false,TEXT("invalid_editable_focus"));return;}
 if(GoalKind!=TEXT("fight"))for(const TCHAR* Name:{TEXT("prefer_visible"),TEXT("require_line_of_sight"),TEXT("vertical_tolerance"),TEXT("aim_key"),TEXT("aim_state_key")})if(GoalSpec->HasField(Name)){FinishGoal(PC,false,TEXT("fight_option_requires_fight"));return;}
 if(GoalSpec->HasField(TEXT("row_visible_point"))&&GoalKind!=TEXT("ui")){FinishGoal(PC,false,TEXT("invalid_row_visible_point"));return;}
 if(GoalKind==TEXT("aim")){TickStandaloneAim(World,PC);return;}
 FTO_FightSpatialOptions FightOptions;
 if(GoalKind==TEXT("fight")){FString Invalid;if(!TO_ReadFightSpatial(GoalSpec,FightOptions,Invalid)){FinishGoal(PC,false,Invalid);return;}if(!FightOptions.AimKey.IsEmpty()&&!FKey(*TO_CanonicalGoalKey(FightOptions.AimKey)).IsValid()){FinishGoal(PC,false,TEXT("invalid_fight_aim"));return;}}
 auto ReleaseFightAttack=[&](){FString Attack;if(GoalSpec->TryGetStringField(TEXT("attack_key"),Attack)){const FName Key(*TO_CanonicalGoalKey(Attack));if(GoalFightAttackReleaseFrame!=Frame){if(!HeldKeys.Contains(Key)&&PC&&PC->IsInputKeyDown(FKey(Key)))HeldKeys.Add(Key);if(HeldKeys.Contains(Key)){SetKey(PC,Key,false);GoalFightAttackReleaseFrame=Frame;}}KeyReleaseFrames.Remove(Key);}GoalLOSHeldTarget.Reset();};
 bool EligibleGeometry=false;
 if((GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue"))&&GoalSpec->HasField(TEXT("geometry_budget"))){const auto Mode=GoalSpec->TryGetField(TEXT("geometry_budget"));if(!Mode.IsValid()||Mode->Type!=EJson::String||(Mode->AsString()!=TEXT("legacy")&&Mode->AsString()!=TEXT("eligible"))){FinishGoal(PC,false,TEXT("invalid_geometry_budget"));return;}EligibleGeometry=Mode->AsString()==TEXT("eligible");}
 bool ScrollAnchor=false;FString ScrollAnchorText;
 if((GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue"))&&GoalSpec->HasField(TEXT("scroll_anchor_text"))){const auto Anchor=GoalSpec->TryGetField(TEXT("scroll_anchor_text"));if(!Anchor.IsValid()||Anchor->Type!=EJson::String||Anchor->AsString().IsEmpty()){FinishGoal(PC,false,TEXT("invalid_scroll_anchor_text"));return;}ScrollAnchor=true;ScrollAnchorText=Anchor->AsString();EligibleGeometry=true;}
 bool RowGeometry=false;if(GoalSpec->TryGetBoolField(TEXT("within_row"),RowGeometry)&&RowGeometry)EligibleGeometry=true;
 // Explicit editable row focus; character input is a separate native trace operation.
 bool FocusOnly=false;
 if(GoalSpec->HasField(TEXT("focus_only"))){
  const auto Option=GoalSpec->TryGetField(TEXT("focus_only"));FString Role;
  bool Valid=GoalKind==TEXT("ui")&&Option.IsValid()&&Option->Type==EJson::Boolean&&Option->AsBool()&&RowGeometry&&GoalSpec->TryGetStringField(TEXT("role"),Role)&&Role==TEXT("editable");
  for(const TCHAR* Conflict:{TEXT("while"),TEXT("until"),TEXT("verify"),TEXT("button_region"),TEXT("item_text"),TEXT("item_tooltip"),TEXT("drag_to_text"),TEXT("drop_retry_candidates"),TEXT("key"),TEXT("fallback_keys"),TEXT("scroll"),TEXT("scroll_anchor_text")})if(GoalSpec->HasField(Conflict))Valid=false;
  if(GoalSpec->HasField(TEXT("mouse_route"))&&(!GoalSpec->HasTypedField<EJson::String>(TEXT("mouse_route"))||GoalSpec->GetStringField(TEXT("mouse_route"))!=TEXT("slate")))Valid=false;
  if(!Valid){FinishGoal(PC,false,TEXT("invalid_editable_focus"));return;}FocusOnly=true;
 }
 bool RowVisiblePoint=false;
 if(GoalSpec->HasField(TEXT("row_visible_point"))){
  const auto Option=GoalSpec->TryGetField(TEXT("row_visible_point"));
  if(!Option.IsValid()||Option->Type!=EJson::Boolean||!GoalSpec->HasTypedField<EJson::Boolean>(TEXT("within_row"))||!GoalSpec->GetBoolField(TEXT("within_row"))){FinishGoal(PC,false,TEXT("invalid_row_visible_point"));return;}
  RowVisiblePoint=Option->AsBool();
 }
 const TSharedPtr<FJsonObject>* Until=nullptr;
 if(!GoalSpec->TryGetObjectField(TEXT("until"),Until))GoalSpec->TryGetObjectField(TEXT("verify"),Until);
 // Optional normalized screen-button region. All policy/layout stays in public trace data.
 bool ButtonRegion=false;double RegionX0=0,RegionY0=0,RegionX1=0,RegionY1=0;
 if(GoalSpec->HasField(TEXT("button_region"))){
  const TArray<TSharedPtr<FJsonValue>>* Region=nullptr;
  bool Valid=GoalKind==TEXT("ui")&&Until&&!GoalSpec->HasField(TEXT("while"))&&GoalSpec->TryGetArrayField(TEXT("button_region"),Region)&&Region&&Region->Num()==4;
  if(Valid)for(const auto& V:*Region)if(!V.IsValid()||V->Type!=EJson::Number||!FMath::IsFinite(V->AsNumber())||V->AsNumber()<0||V->AsNumber()>1){Valid=false;break;}
  for(const TCHAR* Conflicting:{TEXT("text"),TEXT("alternatives"),TEXT("item_text"),TEXT("item_tooltip"),TEXT("within_row"),TEXT("row_mode"),TEXT("role"),TEXT("index"),TEXT("drag_to_text"),TEXT("drop_index"),TEXT("drag_frames"),TEXT("drop_retry_candidates"),TEXT("hover_seconds"),TEXT("hover_frames"),TEXT("key"),TEXT("fallback_keys"),TEXT("fallback_after_frames"),TEXT("slate"),TEXT("scroll"),TEXT("scroll_at"),TEXT("scroll_anchor_text")})if(GoalSpec->HasField(Conflicting))Valid=false;
  if(GoalSpec->HasField(TEXT("space"))&&(!GoalSpec->HasTypedField<EJson::String>(TEXT("space"))||GoalSpec->GetStringField(TEXT("space"))!=TEXT("screen")))Valid=false;
  if(!Valid){FinishGoal(PC,false,TEXT("invalid_button_region"));return;}
  RegionX0=(*Region)[0]->AsNumber();RegionY0=(*Region)[1]->AsNumber();RegionX1=(*Region)[2]->AsNumber();RegionY1=(*Region)[3]->AsNumber();
  if(RegionX0>=RegionX1||RegionY0>=RegionY1){FinishGoal(PC,false,TEXT("invalid_button_region"));return;}
  ButtonRegion=true;EligibleGeometry=true;
 }

 bool DropRetry=false;
 if((GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue"))&&GoalSpec->HasField(TEXT("drop_retry_candidates"))){const auto Option=GoalSpec->TryGetField(TEXT("drop_retry_candidates"));if(!Option.IsValid()||Option->Type!=EJson::Boolean){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}DropRetry=Option->AsBool();}
 if(DropRetry){
  FString SourceText;if(!GoalSpec->TryGetStringField(TEXT("item_text"),SourceText))GoalSpec->TryGetStringField(TEXT("item_tooltip"),SourceText);
  if(GoalSpec->HasField(TEXT("button"))){const auto ButtonOption=GoalSpec->TryGetField(TEXT("button"));if(!ButtonOption.IsValid()||ButtonOption->Type!=EJson::String){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}const FString ButtonName=ButtonOption->AsString();const FKey Key=ButtonName.IsEmpty()||ButtonName==TEXT("left")?EKeys::LeftMouseButton:ButtonName==TEXT("right")?EKeys::RightMouseButton:ButtonName==TEXT("middle")?EKeys::MiddleMouseButton:FKey(*ButtonName);if(!Key.IsValid()){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}}
  const auto RowOption=GoalSpec->TryGetField(TEXT("within_row"));
  if(!Until||GoalSpec->HasField(TEXT("while"))||SourceText.IsEmpty()||!GoalSpec->HasTypedField<EJson::String>(TEXT("drag_to_text"))||GoalSpec->HasField(TEXT("drop_index"))||(RowOption.IsValid()&&(RowOption->Type!=EJson::Boolean||RowOption->AsBool()))){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}
 }
 if(DropRetry)for(const TCHAR* Name:{TEXT("hover_frames"),TEXT("drag_frames"),TEXT("cadence_frames")})if(GoalSpec->HasField(Name)){const auto Value=GoalSpec->TryGetField(Name);if(!Value.IsValid()||Value->Type!=EJson::Number||!FMath::IsFinite(Value->AsNumber())||Value->AsNumber()<1){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}}
 if(DropRetry)EligibleGeometry=true;
 auto DeferUnavailableText=[&](){if(GoalHoverWallStartedSeconds>=0)ResetGoalHoverSeconds();if(Frame>=GoalDeadline)FinishGoal(PC,false,TEXT("observer_text_unavailable"));else GoalNextInput=Frame+1;};
 bool HoverWall=(GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue"))&&GoalSpec->HasField(TEXT("hover_seconds"));double HoverSeconds=0;
 if(HoverWall){FString SourceText;const auto Value=GoalSpec->TryGetField(TEXT("hover_seconds"));if(!GoalSpec->TryGetStringField(TEXT("item_text"),SourceText))GoalSpec->TryGetStringField(TEXT("item_tooltip"),SourceText);
  if(!Value.IsValid()||Value->Type!=EJson::Number||!FMath::IsFinite(Value->AsNumber())||Value->AsNumber()<=0||Value->AsNumber()>30||SourceText.IsEmpty()){FinishGoal(PC,false,TEXT("invalid_hover_seconds"));return;}HoverSeconds=Value->AsNumber();}
 if(HoverWall)EligibleGeometry=true;
 bool LabelledIcon=false;
 if(GoalSpec->HasField(TEXT("labelled_icon"))){
  if(!GoalSpec->HasTypedField<EJson::Boolean>(TEXT("labelled_icon"))||!GoalSpec->TryGetBoolField(TEXT("labelled_icon"),LabelledIcon)){FinishGoal(PC,false,TEXT("invalid_labelled_icon"));return;}
  if(LabelledIcon){
   bool Valid=GoalKind==TEXT("ui")&&Until&&!GoalSpec->HasField(TEXT("while"));
   FString IconText;bool HasPattern=GoalSpec->HasTypedField<EJson::String>(TEXT("text"))&&GoalSpec->TryGetStringField(TEXT("text"),IconText)&&!IconText.IsEmpty();if(GoalSpec->HasField(TEXT("text"))&&!HasPattern)Valid=false;
   const TArray<TSharedPtr<FJsonValue>>* IconAlternatives=nullptr;
   if(GoalSpec->HasField(TEXT("alternatives"))){
    if(!GoalSpec->TryGetArrayField(TEXT("alternatives"),IconAlternatives))Valid=false;
    else for(const auto& Value:*IconAlternatives){if(!Value.IsValid()||Value->Type!=EJson::String||Value->AsString().IsEmpty())Valid=false;else HasPattern=true;}
   }
   for(const TCHAR* Conflicting:{TEXT("button_region"),TEXT("item_text"),TEXT("item_tooltip"),TEXT("within_row"),TEXT("row_mode"),TEXT("role"),TEXT("focus_only"),TEXT("row_visible_point"),TEXT("index"),TEXT("drag_to_text"),TEXT("drop_retry_candidates"),TEXT("hover_seconds"),TEXT("hover_frames"),TEXT("drop_index"),TEXT("drag_frames"),TEXT("key"),TEXT("fallback_keys"),TEXT("scroll"),TEXT("scroll_at"),TEXT("scroll_anchor_text")})if(GoalSpec->HasField(Conflicting))Valid=false;
   FString IconSpace;if(GoalSpec->HasField(TEXT("space"))&&(!GoalSpec->HasTypedField<EJson::String>(TEXT("space"))||!GoalSpec->TryGetStringField(TEXT("space"),IconSpace)||(IconSpace!=TEXT("screen")&&IconSpace!=TEXT("world")&&IconSpace!=TEXT("any"))))Valid=false;
   if(GoalSpec->HasField(TEXT("button"))){FString Name;Valid=Valid&&GoalSpec->HasTypedField<EJson::String>(TEXT("button"))&&GoalSpec->TryGetStringField(TEXT("button"),Name);if(Valid){const FKey Key=Name.IsEmpty()||Name==TEXT("left")?EKeys::LeftMouseButton:Name==TEXT("right")?EKeys::RightMouseButton:Name==TEXT("middle")?EKeys::MiddleMouseButton:FKey(*Name);Valid=Key.IsValid()&&Key.IsMouseButton();}}
   if(GoalSpec->HasField(TEXT("mouse_route"))){FString Route;Valid=Valid&&GoalSpec->HasTypedField<EJson::String>(TEXT("mouse_route"))&&GoalSpec->TryGetStringField(TEXT("mouse_route"),Route)&&(Route==TEXT("slate")||Route==TEXT("player")||Route==TEXT("auto"));}
   if(IconSpace==TEXT("world")){FString Route;Valid=Valid&&GoalSpec->TryGetStringField(TEXT("mouse_route"),Route)&&Route==TEXT("player");}
   if(!Valid||!HasPattern){FinishGoal(PC,false,TEXT("invalid_labelled_icon"));return;}
   EligibleGeometry=true;
  }
 }
 const bool EligibleGoalCondition=EligibleGeometry&&(GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue"));
 if(Until){bool Available=true;const bool Value=EligibleGoalCondition?CheckWaitConditionEligible(World,*Until,Available):CheckWaitCondition(World,*Until);if(!Available){DeferUnavailableText();return;}if(Value){FinishGoal(PC,true,TEXT("condition"));return;}}
 const TSharedPtr<FJsonObject>* While=nullptr;
 if(GoalSpec->TryGetObjectField(TEXT("while"),While)){bool Available=true;const bool Value=EligibleGoalCondition?CheckWaitConditionEligible(World,*While,Available):CheckWaitCondition(World,*While);if(!Available){DeferUnavailableText();return;}if(!Value){FinishGoal(PC,true,TEXT("while_ended"));return;}}
 if(Frame>=GoalDeadline){if(DropRetry||HoverWall){TArray<TPair<FString,FString>> DeadlineTexts;if(!TO_VisibleGoalTextsEligibleChecked(World,DeadlineTexts)){DeferUnavailableText();return;}}bool Required=false;GoalSpec->TryGetBoolField(TEXT("required_target"),Required);if(Required&&!bGoalSawTarget&&World&&PC&&PC->GetPawn()&&(GoalSpec->HasField(TEXT("target"))||GoalSpec->HasField(TEXT("tag")))){FinishGoal(PC,false,TEXT("required_tag_missing"));return;}const bool Survived=GoalKind==TEXT("survive")&&!Until&&World&&PC&&IsValid(PC->GetPawn())&&!World->IsPaused()&&!PC->GetPawn()->IsHidden()&&!TO_IsPhys(PC->GetPawn());FinishGoal(PC,Survived,Survived?TEXT("duration_elapsed"):TEXT("timeout"));return;}
 if(!World||!PC)return;
 APawn* Me=PC->GetPawn();
 if(FightOptions.RequireLOS){AActor* HeldTarget=GoalLOSHeldTarget.Get();if(!HeldTarget||!TO_FightCameraClear(World,PC,HeldTarget,TO_FightDesiredAim(HeldTarget,GoalSpec)))ReleaseFightAttack();}
 // Genuine engine feedback is progress even while the pawn remains in melee range.
 bool AttackHit=false;
 if(GoalDamageCursor>GoalEvents.Num())GoalDamageCursor=0;
 for(int64 EventIndex=GoalDamageCursor;EventIndex<GoalEvents.Num();++EventIndex) {
  const auto& Event=GoalEvents[EventIndex];
  double EventFrame=0;Event->TryGetNumberField(TEXT("frame"),EventFrame);
  if(EventFrame<GoalStart||EventFrame>Frame)continue;
  FString EventName;Event->TryGetStringField(TEXT("name"),EventName);
  bool Probe=false;Event->TryGetBoolField(TEXT("probe"),Probe);
  if(Probe)continue;
  if(EventName==TEXT("destroy"))GoalLastProgress=Frame;
  bool PlayerDamage=false;Event->TryGetBoolField(TEXT("by_player"),PlayerDamage);
  if(EventName!=TEXT("damage")||!PlayerDamage)continue;
  GoalLastProgress=Frame;
  FString Victim;Event->TryGetStringField(TEXT("victim"),Victim);
  if(GoalLastAttackFrame>=GoalStart&&EventFrame>=GoalLastAttackFrame&&Victim==GoalLastAttackActor)AttackHit=true;
 }
 GoalDamageCursor=GoalEvents.Num();
 if(AttackHit) {
  // A successful attack proves this distance is usable; do not assume every swing has a fixed range.
  GoalLearnedRange=FMath::Max(1.0,GoalLastAttackDistance);
  GoalLastAttackFrame=-1;
 }
 if(Me){bool Changed=FVector::DistSquared(GoalLastPosition,Me->GetActorLocation())>10000; for(auto& KV:Numbers)if(!GoalLastNumbers.Contains(KV.Key)||GoalLastNumbers.FindRef(KV.Key)!=KV.Value)Changed=true; if(Changed){GoalLastProgress=Frame;GoalLastPosition=Me->GetActorLocation();GoalLastNumbers=Numbers;}}
 double Watchdog=0; GoalSpec->TryGetNumberField(TEXT("watchdog_s"),Watchdog);
 if(Watchdog>0&&Frame-GoalLastProgress>Watchdog*30){FinishGoal(PC,false,TEXT("stuck"));return;}
 const TSharedPtr<FJsonObject>* On=nullptr;
 if(GoalSpec->TryGetObjectField(TEXT("handlers"),On))for(auto& KV:(*On)->Values)if(KV.Value->Type==EJson::Object){auto H=KV.Value->AsObject(); const TSharedPtr<FJsonObject>* When=nullptr; if(H->TryGetObjectField(TEXT("when"),When)&&CheckWaitCondition(World,*When)){ const TArray<TSharedPtr<FJsonValue>>* Steps=nullptr; if(H->TryGetArrayField(TEXT("steps"),Steps)){int32 At=TraceIdx;for(auto& V:*Steps)if(V->Type==EJson::Object)Trace.Insert(TO_CloneJson(V->AsObject()),At++);} FinishGoal(PC,false,FString(*KV.Key));return;}}
 if(FloorMode){TickFloorGraph(World,PC);return;}
 if(GoalKind==TEXT("ui")||GoalKind==TEXT("dialogue")) {
  if(!Until&&!While&&!FocusOnly){FinishGoal(PC,false,TEXT("missing_verification"));return;}
  if(Frame<GoalNextInput)return;
  double Cadence=15;GoalSpec->TryGetNumberField(TEXT("cadence_frames"),Cadence);Cadence=FMath::Max(1.0,Cadence);if(DropRetry)Cadence=FMath::Min(Cadence,(double)FMath::Max<int64>(1,GoalDeadline-Frame));GoalNextInput=Frame+(int64)Cadence;
  const int64 Attempt=(Frame-GoalStart)/(int64)Cadence;
  FString Text;GoalSpec->TryGetStringField(TEXT("text"),Text);const TArray<TSharedPtr<FJsonValue>>* Alternatives=nullptr;GoalSpec->TryGetArrayField(TEXT("alternatives"),Alternatives);
  TArray<FString> Patterns;if(!Text.IsEmpty())Patterns.Add(Text);if(Alternatives)for(auto& V:*Alternatives)Patterns.Add(V->AsString());
  FString Button;GoalSpec->TryGetStringField(TEXT("button"),Button);
  const FKey ButtonKey=Button==TEXT("right")?EKeys::RightMouseButton:Button==TEXT("middle")?EKeys::MiddleMouseButton:Button.IsEmpty()||Button==TEXT("left")?EKeys::LeftMouseButton:FKey(*Button);
  double Nth=0,FallbackAfter=0;GoalSpec->TryGetNumberField(TEXT("index"),Nth);GoalSpec->TryGetNumberField(TEXT("fallback_after_frames"),FallbackAfter);
  const bool PreferFallback=FallbackAfter>0&&Frame-GoalStart>=FallbackAfter;
  TArray<FTO_WidgetGeometry> UIGeometry;
  if(EligibleGeometry){FString GeometryFailure;if(!TO_CollectWidgetGeometryEligible(World,PC,UIGeometry,false,&GeometryFailure)){FinishGoal(PC,false,GeometryFailure);return;}}
  else TO_CollectWidgetGeometry(World,PC,UIGeometry);
  FString UISpace;GoalSpec->TryGetStringField(TEXT("space"),UISpace);
  auto SpaceMatches=[&](const FTO_WidgetGeometry& Item){return UISpace.IsEmpty()||UISpace==TEXT("any")||UISpace==Item.Space;};
  if(LabelledIcon){
   if(!GEngine||!GEngine->GameViewport||!FSlateApplication::IsInitialized())return;
   FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);if(ViewSize.X<=0||ViewSize.Y<=0)return;
   const FTO_WidgetGeometry* Label=nullptr;FString MatchedPattern;TSet<UWidget*> Labels;
   for(const auto& Item:UIGeometry){
    if(!IsValid(Item.Widget)||Item.Widget->GetWorld()!=World||(Item.Kind!=TEXT("text")&&Item.Kind!=TEXT("rich_text"))||Item.Text.IsEmpty()||Labels.Contains(Item.Widget)||!SpaceMatches(Item)||!TO_UIRowFullyVisible(Item,ViewSize)||!TO_UIEffectivelyEnabled(Item.Widget))continue;
    bool Matches=false;FString PatternHit;
    for(const auto& Pattern:Patterns){FRegexMatcher Match(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),Item.Text);if(Match.FindNext()){Matches=true;PatternHit=Pattern;break;}}
    if(!Matches)continue;Labels.Add(Item.Widget);Label=&Item;MatchedPattern=PatternHit;
   }
   if(Labels.Num()>1){FinishGoal(PC,false,TEXT("ambiguous_icon_label"));return;}
   if(!Label)return; // Wait only within the normal goal deadline for the public label.
   // The nearest owning UUserWidget/WidgetTree is the semantic icon scope. Never climb to a
   // larger desktop/list scope or infer a relationship from distance, private names or indices.
   auto IconOwner=[](UWidget* Widget)->UUserWidget*{UObject* Owner=Widget?Widget->GetOuter():nullptr;for(int32 Depth=0;Owner&&Depth<64;++Depth,Owner=Owner->GetOuter())if(UUserWidget* User=Cast<UUserWidget>(Owner))return User;return nullptr;};
   UUserWidget* Scope=IconOwner(Label->Widget);
   if(!IsValid(Scope)||Scope->GetWorld()!=World||!Scope->WidgetTree||!TO_UIEffectivelyVisible(Scope)||!TO_UIEffectivelyEnabled(Scope)||!TO_WorldInputContains(Scope->GetCachedWidget(),Label->Widget->GetCachedWidget())){FinishGoal(PC,false,TEXT("icon_scope_unavailable"));return;}
   TArray<const FTO_WidgetGeometry*> Controls;TSet<UWidget*> Seen;
   for(const auto& Item:UIGeometry){
    UWidget* Widget=Item.Widget;
    if(!IsValid(Widget)||Widget->GetWorld()!=World||!Widget->IsA<UButton>()||Item.Kind!=TEXT("button")||Seen.Contains(Widget)||Item.Space!=Label->Space)continue;
    Seen.Add(Widget);if(!TO_UIRowFullyVisible(Item,ViewSize)||!TO_UIRowInteractive(Item)||!TO_WorldInputContains(Scope->GetCachedWidget(),Widget->GetCachedWidget()))continue;Controls.Add(&Item);
   }
   if(Controls.Num()!=1){FinishGoal(PC,false,Controls.Num()>1?TEXT("ambiguous_icon_control"):TEXT("icon_control_unavailable"));return;}
   const FTO_WidgetGeometry& Target=*Controls[0];
   if(Target.Space==TEXT("screen")){
    const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
    if(!TO_UIHoverSourceAt(Target.Widget,Origin+Target.Center))return;
   }else if(Target.Space==TEXT("world")){
    FString Route;if(!GoalSpec->TryGetStringField(TEXT("mouse_route"),Route)||Route!=TEXT("player")){FinishGoal(PC,false,TEXT("invalid_icon_world_route"));return;}
    UWidgetComponent* Component=TO_WorldInputComponentForWidget(World,Target.Widget);if(!Component)return;
    if(!TO_WorldInputHasPlayerRoute(World,PC,Component,Target.Widget)){TO_UIMoveAtViewport(Target.Center);GoalNextInput=Frame+2;return;}
   }else{FinishGoal(PC,false,TEXT("icon_space_unavailable"));return;}
   if(!GetGameInstance()||GetGameInstance()->GetWorld()!=World||!IsValid(Target.Widget)||!IsValid(Label->Widget)||!TO_WorldInputContains(Scope->GetCachedWidget(),Target.Widget->GetCachedWidget())||!TO_WorldInputContains(Scope->GetCachedWidget(),Label->Widget->GetCachedWidget()))return;
   const FString ScopePath=Scope->GetPathName(),WidgetPath=Target.Widget->GetPathName(),Hit=Label->Text,Space=Target.Space;const FVector2D Position=Target.Center;
   FString MouseRoute;if(!DispatchGoalUIClick(PC,Target.Widget,Position,ButtonKey,MouseRoute))return;
   auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("labelled_icon_click"));J->SetStringField(TEXT("pattern"),MatchedPattern);J->SetStringField(TEXT("hit"),Hit);J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetStringField(TEXT("scope_path"),ScopePath);J->SetStringField(TEXT("widget_path"),WidgetPath);J->SetStringField(TEXT("space"),Space);J->SetStringField(TEXT("button"),ButtonKey.ToString());J->SetBoolField(TEXT("ok"),true);J->SetNumberField(TEXT("x"),Position.X);J->SetNumberField(TEXT("y"),Position.Y);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
  }
  if(ButtonRegion){
   if(!GEngine||!GEngine->GameViewport||!FSlateApplication::IsInitialized())return;
   FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);if(ViewSize.X<=0||ViewSize.Y<=0)return;
   TArray<const FTO_WidgetGeometry*> Candidates;TSet<UWidget*> Seen;
   for(const auto& Item:UIGeometry){
    UWidget* Widget=Item.Widget;
    if(!IsValid(Widget)||Widget->GetWorld()!=World||!Widget->IsA<UButton>()||Item.Kind!=TEXT("button")||Item.Space!=TEXT("screen")||Seen.Contains(Widget))continue;
    Seen.Add(Widget);
    if(!TO_UIControlContained(Widget)||!TO_UIRowInteractive(Item))continue;
    const auto ViewWindow=GEngine->GameViewport->GetWindow();const FVector2D ViewOrigin=ViewWindow.IsValid()?ViewWindow->GetPositionInScreen():FVector2D::ZeroVector;
    if(!TO_UIHoverSourceAt(Widget,ViewOrigin+Item.Center))continue;
    const double NX=Item.Center.X/ViewSize.X,NY=Item.Center.Y/ViewSize.Y;
    if(NX>=RegionX0&&NX<=RegionX1&&NY>=RegionY0&&NY<=RegionY1)Candidates.Add(&Item);
   }
   if(Candidates.Num()>1){FinishGoal(PC,false,TEXT("ambiguous_button_region"));return;}
   if(Candidates.Num()==0)return; // Retry boundedly; no guessed control or fallback input.
   const FTO_WidgetGeometry& Target=*Candidates[0];
   const auto Window=GEngine->GameViewport->GetWindow();const FVector2D Origin=Window.IsValid()?Window->GetPositionInScreen():FVector2D::ZeroVector;
   if(!TO_UIControlContained(Target.Widget)||!TO_UIHoverSourceAt(Target.Widget,Origin+Target.Center))return;
   if(!GetGameInstance()||GetGameInstance()->GetWorld()!=World)return;
   // Copy diagnostics before dispatch: the genuine click may synchronously remove this widget.
   const FString WidgetPath=Target.Widget->GetPathName();const FVector2D Position=Target.Center;
   FString MouseRoute;if(!DispatchGoalUIClick(PC,Target.Widget,Position,ButtonKey,MouseRoute))return;
   auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("button_region_click"));J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetStringField(TEXT("widget_path"),WidgetPath);J->SetStringField(TEXT("button"),ButtonKey.ToString());J->SetStringField(TEXT("space"),TEXT("screen"));J->SetBoolField(TEXT("ok"),true);J->SetNumberField(TEXT("x"),Position.X);J->SetNumberField(TEXT("y"),Position.Y);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
  }
  bool WithinRow=false;
  if(GoalSpec->HasField(TEXT("within_row"))&&!GoalSpec->TryGetBoolField(TEXT("within_row"),WithinRow)){FinishGoal(PC,false,TEXT("invalid_ui_row"));return;}
  if(DropRetry&&WithinRow){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}
  if(WithinRow){
   FString Role;if(!GoalSpec->TryGetStringField(TEXT("role"),Role)||(Role!=TEXT("checkbox")&&Role!=TEXT("button")&&!(FocusOnly&&Role==TEXT("editable")))||Patterns.Num()==0){FinishGoal(PC,false,TEXT("invalid_ui_row"));return;}
   FString RowMode=TEXT("structural");if((GoalSpec->HasField(TEXT("row_mode"))&&!GoalSpec->TryGetStringField(TEXT("row_mode"),RowMode))||(RowMode!=TEXT("structural")&&RowMode!=TEXT("visual_band"))){FinishGoal(PC,false,TEXT("invalid_ui_row"));return;}
   FTO_UIRowMatch Row;
   if(!TO_ResolveUIRow(World,PC,Patterns,Role,UISpace,RowMode,Row,RowVisiblePoint)){
    if(Row.Reason!=TEXT("row_label_not_found")){FinishGoal(PC,false,Row.Reason);return;}
    return;
   }
   const FVector2D RowClickPosition=RowVisiblePoint?Row.ClickPosition:Row.Control.Center;
   if(FocusOnly){
    UWidget* Control=Row.Control.Widget;
    if(!TO_UIControlContained(Control)||Row.Control.ReadOnly){FinishGoal(PC,false,TEXT("row_control_unavailable"));return;}
    const FString WidgetPath=Control->GetPathName(),LabelText=Row.Label.Text;
    const FVector2D Position=RowClickPosition;const TWeakObjectPtr<UWidget> WeakControl=Control;const TWeakObjectPtr<UWorld> WeakWorld=World;
    FString MouseRoute;if(!DispatchGoalUIClick(PC,Control,Position,ButtonKey,MouseRoute))return;
    auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("editable_focus_click"));J->SetStringField(TEXT("hit"),LabelText);J->SetStringField(TEXT("widget_path"),WidgetPath);J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetStringField(TEXT("button"),ButtonKey.ToString());J->SetBoolField(TEXT("ok"),true);J->SetNumberField(TEXT("x"),Position.X);J->SetNumberField(TEXT("y"),Position.Y);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));
    if(bGoalActive&&WeakWorld.Get()==World&&WeakControl.IsValid()&&WeakControl->GetWorld()==World&&TO_UIEditableHasFocus(WeakControl.Get()))FinishGoal(PC,true,TEXT("editable_focused"));return;
   }
   FString MouseRoute;if(!DispatchGoalUIClick(PC,Row.Control.Widget,RowClickPosition,ButtonKey,MouseRoute))return;
   TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("row_click"));J->SetStringField(TEXT("hit"),Row.Label.Text);J->SetStringField(TEXT("role"),Role);J->SetStringField(TEXT("row_mode"),RowMode);J->SetStringField(TEXT("row_path"),Row.Scope->GetPathName());J->SetStringField(TEXT("widget_path"),Row.Control.Widget->GetPathName());J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetNumberField(TEXT("x"),RowClickPosition.X);J->SetNumberField(TEXT("y"),RowClickPosition.Y);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
  }
  FString ItemText;if(!GoalSpec->TryGetStringField(TEXT("item_text"),ItemText))GoalSpec->TryGetStringField(TEXT("item_tooltip"),ItemText);
  if(DropRetry&&(!Until||ItemText.IsEmpty()||!GoalSpec->HasTypedField<EJson::String>(TEXT("drag_to_text"))||GoalSpec->HasField(TEXT("drop_index")))){FinishGoal(PC,false,TEXT("invalid_drop_retry"));return;}

  if(!ItemText.IsEmpty()&&!PreferFallback){
   if(!FSlateApplication::IsInitialized()||!GEngine||!GEngine->GameViewport)return;
   FSlateApplication& App=FSlateApplication::Get();FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);TSharedPtr<SWindow> Win=GEngine->GameViewport->GetWindow();const FVector2D WindowOrigin=Win.IsValid()?Win->GetPositionInScreen():FVector2D::ZeroVector;
   auto MoveCursor=[&](const FVector2D& ViewPosition){const FVector2D Last=App.GetCursorPos(),Position=WindowOrigin+ViewPosition;App.SetCursorPos(Position);FPointerEvent Move(0,Position,Last,TSet<FKey>(),EKeys::Invalid,0.f,App.GetModifierKeys());App.ProcessMouseMoveEvent(Move);};
   TArray<TPair<FString,FString>> RetryTextSnapshot;if((DropRetry||HoverWall)&&!TO_VisibleGoalTextsEligibleChecked(World,RetryTextSnapshot)){DeferUnavailableText();return;}
   auto VisibleTextWidgets=[&](){if(DropRetry||HoverWall)return RetryTextSnapshot;TArray<TPair<FString,FString>> Result;if(EligibleGeometry)TO_VisibleGoalTextsEligible(World,Result);else TO_VisibleGoalTexts(World,Result);return Result;};
   auto ArmWallHover=[&](UWidget* Widget,const FVector2D& Position){
    TWeakObjectPtr<UWidget> Candidate=Widget;TWeakObjectPtr<UWorld> CandidateWorld=World;FVector2D HalfSize=FVector2D::ZeroVector;
    for(const auto& Item:UIGeometry)if(Item.Widget==Widget){HalfSize=Item.Size*.5;break;}
    if(!Candidate.IsValid()||!TO_UIHoverSourceAt(Candidate.Get(),WindowOrigin+Position))return false;
    GoalHoverBaselineTexts.Reset();for(const auto& Pair:VisibleTextWidgets())GoalHoverBaselineTexts.Add(Pair.Key);GoalHoverPosition=Position;
    MoveCursor(Position);
    const FVector2D Cursor=App.GetCursorPos()-WindowOrigin;
    if(!bGoalActive||!Candidate.IsValid()||!CandidateWorld.IsValid()||CandidateWorld.Get()!=World||!GetGameInstance()||GetGameInstance()->GetWorld()!=CandidateWorld.Get()||Candidate->GetWorld()!=CandidateWorld.Get()||!TO_UIEffectivelyVisible(Candidate.Get())||!TO_UIEffectivelyEnabled(Candidate.Get())||!TO_UIActualHoverSource(Candidate.Get())||FMath::Abs(Cursor.X-Position.X)>HalfSize.X||FMath::Abs(Cursor.Y-Position.Y)>HalfSize.Y)return false;
    const double Now=FPlatformTime::Seconds();if(!FMath::IsFinite(Now)){FinishGoal(PC,false,TEXT("observer_hover_clock"));return false;}
    GoalHoverWallWidget=Candidate;GoalHoverWallWorld=CandidateWorld;GoalHoverWallStartedSeconds=Now;GoalHoverWallStartedFrame=Frame;GoalHoverReadyFrame=Frame+1;GoalNextInput=Frame+1;bGoalHoverPending=true;return true;
   };
   auto ArmHover=[&](const FVector2D& Position){const FString SourcePath=GoalDropRetrySource.IsValid()?GoalDropRetrySource->GetPathName():FString();GoalHoverBaselineTexts.Reset();for(const auto& Pair:VisibleTextWidgets())GoalHoverBaselineTexts.Add(Pair.Key);GoalHoverPosition=Position;MoveCursor(Position);double HoverFrames=6;GoalSpec->TryGetNumberField(TEXT("hover_frames"),HoverFrames);if(DropRetry)HoverFrames=FMath::Min(HoverFrames,(double)FMath::Max<int64>(1,GoalDeadline-Frame));GoalHoverReadyFrame=Frame+FMath::Max<int64>(1,(int64)HoverFrames);GoalNextInput=GoalHoverReadyFrame;bGoalHoverPending=true;auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("drop_source_rehover"));J->SetStringField(TEXT("source_widget_path"),SourcePath);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));};
   if(DropRetry&&bGoalDropRetryArmed&&GoalDropRetryWorld.Get()!=World){if(HoverWall)ResetGoalHoverSeconds();ResetGoalDropRetry();bGoalHoverPending=false;GoalHoverIndex=0;}
   if(DropRetry&&bGoalDropRetryArmed){
    const FTO_WidgetGeometry* Source=nullptr;bool SourceInGeometry=false;
    for(const auto& Item:UIGeometry)if(Item.Widget==GoalDropRetrySource.Get()&&Item.Enabled&&(Item.Kind==TEXT("button")||Item.Kind==TEXT("image"))&&SpaceMatches(Item)){SourceInGeometry=true;if(TO_UIHoverSourceAt(Item.Widget,WindowOrigin+Item.Center)){Source=&Item;break;}}
    if(!Source){auto Invalid=MakeShared<FJsonObject>();Invalid->SetStringField(TEXT("t"),TEXT("bot_ui"));Invalid->SetStringField(TEXT("src"),TEXT("bot"));Invalid->SetStringField(TEXT("action"),TEXT("drop_source_invalidated"));Invalid->SetStringField(TEXT("reason"),SourceInGeometry?TEXT("source_hit_path_unavailable"):TEXT("source_missing"));Invalid->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(Invalid));if(HoverWall)ResetGoalHoverSeconds();ResetGoalDropRetry();bGoalHoverPending=false;GoalHoverIndex=0;MoveCursor(FVector2D(-10,-10));GoalNextInput=Frame+2;return;}
    if(!bGoalHoverPending){
     if(bGoalDropRetryAwaitingRelease){
      if(!bGoalDropRetryReleased)return;
      if(GoalDropRetryDestination.IsValid())GoalDropRetryTried.Add(GoalDropRetryDestination);
      bGoalDropRetryAwaitingRelease=bGoalDropRetryReleased=false;GoalDropRetryDestination.Reset();
      if(GoalDropRetryTried.Num()>10000){FinishGoal(PC,false,TEXT("drop_retry_history_limit"));return;}
      MoveCursor(FVector2D(-10,-10));GoalDropRetryOffCursorFrame=Frame+2;GoalNextInput=GoalDropRetryOffCursorFrame;return;
     }
     if(GoalDropRetryOffCursorFrame>=0){
      if(Frame<GoalDropRetryOffCursorFrame)return;
      // Observe the formerly matched tooltip disappear before a fresh same-source hover.
      for(const auto& Pair:VisibleTextWidgets())if(Pair.Key==GoalDropRetryTooltipKey){GoalNextInput=Frame+1;return;}
      GoalDropRetryOffCursorFrame=-1;if(HoverWall){if(!ArmWallHover(Source->Widget,Source->Center)){const int32 NextHover=GoalHoverIndex+1;ResetGoalHoverSeconds();ResetGoalDropRetry();GoalHoverIndex=NextHover;GoalNextInput=Frame+1;return;}auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("drop_source_rehover"));J->SetStringField(TEXT("source_widget_path"),GoalHoverWallWidget->GetPathName());J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));}else ArmHover(Source->Center);return;
     }
    }
   }

   if(bGoalHoverPending){
    if(HoverWall){
     const FTO_WidgetGeometry* Current=nullptr;
     if(GoalHoverWallWorld.Get()==World)for(const auto& Item:UIGeometry)if(Item.Widget==GoalHoverWallWidget.Get()&&Item.Enabled&&SpaceMatches(Item)&&(Item.Kind==TEXT("button")||Item.Kind==TEXT("image"))&&TO_UIActualHoverSource(Item.Widget)){Current=&Item;break;}
     const FVector2D Cursor=App.GetCursorPos()-WindowOrigin;if(Current&&(FMath::Abs(Cursor.X-Current->Center.X)>Current->Size.X*.5||FMath::Abs(Cursor.Y-Current->Center.Y)>Current->Size.Y*.5))Current=nullptr;
     if(!Current){const int32 NextHover=GoalHoverIndex+1;ResetGoalHoverSeconds();if(DropRetry)ResetGoalDropRetry();bGoalHoverPending=false;GoalHoverIndex=NextHover;if(bGoalActive&&GetGameInstance()&&GetGameInstance()->GetWorld()==World)MoveCursor(FVector2D(-10,-10));GoalNextInput=Frame+1;return;}
     const double Now=FPlatformTime::Seconds();if(!FMath::IsFinite(Now)||GoalHoverWallStartedSeconds<0||Now<GoalHoverWallStartedSeconds){FinishGoal(PC,false,TEXT("observer_hover_clock"));return;}
     if(Now-GoalHoverWallStartedSeconds<HoverSeconds){GoalNextInput=Frame+1;return;}
     GoalHoverPosition=Cursor;
     auto Dwell=MakeShared<FJsonObject>();Dwell->SetStringField(TEXT("t"),TEXT("bot_ui"));Dwell->SetStringField(TEXT("src"),TEXT("bot"));Dwell->SetStringField(TEXT("action"),TEXT("hover_dwell_ready"));Dwell->SetNumberField(TEXT("hover_seconds"),HoverSeconds);Dwell->SetNumberField(TEXT("wall_elapsed_s"),Now-GoalHoverWallStartedSeconds);Dwell->SetNumberField(TEXT("hover_start_frame"),(double)GoalHoverWallStartedFrame);Dwell->SetNumberField(TEXT("frame"),(double)Frame);Dwell->SetStringField(TEXT("source_widget_path"),Current->Widget->GetPathName());WriteLine(ToJson(Dwell));
    }else{
    if(Frame<GoalHoverReadyFrame){GoalNextInput=GoalHoverReadyFrame;return;}
    }
    const auto NowTexts=VisibleTextWidgets();bool TooltipMatched=false;
    for(const auto& Visible:NowTexts){FRegexMatcher Match(FRegexPattern(ItemText,ERegexPatternFlags::CaseInsensitive),Visible.Value);if(Match.FindNext()&&!GoalHoverBaselineTexts.Contains(Visible.Key)){TooltipMatched=true;if(DropRetry)GoalDropRetryTooltipKey=Visible.Key;break;}}
    bGoalHoverPending=false;
    if(TooltipMatched){
     if(DropRetry){
      const FTO_WidgetGeometry* Verified=nullptr;
      for(const auto& Item:UIGeometry)if(Item.Enabled&&SpaceMatches(Item)&&(Item.Kind==TEXT("button")||Item.Kind==TEXT("image"))&&(HoverWall?Item.Widget==GoalHoverWallWidget.Get():(Item.Center-GoalHoverPosition).SizeSquared()<1)&&(bGoalDropRetryArmed&&Item.Widget==GoalDropRetrySource.Get())&&TO_UIActualHoverSource(Item.Widget)){Verified=&Item;break;}
      if(!Verified){const int32 NextHover=GoalHoverIndex+1;ResetGoalDropRetry();GoalHoverIndex=NextHover;if(HoverWall){ResetGoalHoverSeconds();GoalHoverIndex=NextHover;GoalNextInput=Frame+1;}MoveCursor(FVector2D(-10,-10));return;}
      GoalDropRetrySource=Verified->Widget;GoalDropRetryWorld=World;
     }
     bool DisabledSource=false;for(const auto& Item:UIGeometry)if((Item.Center-GoalHoverPosition).SizeSquared()<1&&!Item.Enabled)DisabledSource=true;
     if(DisabledSource&&!DropRetry&&!HoverWall){++GoalHoverIndex;MoveCursor(FVector2D(-10,-10));return;}
     FString DropText;if(GoalSpec->TryGetStringField(TEXT("drag_to_text"),DropText)){
      const FTO_WidgetGeometry* Destination=nullptr;double DropIndex=0;GoalSpec->TryGetNumberField(TEXT("drop_index"),DropIndex);int32 Match=0;
      TArray<const FTO_WidgetGeometry*> RetryCandidates;
      if(DropRetry){
       TSet<UWidget*> Seen;
       for(const auto& Item:UIGeometry){if(!SpaceMatches(Item)||!Item.Enabled||Item.ReadOnly||(Item.Kind!=TEXT("text")&&Item.Kind!=TEXT("rich_text"))||!Item.Widget||Seen.Contains(Item.Widget))continue;Seen.Add(Item.Widget);FRegexMatcher Regex(FRegexPattern(DropText,ERegexPatternFlags::CaseInsensitive),Item.Text);if(Regex.FindNext())RetryCandidates.Add(&Item);}
       for(const auto* Item:RetryCandidates)if(!GoalDropRetryTried.Contains(TWeakObjectPtr<UWidget>(Item->Widget))){Destination=Item;break;}
       if(!Destination&&RetryCandidates.Num()){GoalDropRetryTried.Reset();Destination=RetryCandidates[0];}
      }else{
      for(const auto& Item:UIGeometry){if(!SpaceMatches(Item)||!Item.Enabled||Item.ReadOnly||Item.CaptionOfButton||Item.Text.IsEmpty())continue;FRegexMatcher Regex(FRegexPattern(DropText,ERegexPatternFlags::CaseInsensitive),Item.Text);if(Regex.FindNext()&&Match++==FMath::Max(0,(int32)DropIndex)){Destination=&Item;break;}}
      }
      if(!Destination){if(DropRetry){MoveCursor(FVector2D(-10,-10));GoalDropRetryOffCursorFrame=Frame+2;GoalNextInput=GoalDropRetryOffCursorFrame;}else{++GoalHoverIndex;if(HoverWall)GoalNextInput=Frame+1;MoveCursor(FVector2D(-10,-10));}return;}
      double DragFrames=20;GoalSpec->TryGetNumberField(TEXT("drag_frames"),DragFrames);if(!FMath::IsFinite(DragFrames)||DragFrames<1){FinishGoal(PC,false,TEXT("invalid_drag_frames"));return;}
      if(DropRetry)DragFrames=FMath::Min(DragFrames,(double)FMath::Max<int64>(1,GoalDeadline-Frame));
      DragFrom=GoalHoverPosition*FVector2D(1280,720)/ViewSize;DragTo=Destination->Center*FVector2D(1280,720)/ViewSize;DragButton=FName(*ButtonKey.ToString());DragStart=Frame;DragEnd=FMath::Min<int64>(GoalDeadline,Frame+FMath::Max<int64>(1,(int64)DragFrames));bDragActive=true;
      if(DropRetry){GoalDropRetryDestination=Destination->Widget;bGoalDropRetryAwaitingRelease=true;bGoalDropRetryReleased=false;GoalNextInput=DragEnd+FMath::Max<int64>(1,(int64)Cadence);}
      const FString RetrySourcePath=GoalDropRetrySource.IsValid()?GoalDropRetrySource->GetPathName():FString(),RetryDestinationPath=Destination->Widget?Destination->Widget->GetPathName():FString();
      TickDrag();
      TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("semantic_drag"));J->SetStringField(TEXT("item_tooltip"),ItemText);J->SetStringField(TEXT("drag_to_text"),DropText);J->SetStringField(TEXT("destination_space"),Destination->Space);if(DropRetry){J->SetBoolField(TEXT("drop_retry_candidates"),true);J->SetStringField(TEXT("source_widget_path"),RetrySourcePath);J->SetStringField(TEXT("destination_widget_path"),RetryDestinationPath);J->SetNumberField(TEXT("destination_candidates"),RetryCandidates.Num());J->SetNumberField(TEXT("destination_attempt"),GoalDropRetryTried.Num()+1);}J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
     }
     UWidget* SourceWidget=nullptr;if(HoverWall)SourceWidget=GoalHoverWallWidget.Get();else for(const auto& Item:UIGeometry)if((Item.Center-GoalHoverPosition).SizeSquared()<1){SourceWidget=Item.Widget;break;}FString MouseRoute;if(!DispatchGoalUIClick(PC,SourceWidget,GoalHoverPosition,ButtonKey,MouseRoute)){if(bGoalActive&&GoalUIClickReadyFrame>=0){bGoalHoverPending=true;GoalHoverReadyFrame=GoalUIClickReadyFrame;}return;}TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("tooltip_click"));J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetStringField(TEXT("item_text"),ItemText);J->SetStringField(TEXT("button"),ButtonKey.ToString());J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
    }
    const int32 NextHover=GoalHoverIndex+1;if(DropRetry&&bGoalDropRetryArmed)ResetGoalDropRetry();
    GoalHoverIndex=NextHover;if(HoverWall){ResetGoalHoverSeconds();GoalHoverIndex=NextHover;GoalNextInput=Frame+1;}MoveCursor(FVector2D(-10,-10));return;
   }
   TArray<FVector2D> Cells;
   for(const auto& Item:UIGeometry){if(!SpaceMatches(Item)||(Item.Kind!=TEXT("button")&&Item.Kind!=TEXT("image")))continue;bool Duplicate=false;for(const auto& Existing:Cells)if((Existing-Item.Center).SizeSquared()<1){Duplicate=true;break;}if(!Duplicate)Cells.Add(Item.Center);}
   Cells.Sort([](const FVector2D& A,const FVector2D& B){return A.Y==B.Y?A.X<B.X:A.Y<B.Y;});
   if(GoalHoverIndex<Cells.Num()){
    FString RetryHoverPath;
    if(DropRetry){
     UWidget* Candidate=nullptr;
     for(const auto& Item:UIGeometry)if(Item.Enabled&&SpaceMatches(Item)&&(Item.Kind==TEXT("button")||Item.Kind==TEXT("image"))&&(Item.Center-Cells[GoalHoverIndex]).SizeSquared()<1&&TO_UIHoverSourceAt(Item.Widget,WindowOrigin+Cells[GoalHoverIndex])){Candidate=Item.Widget;break;}
     if(!Candidate){++GoalHoverIndex;if(HoverWall)GoalNextInput=Frame+1;MoveCursor(FVector2D(-10,-10));return;}
     RetryHoverPath=Candidate->GetPathName();GoalDropRetrySource=Candidate;GoalDropRetryWorld=World;bGoalDropRetryArmed=true;
    }
    if(HoverWall){UWidget* Candidate=nullptr;for(const auto& Item:UIGeometry)if(Item.Enabled&&SpaceMatches(Item)&&(Item.Kind==TEXT("button")||Item.Kind==TEXT("image"))&&(Item.Center-Cells[GoalHoverIndex]).SizeSquared()<1&&TO_UIHoverSourceAt(Item.Widget,WindowOrigin+Cells[GoalHoverIndex])){Candidate=Item.Widget;break;}
     if(!Candidate||!ArmWallHover(Candidate,Cells[GoalHoverIndex])){const int32 NextHover=GoalHoverIndex+1;ResetGoalHoverSeconds();if(DropRetry)ResetGoalDropRetry();GoalHoverIndex=NextHover;if(bGoalActive&&GetGameInstance()&&GetGameInstance()->GetWorld()==World)MoveCursor(FVector2D(-10,-10));GoalNextInput=Frame+1;return;}
    }else{
    GoalHoverBaselineTexts.Reset();for(const auto& Pair:VisibleTextWidgets())GoalHoverBaselineTexts.Add(Pair.Key);GoalHoverPosition=Cells[GoalHoverIndex];MoveCursor(GoalHoverPosition);double HoverFrames=6;GoalSpec->TryGetNumberField(TEXT("hover_frames"),HoverFrames);if(DropRetry)HoverFrames=FMath::Min(HoverFrames,(double)FMath::Max<int64>(1,GoalDeadline-Frame));GoalHoverReadyFrame=Frame+FMath::Max<int64>(1,(int64)HoverFrames);GoalNextInput=GoalHoverReadyFrame;bGoalHoverPending=true;
    }
    TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("hover_cell"));if(DropRetry){J->SetBoolField(TEXT("drop_retry_candidates"),true);J->SetStringField(TEXT("source_widget_path"),RetryHoverPath);}J->SetNumberField(TEXT("index"),GoalHoverIndex);J->SetNumberField(TEXT("candidates"),Cells.Num());J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
   }
   GoalHoverIndex=0;MoveCursor(FVector2D(-10,-10));
   // One complete bounded scan ended. Configured scroll/keyboard fallbacks below can reveal another page.
  }
  if(ItemText.IsEmpty()&&!PreferFallback)for(const FString& Pattern:Patterns){int32 Match=0;for(const auto& Item:UIGeometry){
   if(!SpaceMatches(Item)||!Item.Enabled||Item.ReadOnly||Item.CaptionOfButton||Item.Text.IsEmpty())continue;
   if(ScrollAnchor){const auto TargetWindow=GEngine&&GEngine->GameViewport?GEngine->GameViewport->GetWindow():TSharedPtr<SWindow>();if(Item.Space!=TEXT("screen")||!TargetWindow.IsValid()||!TO_UIScrollAnchorAt(Item.Widget,TargetWindow->GetPositionInScreen()+Item.Center))continue;}
   FRegexMatcher Regex(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),Item.Text);if(!Regex.FindNext()||Match++!=FMath::Max(0,(int32)Nth))continue;
   if(!FSlateApplication::IsInitialized())return;
   FString MouseRoute;if(!DispatchGoalUIClick(PC,Item.Widget,Item.Center,ButtonKey,MouseRoute))return;TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("click_text"));J->SetStringField(TEXT("pattern"),Pattern);J->SetStringField(TEXT("hit"),Item.Text);J->SetStringField(TEXT("mouse_route"),MouseRoute);J->SetStringField(TEXT("widget_path"),Item.Widget?Item.Widget->GetPathName():FString());J->SetBoolField(TEXT("ok"),true);J->SetNumberField(TEXT("x"),Item.Center.X);J->SetNumberField(TEXT("y"),Item.Center.Y);J->SetStringField(TEXT("button"),ButtonKey.ToString());J->SetStringField(TEXT("space"),Item.Space);J->SetStringField(TEXT("kind"),Item.Kind);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
  }}
  TArray<FString> Keys;FString Key;if(GoalSpec->TryGetStringField(TEXT("key"),Key))Keys.Add(Key);
  const TArray<TSharedPtr<FJsonValue>>* FallbackKeys=nullptr;if(GoalSpec->TryGetArrayField(TEXT("fallback_keys"),FallbackKeys))for(auto& V:*FallbackKeys)Keys.Add(V->AsString());
  double Scroll=0;GoalSpec->TryGetNumberField(TEXT("scroll"),Scroll);
  if(HoverWall&&Keys.Num()==0&&Scroll==0)GoalNextInput=Frame+1;
  // Alternate configured wheel and keyboard fallbacks, so a menu can reveal a missing label before activation.
  if(Scroll!=0&&FSlateApplication::IsInitialized()&&(Keys.Num()==0||Attempt%2==0)){
   FSlateApplication& App=FSlateApplication::Get();FVector2D Pos=App.GetCursorPos();
   const TArray<TSharedPtr<FJsonValue>>* At=nullptr;
   if(GoalSpec->TryGetArrayField(TEXT("scroll_at"),At)&&At->Num()>=2&&GEngine&&GEngine->GameViewport){FVector2D Size;GEngine->GameViewport->GetViewportSize(Size);TSharedPtr<SWindow> Win=GEngine->GameViewport->GetWindow();const FVector2D Origin=Win.IsValid()?Win->GetPositionInScreen():FVector2D::ZeroVector;Pos=Origin+FVector2D((*At)[0]->AsNumber()*Size.X/1280.0,(*At)[1]->AsNumber()*Size.Y/720.0);App.SetCursorPos(Pos);}
   const FString& AnchorText=ScrollAnchorText;
   if(ScrollAnchor&&!(At&&At->Num()>=2)&&GEngine&&GEngine->GameViewport){
    // Optional: wheel over the CURRENT geometry of a visible caption (e.g. a list entry or heading); real wheel only.
    const auto AnchorWindow=GEngine->GameViewport->GetWindow();const FVector2D AnchorOrigin=AnchorWindow.IsValid()?AnchorWindow->GetPositionInScreen():FVector2D::ZeroVector;
    const FTO_WidgetGeometry* Anchor=nullptr;
    for(const auto& Item:UIGeometry){if(!Item.Enabled||Item.Space!=TEXT("screen")||!SpaceMatches(Item)||Item.Text.IsEmpty()||Item.Size.X<1||Item.Size.Y<1||!TO_UIScrollAnchorAt(Item.Widget,AnchorOrigin+Item.Center))continue;FRegexMatcher Regex(FRegexPattern(AnchorText,ERegexPatternFlags::CaseInsensitive),Item.Text);if(Regex.FindNext()){Anchor=&Item;break;}}
    if(!Anchor){TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("scroll_anchor_missing"));J->SetStringField(TEXT("anchor"),AnchorText);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;}
    TSharedPtr<SWindow> Win=GEngine->GameViewport->GetWindow();const FVector2D Origin=Win.IsValid()?Win->GetPositionInScreen():FVector2D::ZeroVector;Pos=Origin+Anchor->Center;App.SetCursorPos(Pos);
    {FPointerEvent Move(0,Pos,Pos,TSet<FKey>(),EKeys::Invalid,0,App.GetModifierKeys());App.ProcessMouseMoveEvent(Move);}
    TSharedRef<FJsonObject> AJ=MakeShared<FJsonObject>();AJ->SetStringField(TEXT("t"),TEXT("bot_ui"));AJ->SetStringField(TEXT("src"),TEXT("bot"));AJ->SetStringField(TEXT("action"),TEXT("scroll_anchor"));AJ->SetStringField(TEXT("anchor"),AnchorText);AJ->SetStringField(TEXT("hit"),Anchor->Text);AJ->SetStringField(TEXT("widget_path"),Anchor->Widget?Anchor->Widget->GetPathName():FString());AJ->SetNumberField(TEXT("x"),Anchor->Center.X);AJ->SetNumberField(TEXT("y"),Anchor->Center.Y);AJ->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(AJ));
   }
   FPointerEvent Wheel(0,Pos,Pos,TSet<FKey>(),EKeys::Invalid,(float)Scroll,App.GetModifierKeys());const bool Handled=App.ProcessMouseWheelOrGestureEvent(Wheel,nullptr);
   TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_ui"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("action"),TEXT("scroll"));J->SetNumberField(TEXT("delta"),Scroll);J->SetBoolField(TEXT("handled"),Handled);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));return;
  }
  if(Keys.Num()>0){const FString RawKey=Keys[(Scroll!=0?Attempt/2:Attempt)%Keys.Num()];Key=TO_CanonicalGoalKey(RawKey);
   if(!FKey(*Key).IsValid()){TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("invalid_key"));J->SetStringField(TEXT("key"),RawKey);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));FinishGoal(PC,false,TEXT("invalid_key"));return;}
   bool Slate=true;GoalSpec->TryGetBoolField(TEXT("slate"),Slate);
   if(Slate&&FSlateApplication::IsInitialized()){FSlateApplication& App=FSlateApplication::Get();const FKey K(*Key);const uint32* KeyCode=nullptr;const uint32* CharCode=nullptr;FInputKeyManager::Get().GetCodesFromKey(K,KeyCode,CharCode);const FKeyEvent Event(K,App.GetModifierKeys(),0,false,CharCode?*CharCode:0,KeyCode?*KeyCode:0);App.ProcessKeyDownEvent(Event);App.ProcessKeyUpEvent(Event);
    TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("key"),Key);J->SetStringField(TEXT("event"),TEXT("slate_tap"));J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));
   }else GoalInput(PC,FName(*Key),1);if(!bGoalActive)return;
  }
  return;
 }
 if(!Me)return;
 if(GoalKind==TEXT("drive")&&!TO_IsVehicle(Me)){FinishGoal(PC,false,TEXT("not_driving"));return;}
 // Diagnose movement input using an explicit trace-owned window/tolerance. Collision is a bot failure,
 // never conclusive evidence that the game's bindings are broken.
 double InputWindow=0;GoalSpec->TryGetNumberField(TEXT("input_window_frames"),InputWindow);
 if(InputWindow>0&&(HeldKeys.Contains(FName(TEXT("W")))||HeldKeys.Contains(FName(TEXT("S"))))) {
  if(GoalInputCheckFrame==0){GoalInputCheckFrame=Frame;GoalInputCheckPosition=Me->GetActorLocation();}
  else if(Frame-GoalInputCheckFrame>=InputWindow){double MinMove=1;GoalSpec->TryGetNumberField(TEXT("input_min_move_cm"),MinMove);const bool Moved=FVector::Dist2D(GoalInputCheckPosition,Me->GetActorLocation())>=MinMove;GoalInputCheckFrame=Frame;GoalInputCheckPosition=Me->GetActorLocation();if(!Moved){FinishGoal(PC,false,TEXT("movement_blocked"));return;}}
 } else GoalInputCheckFrame=0;
 if(GoalKind==TEXT("fight")||GoalKind==TEXT("survive")) {
  FString HealthKey;double RetreatBelow=0;
  if(GoalSpec->TryGetStringField(TEXT("retreat_health_key"),HealthKey)&&GoalSpec->TryGetNumberField(TEXT("retreat_below"),RetreatBelow)) {
   const double* Health=Numbers.Find(FName(*HealthKey));
   if(Health&&*Health<=RetreatBelow){if(bGotoActive)EndGoto(PC,false);bGoalApproaching=false;if(AActor* RetreatTarget=GoalActor.Get())GoalAim(PC,RetreatTarget->GetActorLocation());if(Frame>=GoalNextInput){FString RetreatKey=TEXT("S");GoalSpec->TryGetStringField(TEXT("retreat_key"),RetreatKey);double RetreatFrames=6;GoalSpec->TryGetNumberField(TEXT("retreat_frames"),RetreatFrames);GoalInput(PC,FName(*RetreatKey),FMath::Max<int64>(1,(int64)RetreatFrames));if(!bGoalActive)return;GoalNextInput=Frame+FMath::Max<int64>(2,(int64)RetreatFrames+1);}return;}
  }
 }
 FString Strategy;GoalSpec->TryGetStringField(TEXT("strategy"),Strategy);
 const bool SurvivalCombat=GoalKind==TEXT("survive")&&(Strategy==TEXT("fight_nearest")||Strategy==TEXT("kite")||Strategy==TEXT("guard"));
 if(GoalKind==TEXT("survive")&&!Strategy.IsEmpty()&&Strategy!=TEXT("hold")&&!SurvivalCombat){FinishGoal(PC,false,TEXT("unsupported_strategy"));return;}
 AActor* Guard=nullptr;double GuardRadius=150,ThreatRadius=0;
 if(GoalKind==TEXT("survive")&&Strategy==TEXT("guard")){
  const TSharedPtr<FJsonObject>* GuardSpec=nullptr;if(!GoalSpec->TryGetObjectField(TEXT("target"),GuardSpec)||(Guard=ResolveActor(World,*GuardSpec,true,nullptr))==nullptr){FinishGoal(PC,false,TEXT("guard_target_missing"));return;}
  GoalSpec->TryGetNumberField(TEXT("guard_radius"),GuardRadius);GoalSpec->TryGetNumberField(TEXT("threat_radius"),ThreatRadius);
  if(FVector::Dist2D(Me->GetActorLocation(),Guard->GetActorLocation())>GuardRadius){
   GoalActor.Reset();if(bGotoActive&&GotoActor.Get()!=Guard){EndGoto(PC,false);bGoalApproaching=false;}
   if(!bGotoActive&&Frame>=GoalNextInput){GotoActor=Guard;StartGoto(World,PC,Guard->GetActorLocation(),GuardRadius,FMath::Min<int64>(GoalDeadline-Frame,300),true);bGotoHadActor=true;bGoalApproaching=true;}
   if(bGotoActive)TickGoto(PC);return;
  }
 }
 if(bGoalApproaching&&bGotoActive&&!FightOptions.Active()){TickGoto(PC);if(bGotoActive)return;bGoalApproaching=false;GoalNextInput=Frame;}
 if(GoalKind==TEXT("survive")&&!SurvivalCombat){FString Key;if(Frame>=GoalNextInput&&GoalSpec->TryGetStringField(TEXT("key"),Key)){double Hold=1,Cadence=30;GoalSpec->TryGetNumberField(TEXT("hold_frames"),Hold);GoalSpec->TryGetNumberField(TEXT("cadence_frames"),Cadence);GoalInput(PC,FName(*Key),(int64)Hold);if(!bGoalActive)return;GoalNextInput=Frame+FMath::Max<int64>(1,(int64)Cadence);}return;}
 if((GoalKind==TEXT("reach")||GoalKind==TEXT("drive"))&&GoalSpec->HasField(TEXT("at"))) {
  FVector Point;FString Description;
  if(!ResolvePoint(World,GoalSpec->TryGetField(TEXT("at")),Point,Description)){FinishGoal(PC,false,TEXT("invalid_target"));return;}
  double PointRadius=150;GoalSpec->TryGetNumberField(TEXT("radius"),PointRadius);
  if(FVector::Dist2D(Me->GetActorLocation(),Point)<=PointRadius){FinishGoal(PC,true,TEXT("reached"));return;}
  if(Frame>=GoalNextInput){GotoActor.Reset();StartGoto(World,PC,Point,PointRadius,FMath::Min<int64>(GoalDeadline-Frame,300),true);bGoalApproaching=true;TickGoto(PC);}return;
 }
 const TSharedPtr<FJsonObject>* TargetSpec=nullptr; TSharedPtr<FJsonObject> Selector=GoalSpec;
 if(Guard){if(GoalSpec->TryGetObjectField(TEXT("enemy"),TargetSpec))Selector=*TargetSpec;else{FString EnemyTag;if(!GoalSpec->TryGetStringField(TEXT("enemy_tag"),EnemyTag)){FinishGoal(PC,false,TEXT("missing_enemy_selector"));return;}Selector=MakeShared<FJsonObject>();Selector->SetStringField(TEXT("tag"),EnemyTag);}}
 else if(GoalSpec->TryGetObjectField(TEXT("target"),TargetSpec))Selector=*TargetSpec;
 AActor* Target=GoalActor.Get();if(!IsValid(Target)||Target->GetWorld()!=World||Target->IsHidden()||(Guard&&ThreatRadius>0&&FVector::Dist2D(Target->GetActorLocation(),Guard->GetActorLocation())>ThreatRadius))Target=nullptr;
 if(Target&&FightOptions.PreferVisible&&!TO_FightBodyVisible(World,PC,Target))Target=nullptr;
 if(!Target) {
  TArray<AActor*> Candidates;ResolveActor(World,Selector,true,&Candidates);double Best=1e30;bool BestHasPath=false,BestVisible=false;
  for(AActor* A:Candidates){if(!IsValid(A)||A==Me||A->IsHidden()||(Guard&&ThreatRadius>0&&FVector::Dist2D(A->GetActorLocation(),Guard->GetActorLocation())>ThreatRadius))continue;double D=FVector::Dist2D(A->GetActorLocation(),Me->GetActorLocation());bool HasPath=false;if(GoalKind==TEXT("fight")||SurvivalCombat){if(APawn* P=Cast<APawn>(A))if(TO_IsPhys(P))continue;if(UNavigationPath* Path=UNavigationSystemV1::FindPathToLocationSynchronously(World,Me->GetActorLocation(),A->GetActorLocation()))if(Path->IsValid()&&!Path->IsPartial()){HasPath=true;D=0;for(int32 i=1;i<Path->PathPoints.Num();++i)D+=FVector::Dist(Path->PathPoints[i-1],Path->PathPoints[i]);}}
   const bool Visible=FightOptions.PreferVisible&&TO_FightBodyVisible(World,PC,A);
   if((FightOptions.PreferVisible&&Visible&&!BestVisible)||((!FightOptions.PreferVisible||Visible==BestVisible)&&((HasPath&&!BestHasPath)||(HasPath==BestHasPath&&D<Best)))){Best=D;BestHasPath=HasPath;BestVisible=Visible;Target=A;}}
  GoalActor=Target;
 }
 if(!Target){if(FightOptions.Active()&&bGotoActive){EndGoto(PC,false);bGoalApproaching=false;}if(FightOptions.RequireLOS)ReleaseFightAttack();if(bGoalSawTarget&&!Until&&!While&&(GoalKind==TEXT("collect")||GoalKind==TEXT("fight"))){FinishGoal(PC,true,TEXT("target_gone"));return;}return;}
 bGoalSawTarget=true;
 double Radius=150;GoalSpec->TryGetNumberField(TEXT("radius"),Radius);double AttackRange=Radius;GoalSpec->TryGetNumberField(TEXT("attack_range"),AttackRange);
 bool Combat=GoalKind==TEXT("fight")||SurvivalCombat;if(Combat)Radius=AttackRange;
 if(Combat&&GoalLearnedRange>0)Radius=FMath::Min(Radius,GoalLearnedRange);
 if(Combat&&GoalLastAttackFrame>=GoalStart&&Frame>=GoalNextInput) {
  // No confirmed damage during the last attack window: close farther on the next attempt.
  double Backoff=.75,Minimum=1;GoalSpec->TryGetNumberField(TEXT("range_backoff"),Backoff);GoalSpec->TryGetNumberField(TEXT("min_attack_range"),Minimum);
  if(GoalKind==TEXT("survive")&&Strategy==TEXT("kite")){double Safe=AttackRange*.5;GoalSpec->TryGetNumberField(TEXT("safe_radius"),Safe);Minimum=FMath::Max(Minimum,Safe);}
  GoalLearnedRange=FMath::Max(Minimum,Radius*FMath::Clamp(Backoff,.1,1.0));Radius=GoalLearnedRange;GoalLastAttackFrame=-1;
 }
 double Dist=FVector::Dist2D(Target->GetActorLocation(),Me->GetActorLocation());
 if(GoalKind==TEXT("survive")&&Strategy==TEXT("kite")){
  double SafeRadius=AttackRange*.5;GoalSpec->TryGetNumberField(TEXT("safe_radius"),SafeRadius);
  if(SafeRadius<0||SafeRadius>AttackRange){FinishGoal(PC,false,TEXT("invalid_kite_range"));return;}
  if(Dist<SafeRadius){if(bGotoActive)EndGoto(PC,false);bGoalApproaching=false;GoalAim(PC,Target->GetActorLocation());if(Frame>=GoalNextInput){FString RetreatKey=TEXT("S");GoalSpec->TryGetStringField(TEXT("retreat_key"),RetreatKey);double RetreatFrames=6;GoalSpec->TryGetNumberField(TEXT("retreat_frames"),RetreatFrames);GoalInput(PC,FName(*RetreatKey),(int64)RetreatFrames);if(!bGoalActive)return;GoalNextInput=Frame+FMath::Max<int64>(2,(int64)RetreatFrames+1);}return;}
 }

 if(FightOptions.Active()){
  const bool Clear=TO_FightCameraClear(World,PC,Target,TO_FightDesiredAim(Target,GoalSpec));
  const bool Continuing=bGoalApproaching&&bGotoActive&&GotoActor.Get()==Target;
  const bool HeightOK=!FightOptions.HasVertical||FMath::Abs(Target->GetActorLocation().Z-Me->GetActorLocation().Z)<=FightOptions.VerticalTolerance;
  const double RangeDistance=FightOptions.HasVertical?FVector::Dist(Target->GetActorLocation(),Me->GetActorLocation()):Dist;
  const bool Occluded=FightOptions.RequireLOS&&!Clear;
  const bool NeedVertical=FightOptions.HasVertical&&!HeightOK&&(!Clear||Continuing);
  if(FightOptions.RequireLOS&&GoalLOSHeldTarget.IsValid()&&GoalLOSHeldTarget.Get()!=Target)ReleaseFightAttack();
  if(RangeDistance>Radius||Occluded||NeedVertical){
   if(FightOptions.RequireLOS)ReleaseFightAttack();
   if(bGotoActive&&GotoActor.Get()!=Target){EndGoto(PC,false);bGoalApproaching=false;}
   if(!bGotoActive){if(Frame<GoalNextInput)return;GotoActor=Target;StartGoto(World,PC,Target->GetActorLocation(),Radius,FMath::Min<int64>(GoalDeadline-Frame,300),true);GotoFightVerticalTolerance=FightOptions.HasVertical?FightOptions.VerticalTolerance:-1;bGotoFightLOS=FightOptions.RequireLOS;bGotoFightCompletePathRequired=Occluded||NeedVertical;bGotoHadActor=true;bGoalApproaching=true;}
   if(bGotoFightCompletePathRequired&&!bGotoNativePathComplete){EndGoto(PC,false);bGoalApproaching=false;GoalNextInput=Frame+15;return;}
   TickGoto(PC);if(!bGotoActive){bGoalApproaching=false;GoalNextInput=Frame;}return;
  }
  if(bGotoActive){EndGoto(PC,false);bGoalApproaching=false;GoalNextInput=Frame+1;return;}
 }else{if(Dist>Radius) {if(Frame<GoalNextInput)return;GotoActor=Target;StartGoto(World,PC,Target->GetActorLocation(),Radius,FMath::Min<int64>(GoalDeadline-Frame,300),true);bGotoHadActor=true;bGoalApproaching=true;TickGoto(PC);return;}}
 if(GoalKind==TEXT("reach")||GoalKind==TEXT("drive")){FinishGoal(PC,true,TEXT("reached"));return;}
 FVector Origin,Extent;Target->GetActorBounds(true,Origin,Extent);if(Extent.IsNearlyZero())Origin=Target->GetActorLocation();if(Combat)TO_ActorBodyAimPoint(Target,Origin);bool RootAim=false;GoalSpec->TryGetBoolField(TEXT("aim_at_root"),RootAim);const TArray<TSharedPtr<FJsonValue>>* AimOffset=nullptr;
 if(GoalSpec->TryGetArrayField(TEXT("aim_offset"),AimOffset)&&AimOffset->Num()>=3){Origin=Target->GetActorTransform().TransformPosition(FVector((*AimOffset)[0]->AsNumber(),(*AimOffset)[1]->AsNumber(),(*AimOffset)[2]->AsNumber()));}
 else if(RootAim)Origin=Target->GetActorLocation();
 if(GoalAimTargetName!=Target->GetName()){GoalAimTargetName=Target->GetName();GoalAimStableFrames=0;}
 GoalAim(PC,Origin);
 if(GoalKind==TEXT("interact")||GoalKind==TEXT("collect")){FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);const FRotator Want=(Origin-Eye).Rotation();double Error=15,Settle=2;GoalSpec->TryGetNumberField(TEXT("max_aim_error_degrees"),Error);GoalSpec->TryGetNumberField(TEXT("aim_settle_frames"),Settle);const bool Aligned=FMath::Abs(FMath::FindDeltaAngleDegrees(View.Yaw,Want.Yaw))<=Error&&FMath::Abs(FMath::FindDeltaAngleDegrees(View.Pitch,Want.Pitch))<=Error;GoalAimStableFrames=Aligned?GoalAimStableFrames+1:0;if(GoalAimStableFrames<FMath::Max(1,(int32)Settle))return;}
 if(FightOptions.RequireLOS&&!TO_FightCameraClear(World,PC,Target,Origin)){ReleaseFightAttack();return;}
 if(!FightOptions.AimKey.IsEmpty()){
  const FName AimKey(*TO_CanonicalGoalKey(FightOptions.AimKey));const double* State=FightOptions.AimStateKey.IsEmpty()?nullptr:Numbers.Find(FName(*FightOptions.AimStateKey));
  const bool StateReady=FightOptions.AimStateKey.IsEmpty()||(State&&FMath::IsFinite(*State)&&*State>0);
  if(!HeldKeys.Contains(AimKey)||!StateReady||Frame<=GoalCombatAimPressFrame){
   ReleaseFightAttack();if(Frame<GoalCombatAimNextFrame)return;
   if(!bGoalCombatAimRepressPending){if(!HeldKeys.Contains(AimKey)&&PC->IsInputKeyDown(FKey(AimKey)))HeldKeys.Add(AimKey);SetKey(PC,AimKey,false);KeyReleaseFrames.Remove(AimKey);bGoalCombatAimRepressPending=true;GoalCombatAimNextFrame=Frame+1;}
   else{GoalInput(PC,AimKey,FMath::Max<int64>(1,GoalDeadline-Frame));if(!bGoalActive)return;bGoalCombatAimRepressPending=false;GoalCombatAimPressFrame=Frame;GoalCombatAimNextFrame=Frame+15;}
   return;
  }
 }
 if(Frame<GoalNextInput)return;
 if(Combat){FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);const FRotator Wanted=(Origin-Eye).Rotation();double MaxAimError=15;GoalSpec->TryGetNumberField(TEXT("max_aim_error_degrees"),MaxAimError);if(FMath::Abs(FMath::FindDeltaAngleDegrees(View.Yaw,Wanted.Yaw))>MaxAimError||FMath::Abs(FMath::FindDeltaAngleDegrees(View.Pitch,Wanted.Pitch))>MaxAimError){if(FightOptions.RequireLOS)ReleaseFightAttack();return;}}
 FString Key;GoalSpec->TryGetStringField(Combat?TEXT("attack_key"):TEXT("key"),Key);
 if(Key.IsEmpty()){if(GoalKind==TEXT("collect"))return;FinishGoal(PC,false,TEXT("missing_key"));return;}
 double Cadence=20,Hold=1;GoalSpec->TryGetNumberField(TEXT("cadence_frames"),Cadence);GoalSpec->TryGetNumberField(TEXT("hold_frames"),Hold);
 GoalInput(PC,FName(*Key),(int64)Hold);if(!bGoalActive)return;GoalNextInput=Frame+FMath::Max<int64>(2,(int64)Cadence);
 if(Combat){if(FightOptions.RequireLOS)GoalLOSHeldTarget=Target;GoalLastAttackFrame=Frame;GoalLastAttackActor=Target->GetName();GoalLastAttackDistance=Dist;}
 // Re-acquire and re-approach after each attack window to cope with knockback.
 if(Combat)GoalActor.Reset();
}
