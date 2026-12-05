// Optional collision-only reach planner. All world operations below are read-only queries.
#include "CollisionShape.h"
#include "CollisionQueryParams.h"
#include "Components/CapsuleComponent.h"
#include "GameFramework/CharacterMovementComponent.h"

struct FTOFloorEdge { int32 To=INDEX_NONE; bool Jump=false; double Cost=0; };
struct FTOFloorNode { FVector Point; double ClearZ=0; int32 Cell=0; TArray<FTOFloorEdge> Edges; };
struct FTOFloorGraph
{
 TWeakObjectPtr<UWorld> World; TWeakObjectPtr<ACharacter> Hero; TWeakObjectPtr<APlayerController> Controller; TWeakObjectPtr<AActor> TargetActor;
 FCollisionQueryParams Query; FCollisionResponseParams Response; ECollisionChannel Channel=ECC_Pawn;
 TArray<FTOFloorNode> Nodes; TArray<TArray<int32>> Cells; TArray<int32> Route; TArray<bool> RouteJump;
 TArray<double> Distance; TArray<int32> Parent; TArray<bool> ParentJump,Closed;
 FVector Start,Target,LastPosition,FlightDirection; double Radius=150,R=0,H=0,Step=0,Slope=0,G=0,J=0,Speed=0,Brake=0,Eps=0,Spacing=0,Margin=0,Top=0,Bottom=0,MinX=0,MinY=0,HoldUpper=0;
 int32 NX=0,NY=0,SampleCell=0,EdgeNode=0,Phase=0,RouteIndex=0,StartNode=INDEX_NONE,GoalNode=INDEX_NONE,Queries=0,Replans=0;
 int64 Began=0,LastMove=0,JumpFrame=-1; bool JumpArmed=false,SawRise=false;
 FName JumpKey=FName(TEXT("SpaceBar")),SprintKey=NAME_None; FString Error;
 bool Use(){if(++Queries>200000){Error=TEXT("floor_graph_query_budget");return false;}return true;}
};
static bool TO_FGTrace(FTOFloorGraph& S,const FVector& A,const FVector& B,FHitResult& Hit)
{
 return S.Use()&&S.World.IsValid()&&S.World->LineTraceSingleByChannel(Hit,A,B,S.Channel,S.Query,S.Response);
}
static bool TO_FGOverlap(FTOFloorGraph& S,const FVector& Center,const FCollisionShape& Shape)
{
 if(!S.Use()||!S.World.IsValid())return true;
 return S.World->OverlapBlockingTestByChannel(Center,FQuat::Identity,S.Channel,Shape,S.Query,S.Response);
}
static bool TO_FGSupport(FTOFloorGraph& S,const FVector& Where,FTOFloorNode& Out)
{
 const double Band=S.Step+S.R*2+S.Eps;
 FHitResult Center;if(!TO_FGTrace(S,Where+FVector(0,0,Band),Where-FVector(0,0,Band),Center)||Center.bStartPenetrating||Center.ImpactNormal.Z<S.Slope)return false;
 const double Floor=Center.ImpactPoint.Z,Correction=S.R*(1.0/FMath::Max(.01,(double)Center.ImpactNormal.Z)-1.0);
 double High=Floor,Low=Floor;
 for(const FVector2D& Offset:{FVector2D(S.R,0),FVector2D(-S.R,0),FVector2D(0,S.R),FVector2D(0,-S.R)}){
  FVector P(Where.X+Offset.X,Where.Y+Offset.Y,Floor);FHitResult Hit;
  if(!TO_FGTrace(S,P+FVector(0,0,Band),P-FVector(0,0,Band),Hit)||Hit.bStartPenetrating||Hit.ImpactNormal.Z<S.Slope)return false;
  High=FMath::Max(High,(double)Hit.ImpactPoint.Z);Low=FMath::Min(Low,(double)Hit.ImpactPoint.Z);
 }
 const double Spread=FMath::Max(S.Step,2*S.R*FMath::Sqrt(FMath::Max(0.0,1/(S.Slope*S.Slope)-1)));
 if(High-Low>Spread+S.Eps)return false;
 Out.Point=FVector(Where.X,Where.Y,Floor+Correction);Out.ClearZ=FMath::Max(High,Out.Point.Z);
 return !TO_FGOverlap(S,FVector(Where.X,Where.Y,Out.ClearZ+S.H+S.Eps),FCollisionShape::MakeCapsule((float)S.R,(float)S.H));
}
static bool TO_FGWalk(FTOFloorGraph& S,const FTOFloorNode& A,const FTOFloorNode& B)
{
 const int32 Count=FMath::Clamp(FMath::CeilToInt(FVector::Dist2D(A.Point,B.Point)/FMath::Max(1.0,S.R*.5)),1,16);
 FTOFloorNode Previous=A;
 for(int32 I=1;I<=Count;++I){
  FTOFloorNode Next;if(!TO_FGSupport(S,FMath::Lerp(A.Point,B.Point,(double)I/Count),Next)||FMath::Abs(Next.Point.Z-Previous.Point.Z)>S.Step+S.Eps)return false;
  const double Z=FMath::Max(Previous.ClearZ,Next.ClearZ)+S.H+S.Eps;FHitResult Hit;
  if(!S.Use())return false;
  if(S.World->SweepSingleByChannel(Hit,FVector(Previous.Point.X,Previous.Point.Y,Z),FVector(Next.Point.X,Next.Point.Y,Z),FQuat::Identity,S.Channel,FCollisionShape::MakeCapsule((float)S.R,(float)S.H),S.Query,S.Response))return false;
  Previous=Next;
 }
 return FMath::Abs(Previous.Point.Z-B.Point.Z)<=S.Step+S.Eps;
}
static double TO_FGFlight(const FTOFloorGraph& S,double DZ,double Hold)
{
 const double D=S.J*S.J+2*S.G*(S.J*Hold-DZ);return D>=0?Hold+(S.J+FMath::Sqrt(D))/S.G:0;
}
static bool TO_FGRunout(FTOFloorGraph& S,const FVector& From,const FVector& Direction,double Speed)
{
 if(S.Brake<=0)return false;
 const double Stop=Speed*Speed/(2*S.Brake)+S.R+Speed*.1;
 for(double D=0;D<=Stop+S.Eps;D+=FMath::Max(1.0,S.R*.5)){
  FTOFloorNode P;if(!TO_FGSupport(S,From+Direction*D,P)||FMath::Abs(P.Point.Z-From.Z)>S.Step+S.Eps)return false;
 }
 return true;
}
static bool TO_FGJump(FTOFloorGraph& S,const FVector& From,const FVector& To,double LowSpeed,bool RequireGap)
{
 if(S.J<=0||LowSpeed<=0||To.Z<From.Z-S.Step-S.Eps)return false;
 const FVector Direction=(To-From).GetSafeNormal2D();const double D=FVector::Dist2D(From,To),HighSpeed=FMath::Max(S.Speed,LowSpeed);
 const double ShortTime=TO_FGFlight(S,To.Z-From.Z,0),LongTime=TO_FGFlight(S,To.Z-From.Z,S.HoldUpper);
 if(ShortTime<=0||LongTime<=0||D>HighSpeed*ShortTime*.96||D<HighSpeed*ShortTime*.45)return false;

 // Every possible landing between measured current speed and allowed maximum must be supported.
 const double MinLanding=LowSpeed*ShortTime,MaxLanding=HighSpeed*LongTime;
 bool Gap=false;
 for(double Distance=0;Distance<MinLanding;Distance+=FMath::Max(1.0,S.R)){
  FTOFloorNode Test;if(!TO_FGSupport(S,From+Direction*Distance,Test))Gap=true;
 }
 if(RequireGap&&!Gap)return false;
 for(double Distance=MinLanding;Distance<=MaxLanding+S.Eps;Distance+=FMath::Max(1.0,S.R*.5)){
  FTOFloorNode Test;FVector Expected=From+Direction*Distance;Expected.Z=To.Z;
  if(!TO_FGSupport(S,Expected,Test)||FMath::Abs(Test.Point.Z-To.Z)>S.Step*.5+S.Eps)return false;
 }
 FTOFloorNode Last;FVector End=From+Direction*MaxLanding;End.Z=To.Z;if(!TO_FGSupport(S,End,Last)||FMath::Abs(Last.Point.Z-To.Z)>S.Step*.5+S.Eps)return false;
 if(!TO_FGRunout(S,Last.Point,Direction,HighSpeed))return false;
 // Conservative boxes cover the complete capsule envelope over speed/hold uncertainty.
 for(int32 Segment=0;Segment<16;++Segment){
  FBox Envelope(ForceInit);
  for(int32 Boundary=0;Boundary<2;++Boundary)for(int32 Fast=0;Fast<2;++Fast)for(int32 Held=0;Held<2;++Held){
   const double Hold=Held?S.HoldUpper:0,Time=(Held?LongTime:ShortTime)*(Segment+Boundary)/16.0;
   const double Falling=FMath::Max(0.0,Time-Hold),Height=S.J*Time-.5*S.G*Falling*Falling;
   Envelope+=From+Direction*(Time*(Fast?HighSpeed:LowSpeed))+FVector(0,0,S.H+S.Eps+Height);
  }
  Envelope.Min-=FVector(S.R,S.R,S.H);Envelope.Max+=FVector(S.R,S.R,S.H+S.G*FMath::Square(LongTime/16)*.125);
  if(TO_FGOverlap(S,Envelope.GetCenter(),FCollisionShape::MakeBox(Envelope.GetExtent())))return false;
 }
 return S.Error.IsEmpty();
}
void UGameObserveSubsystem::ResetFloorGraph(APlayerController* PC,bool WorldLost)
{
 bFloorGraphWorldLost=WorldLost;
 if(!FloorGraph.IsValid())return;
 APlayerController* Owner=FloorGraph->Controller.IsValid()?FloorGraph->Controller.Get():PC;
 for(const FName Key:{FName(TEXT("W")),FloorGraph->JumpKey,FloorGraph->SprintKey})if(!Key.IsNone()){
  if(Owner)SetKey(Owner,Key,false);else HeldKeys.Remove(Key);KeyReleaseFrames.Remove(Key);
 }
 FloorGraph.Reset();
}
void UGameObserveSubsystem::TickFloorGraph(UWorld* World,APlayerController* PC)
{
 ACharacter* Hero=PC?Cast<ACharacter>(PC->GetPawn()):nullptr;UCharacterMovementComponent* Move=Hero?Hero->GetCharacterMovement():nullptr;UCapsuleComponent* Capsule=Hero?Hero->GetCapsuleComponent():nullptr;
 if(!Hero||!Move||!Capsule||Move->HasCustomGravity()||Capsule->GetUpVector().Z<.999||!Capsule->IsQueryCollisionEnabled()){FinishGoal(PC,false,TEXT("floor_graph_requires_upright_character"));return;}
 FVector Target;AActor* Actor=nullptr;FString Desc;
 if(GoalSpec->HasField(TEXT("at"))){if(!ResolvePoint(World,GoalSpec->TryGetField(TEXT("at")),Target,Desc)){FinishGoal(PC,false,TEXT("invalid_target"));return;}}
 else{const TSharedPtr<FJsonObject>* Obj=nullptr;const auto Selector=GoalSpec->TryGetObjectField(TEXT("target"),Obj)?*Obj:GoalSpec;Actor=ResolveActor(World,Selector,true,nullptr);if(!Actor){if(FloorGraph.IsValid())FinishGoal(PC,false,TEXT("floor_graph_target_gone"));return;}Target=Actor->GetActorLocation();GoalActor=Actor;bGoalSawTarget=true;}
 if(Target.ContainsNaN()||Hero->GetActorLocation().ContainsNaN()){FinishGoal(PC,false,TEXT("floor_graph_invalid_position"));return;}
 const double Radius=GoalSpec->HasField(TEXT("radius"))?GoalSpec->GetNumberField(TEXT("radius")):150;
 if(!FloorGraph.IsValid()){
  FloorGraph=MakeShared<FTOFloorGraph>();auto& S=*FloorGraph;S.World=World;S.Hero=Hero;S.Controller=PC;S.TargetActor=Actor;S.Target=Target;S.Radius=Radius;S.Began=Frame;S.LastMove=Frame;S.LastPosition=Hero->GetActorLocation();
  S.R=Capsule->GetScaledCapsuleRadius();S.H=Capsule->GetScaledCapsuleHalfHeight();S.Step=Move->MaxStepHeight;S.Slope=Move->GetWalkableFloorZ();S.G=-Move->GetGravityZ();S.J=Move->JumpZVelocity;S.Speed=Move->GetMaxSpeed();S.Brake=Move->BrakingDecelerationWalking;S.Eps=FMath::Max(1.0,S.R*.05);S.HoldUpper=FMath::Min((double)Hero->JumpMaxHoldTime,2.0*World->GetDeltaSeconds());
  FString Key;if(GoalSpec->TryGetStringField(TEXT("jump_key"),Key))S.JumpKey=FName(*TO_CanonicalGoalKey(Key));if(GoalSpec->TryGetStringField(TEXT("sprint_key"),Key))S.SprintKey=FName(*TO_CanonicalGoalKey(Key));
  if(!FMath::IsFinite(S.R)||!FMath::IsFinite(S.H)||!FMath::IsFinite(S.Step)||!FMath::IsFinite(S.Slope)||!FMath::IsFinite(S.G)||!FMath::IsFinite(S.Speed)||!FMath::IsFinite(S.Brake)||!FMath::IsFinite(S.J)||S.R<=0||S.H<S.R||S.Step<0||S.Slope<=0||S.Slope>1||S.G<=0||S.Speed<=0||S.Brake<0||S.J<0){FinishGoal(PC,false,TEXT("floor_graph_invalid_physics"));return;}
  S.Query.AddIgnoredActor(Hero);TArray<AActor*> Attached;Hero->GetAttachedActors(Attached);if(Attached.Num()>128){FinishGoal(PC,false,TEXT("floor_graph_ignore_budget"));return;}for(AActor* A:Attached)S.Query.AddIgnoredActor(A);S.Channel=Capsule->GetCollisionObjectType();S.Response=FCollisionResponseParams(Capsule->GetCollisionResponseToChannels());
  SetKey(PC,FName(TEXT("W")),false);if(!S.SprintKey.IsNone())SetKey(PC,S.SprintKey,true);
 }
 if(!FloorGraph.IsValid())return;
 const auto Keep=FloorGraph;auto& S=*Keep;
 auto Live=[&](){return FloorGraph==Keep&&bGoalActive&&IsValid(PC)&&PC->GetPawn()==Hero&&S.World.Get()==World&&!World->bIsTearingDown;};
 if(S.World.Get()!=World||S.Hero.Get()!=Hero||S.Controller.Get()!=PC){FinishGoal(PC,false,TEXT("floor_graph_context_changed"));return;}
 if(!S.Error.IsEmpty()){FinishGoal(PC,false,S.Error);return;}
 if(Frame-S.Began<3)return;
 const FVector Feet=Hero->GetActorLocation()-FVector(0,0,S.H);
 if(S.Phase==0){
  S.Start=Feet;S.Speed=Move->GetMaxSpeed();S.Margin=FMath::Max(S.R*4,S.Speed*TO_FGFlight(S,0,0)*.5);S.Spacing=FMath::Max(S.R*2,FVector::Dist2D(Feet,Target)/32);
  if(!FMath::IsFinite(S.Margin)||!FMath::IsFinite(S.Spacing)||S.Spacing<=0){FinishGoal(PC,false,TEXT("floor_graph_node_budget"));return;}
  S.MinX=FMath::Min(Feet.X,Target.X)-S.Margin;S.MinY=FMath::Min(Feet.Y,Target.Y)-S.Margin;
  const double CellsX=(FMath::Abs(Feet.X-Target.X)+S.Margin*2)/S.Spacing+2,CellsY=(FMath::Abs(Feet.Y-Target.Y)+S.Margin*2)/S.Spacing+2;if(!FMath::IsFinite(CellsX)||!FMath::IsFinite(CellsY)||CellsX*CellsY>1024){FinishGoal(PC,false,TEXT("floor_graph_node_budget"));return;}
  S.NX=FMath::CeilToInt((FMath::Abs(Feet.X-Target.X)+S.Margin*2)/S.Spacing)+1;S.NY=FMath::CeilToInt((FMath::Abs(Feet.Y-Target.Y)+S.Margin*2)/S.Spacing)+1;
  if(S.NX<=0||S.NY<=0||S.NX*S.NY>1024){FinishGoal(PC,false,TEXT("floor_graph_node_budget"));return;}
  S.Cells.SetNum(S.NX*S.NY);S.Top=FMath::Max(Feet.Z,Target.Z)+S.J*S.J/(2*S.G)+2*S.H;S.Bottom=FMath::Min(Feet.Z,Target.Z)-S.Step-2*S.H;S.Phase=1;
 }
 if(S.Phase==1){
  for(int32 Work=0;Work<4&&S.SampleCell<S.Cells.Num();++Work,++S.SampleCell){
   const double X=S.MinX+(S.SampleCell%S.NX)*S.Spacing,Y=S.MinY+(S.SampleCell/S.NX)*S.Spacing;double Top=S.Top;
   for(int32 Layer=0;Layer<4&&Top>S.Bottom;++Layer){FHitResult Hit;if(!TO_FGTrace(S,FVector(X,Y,Top),FVector(X,Y,S.Bottom),Hit))break;const double Z=Hit.ImpactPoint.Z;Top=Z-2*S.H-S.Eps;FTOFloorNode Node;
    if(Hit.ImpactNormal.Z<S.Slope||!TO_FGSupport(S,FVector(X,Y,Z),Node))continue;
    if(S.Nodes.Num()>=1024){S.Error=TEXT("floor_graph_node_budget");break;}Node.Cell=S.SampleCell;S.Cells[S.SampleCell].Add(S.Nodes.Add(MoveTemp(Node)));
   }
  }
  if(S.SampleCell<S.Cells.Num())return;S.Phase=2;
 }
 if(S.Phase==2){
  if(S.EdgeNode<S.Nodes.Num()){
   const int32 From=S.EdgeNode++;const FTOFloorNode A=S.Nodes[From];const int32 X=A.Cell%S.NX,Y=A.Cell/S.NX;TArray<FTOFloorEdge> Edges;
   for(int32 DY=-1;DY<=1;++DY)for(int32 DX=-1;DX<=1;++DX){if(!DX&&!DY)continue;bool Gap=false;TArray<int32> Jumps;const int32 Limit=FMath::Min(16,FMath::FloorToInt(S.Speed*TO_FGFlight(S,0,0)/S.Spacing));
    for(int32 N=1;N<=FMath::Max(1,Limit);++N){const int32 CX=X+DX*N,CY=Y+DY*N;if(CX<0||CY<0||CX>=S.NX||CY>=S.NY)break;const auto& Column=S.Cells[CY*S.NX+CX];if(Column.IsEmpty()){Gap=true;continue;}
     bool Walked=false;for(int32 To:Column){if(To==From)continue;const auto& B=S.Nodes[To];if(N==1&&TO_FGWalk(S,A,B)){Edges.Add({To,false,FVector::Dist(A.Point,B.Point)});Walked=true;}if(Gap)Jumps.Add(To);}if(N==1&&!Walked)Gap=true;
    }
    Jumps.Sort([&](int32 L,int32 R){return FVector::DistSquared(S.Nodes[L].Point,A.Point)>FVector::DistSquared(S.Nodes[R].Point,A.Point);});int32 Tried=0;
    for(int32 To:Jumps){if(++Tried>2)break;if(TO_FGJump(S,A.Point,S.Nodes[To].Point,S.Speed,true)){Edges.Add({To,true,FVector::Dist(A.Point,S.Nodes[To].Point)+S.Speed*TO_FGFlight(S,0,0)});break;}}
   }
   S.Nodes[From].Edges=MoveTemp(Edges);return;
  }
  double Best=1e30;for(int32 I=0;I<S.Nodes.Num();++I){double D=FVector::Dist2D(S.Start,S.Nodes[I].Point);if(D<Best&&FMath::Abs(S.Start.Z-S.Nodes[I].Point.Z)<=S.Step+S.Eps){FTOFloorNode Start;Start.Point=S.Start;Start.ClearZ=S.Start.Z;if(TO_FGWalk(S,Start,S.Nodes[I])){Best=D;S.StartNode=I;}}}
  if(S.StartNode==INDEX_NONE){FinishGoal(PC,false,TEXT("floor_graph_start_unavailable"));return;}
  S.Distance.Init(1e30,S.Nodes.Num());S.Parent.Init(INDEX_NONE,S.Nodes.Num());S.ParentJump.Init(false,S.Nodes.Num());S.Closed.Init(false,S.Nodes.Num());S.Distance[S.StartNode]=0;S.Phase=3;
 }
 if(S.Phase==3){
  double TargetLayer=1e30;for(const auto& Node:S.Nodes)if(FVector::Dist2D(Node.Point,Target)<=S.Radius+S.Spacing)TargetLayer=FMath::Min(TargetLayer,FMath::Abs(Node.Point.Z+S.H-Target.Z));
  for(int32 Work=0;Work<32;++Work){int32 Best=INDEX_NONE;double Cost=1e30;for(int32 I=0;I<S.Nodes.Num();++I)if(!S.Closed[I]&&S.Distance[I]<Cost){Cost=S.Distance[I];Best=I;}if(Best==INDEX_NONE){FinishGoal(PC,false,TEXT("floor_graph_no_path"));return;}
   S.Closed[Best]=true;const auto& N=S.Nodes[Best];if(FVector::Dist2D(N.Point,Target)<=S.Radius+S.Spacing&&FMath::Abs(N.Point.Z+S.H-Target.Z)<=TargetLayer+S.Eps){S.GoalNode=Best;break;}
   for(const auto& Edge:N.Edges)if(S.Distance[Best]+Edge.Cost<S.Distance[Edge.To]){S.Distance[Edge.To]=S.Distance[Best]+Edge.Cost;S.Parent[Edge.To]=Best;S.ParentJump[Edge.To]=Edge.Jump;}
  }
  if(S.GoalNode==INDEX_NONE)return;for(int32 I=S.GoalNode;I!=INDEX_NONE;I=S.Parent[I]){S.Route.Insert(I,0);S.RouteJump.Insert(S.ParentJump[I],0);}S.Phase=4;S.RouteIndex=0;S.LastMove=Frame;S.LastPosition=Hero->GetActorLocation();
  auto Row=MakeShared<FJsonObject>();Row->SetStringField(TEXT("t"),TEXT("bot_nav"));Row->SetStringField(TEXT("src"),TEXT("bot"));Row->SetStringField(TEXT("action"),TEXT("floor_graph_plan"));Row->SetNumberField(TEXT("nodes"),S.Nodes.Num());Row->SetNumberField(TEXT("queries"),S.Queries);Row->SetNumberField(TEXT("waypoints"),S.Route.Num());Row->SetNumberField(TEXT("frame"),Frame);WriteLine(ToJson(Row));
 }
 if(!S.Error.IsEmpty()){FinishGoal(PC,false,S.Error);return;}
 if(S.TargetActor.Get()!=Actor||FVector::Dist(S.Target,Target)>S.R*2){FinishGoal(PC,false,TEXT("floor_graph_target_moved"));return;}
 if(FVector::DistSquared(Hero->GetActorLocation(),S.LastPosition)>FMath::Square(S.R*.15)){S.LastMove=Frame;S.LastPosition=Hero->GetActorLocation();}
 if(Frame-S.LastMove>120){FinishGoal(PC,false,TEXT("floor_graph_no_progress"));return;}
 const auto& Goal=S.Nodes[S.GoalNode];const double HeightTolerance=FMath::Max(S.Eps*3,FMath::Min(S.Step*.25,S.R*.25));
 if(Move->IsMovingOnGround()&&FVector::Dist2D(Feet,Target)<=S.Radius&&FMath::Abs(Feet.Z-Goal.Point.Z)<=HeightTolerance){FinishGoal(PC,true,TEXT("reached"));return;}
 auto Steer=[&](const FVector& Point){FVector Eye;FRotator View;PC->GetPlayerViewPoint(Eye,View);FVector Aim(Point.X,Point.Y,Eye.Z);GoalAim(PC,Aim);return Live()&&FMath::Abs(FMath::FindDeltaAngleDegrees(PC->GetControlRotation().Yaw,(Point-Feet).Rotation().Yaw))<12;};
 if(S.Phase==5){
  if(Hero->GetVelocity().Z>1)S.SawRise=true;
  if(!S.SawRise&&Frame-S.JumpFrame>=2){FinishGoal(PC,false,TEXT("floor_graph_jump_unresponsive"));return;}
  if(S.SawRise&&Move->IsMovingOnGround()&&Frame-S.JumpFrame>3){SetKey(PC,FName(TEXT("W")),false);S.JumpArmed=false;S.Phase=4;
   while(S.RouteIndex<S.Route.Num()&&FVector::DotProduct(S.Nodes[S.Route[S.RouteIndex]].Point-Feet,S.FlightDirection)<S.R)++S.RouteIndex;
  }else{GoalAim(PC,Hero->GetActorLocation()+S.FlightDirection*1000+FVector(0,0,Hero->BaseEyeHeight));if(Live())SetKey(PC,FName(TEXT("W")),true);return;}
 }
 while(S.RouteIndex<S.Route.Num()&&!S.RouteJump[S.RouteIndex]&&FVector::Dist2D(Feet,S.Nodes[S.Route[S.RouteIndex]].Point)<=FMath::Max(S.R*.75,S.Speed/30))++S.RouteIndex;
 if(S.RouteIndex>=S.Route.Num()){
  FTOFloorNode From,To;if(!TO_FGSupport(S,Feet,From)||!TO_FGSupport(S,FVector(Target.X,Target.Y,Goal.Point.Z),To)||!TO_FGWalk(S,From,To)){FinishGoal(PC,false,TEXT("floor_graph_final_unavailable"));return;}
  const bool Aligned=Steer(Target);if(Live())SetKey(PC,FName(TEXT("W")),Aligned);return;
 }
 const auto& Next=S.Nodes[S.Route[S.RouteIndex]];
 if(S.RouteJump[S.RouteIndex]){
  const auto& From=S.Nodes[S.Route[S.RouteIndex-1]];
  if(!S.JumpArmed&&FVector::Dist2D(Feet,From.Point)>S.R*.75){const bool Aligned=Steer(From.Point);if(Live())SetKey(PC,FName(TEXT("W")),Aligned);return;}
  S.JumpArmed=true;const FVector Dir=(Next.Point-From.Point).GetSafeNormal2D();const bool Aligned=Steer(Feet+Dir*1000);if(!Live())return;SetKey(PC,FName(TEXT("W")),Aligned);if(!Aligned||!Live())return;
  const double Actual=FMath::Max(0.0,FVector::DotProduct(Hero->GetVelocity(),Dir));
  FTOFloorNode Takeoff;if(!TO_FGSupport(S,Feet,Takeoff)){FinishGoal(PC,false,TEXT("floor_graph_takeoff_unavailable"));return;}
  if(Actual<FMath::Max(S.R*4,S.Speed*.35))return;
  if(!TO_FGJump(S,Feet,Next.Point,Actual,true))return;
  GoalInput(PC,S.JumpKey,1);if(!Live())return;S.JumpFrame=Frame;S.SawRise=false;S.FlightDirection=Dir;S.Phase=5;return;
 }
 FTOFloorNode Current,LiveNode;if(!TO_FGSupport(S,Feet,Current)||!TO_FGSupport(S,Next.Point,LiveNode)||!TO_FGWalk(S,Current,LiveNode)){FinishGoal(PC,false,TEXT("floor_graph_edge_changed"));return;}
 const bool Aligned=Steer(Next.Point);if(Live())SetKey(PC,FName(TEXT("W")),Aligned);
}
