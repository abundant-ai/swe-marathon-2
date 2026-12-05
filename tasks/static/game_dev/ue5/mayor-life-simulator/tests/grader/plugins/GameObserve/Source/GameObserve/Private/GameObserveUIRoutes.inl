// NEW UI delivery routes. The game owns any interpretation/WidgetInteraction binding.
bool UGameObserveSubsystem::DispatchGoalUIClick(APlayerController* PC,UWidget* Widget,const FVector2D& Position,const FKey& Button,FString& ActualRoute)
{
 FString Mode=TEXT("slate");if(GoalSpec->HasField(TEXT("mouse_route"))&&(!GoalSpec->HasTypedField<EJson::String>(TEXT("mouse_route"))||!GoalSpec->TryGetStringField(TEXT("mouse_route"),Mode))){FinishGoal(PC,false,TEXT("invalid_mouse_route"));return false;}
 if(Mode!=TEXT("slate")&&Mode!=TEXT("player")&&Mode!=TEXT("auto")){FinishGoal(PC,false,TEXT("invalid_mouse_route"));return false;}
 ActualRoute=Mode==TEXT("auto")?(GoalUIRouteAttempt%2?TEXT("player"):TEXT("slate")):Mode;
 if(!Button.IsValid()){GoalInput(PC,Button.GetFName(),1);return false;}
 if(HeldKeys.Contains(Button.GetFName())){GoalNextInput=Frame+1;return false;}
 if(ActualRoute==TEXT("slate")){
  if(!TO_UIClickAtViewport(Position,Button))return false;
 }else{
  double Settle=2,Hold=3;
  for(const TCHAR* Name:{TEXT("pointer_settle_frames"),TEXT("mouse_hold_frames")})if(GoalSpec->HasField(Name)&&GoalSpec->TryGetField(Name)->Type!=EJson::Number){FinishGoal(PC,false,TEXT("invalid_mouse_timing"));return false;}
  GoalSpec->TryGetNumberField(TEXT("pointer_settle_frames"),Settle);GoalSpec->TryGetNumberField(TEXT("mouse_hold_frames"),Hold);
  if(!FMath::IsFinite(Settle)||!FMath::IsFinite(Hold)||Settle<1||Hold<1){FinishGoal(PC,false,TEXT("invalid_mouse_timing"));return false;}
  const int64 Left=FMath::Max<int64>(1,GoalDeadline-Frame);
  if(GoalUIClickReadyFrame<0||GoalUIClickWidget.Get()!=Widget||(GoalUIClickPosition-Position).SizeSquared()>1){
   if(!TO_UIMoveAtViewport(Position))return false;
   GoalUIClickWidget=Widget;GoalUIClickPosition=Position;GoalUIClickReadyFrame=Frame+(int64)FMath::Min<double>(Settle,(double)Left);GoalNextInput=GoalUIClickReadyFrame;return false;
  }
  if(Frame<GoalUIClickReadyFrame){GoalNextInput=GoalUIClickReadyFrame;return false;}
  if(!TO_UIMoveAtViewport(Position))return false;
  const int64 ActualHold=(int64)FMath::Min<double>(Hold,(double)Left);
  GoalInput(PC,Button.GetFName(),ActualHold);if(!bGoalActive)return false;
  GoalNextInput=FMath::Max<int64>(GoalNextInput,Frame+ActualHold+2);
 }
 GoalUIClickWidget.Reset();GoalUIClickReadyFrame=-1;++GoalUIRouteAttempt;return true;
}
