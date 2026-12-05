#include "GameObserveSubsystem.h"
#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/Character.h"
#include "GameFramework/PawnMovementComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/AudioComponent.h"
#include "Animation/AnimInstance.h"
#include "Blueprint/UserWidget.h"
#include "Blueprint/WidgetTree.h"
#include "Components/TextBlock.h"
#include "Components/Button.h"
#include "Components/Image.h"
#include "Components/Widget.h"
#include "EnhancedInputSubsystems.h"
#include "InputAction.h"
#include "EngineUtils.h"
#include "UnrealClient.h"
#include "InputKeyEventArgs.h"
#include "Framework/Application/SlateApplication.h"   // [VERSION 13] slate key / mouse_move steps
#include "Dom/JsonObject.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonWriter.h"
#include "Serialization/JsonSerializer.h"
#include "Misc/FileHelper.h"
#include "Misc/CommandLine.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformFileManager.h"
#include "HAL/PlatformTime.h"
#include "UObject/UObjectIterator.h"
#include "Camera/CameraActor.h"
#include "Framework/Application/SlateApplication.h"
#include "Widgets/SWindow.h"
#include "Widgets/Text/STextBlock.h"
#include "Internationalization/Regex.h"
#include "NavigationSystem.h"
#include "NavigationPath.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/DamageType.h"
#include "Kismet/GameplayStatics.h"
#include "Engine/SceneCapture2D.h"
#include "ShaderCompiler.h"
#include "ContentStreaming.h"
#if WITH_EDITOR
#include "AssetCompilingManager.h"
#include "TextureCompiler.h"
#endif
#include "Components/CapsuleComponent.h"
#include "GameFramework/PhysicsVolume.h"
#include "Engine/OverlapResult.h"
#include "Components/SceneCaptureComponent2D.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Engine/BlueprintGeneratedClass.h"
#include "Engine/SkinnedAsset.h"
#include "ReferenceSkeleton.h"
#include "Animation/AnimMontage.h"
#include "Animation/AnimationAsset.h"
#include "Animation/AnimSingleNodeInstance.h"
#include "ImageUtils.h"
#include "TextureResource.h"
#include "Misc/Paths.h"
#include "Misc/EngineVersionComparison.h"
#include "UObject/UnrealType.h"
#include "GameFramework/SaveGame.h"
#include "Misc/Base64.h"
#include "GameObserveWidgetGeometry.inl"
#include "GameObserveUIRow.inl"
#include "GameObserveBodyAim.inl"
#include "GameObserveCombatSpatial.inl"
#include "GoalKey.inl"
#include "GameObserveTextInput.inl"
#include "GameObserveRoles.inl"
#include "GameObserveDamageDelegates.inl"


static void TO_ClickAtViewport(const FVector2D& ViewportPx, const FKey& Button = EKeys::LeftMouseButton)
{
	if (!FSlateApplication::IsInitialized() || !GEngine || !GEngine->GameViewport) return;
	TSharedPtr<SWindow> Win = GEngine->GameViewport->GetWindow();
	const FVector2D Origin = Win.IsValid() ? Win->GetPositionInScreen() : FVector2D::ZeroVector;
	const FVector2D Pos = Origin + ViewportPx;
	FSlateApplication& App = FSlateApplication::Get();
	App.SetCursorPos(Pos);
	FPointerEvent Move(0, Pos, Pos, TSet<FKey>(), EKeys::Invalid, 0.f, FModifierKeysState());
	App.ProcessMouseMoveEvent(Move);
	FPointerEvent Down(0, Pos, Pos, TSet<FKey>({Button}), Button, 0.f, FModifierKeysState());
	App.ProcessMouseButtonDownEvent(Win.IsValid() ? Win->GetNativeWindow() : nullptr, Down);
	FPointerEvent Up(0, Pos, Pos, TSet<FKey>(), Button, 0.f, FModifierKeysState());
	App.ProcessMouseButtonUpEvent(Up);
}


// A text is screen-space UI only if its outermost owning UserWidget is in the viewport (widget components never are).
static bool TO_IsScreenSpace(UWidget* W)
{
	UUserWidget* Root = nullptr;
	for (UObject* O = W; O; O = O->GetOuter()) if (UUserWidget* UW = Cast<UUserWidget>(O)) Root = UW;
	if (!Root) return false;
	// walk up nested user widgets through the widget tree parents as well
	for (int32 Guard = 0; Guard < 16; ++Guard)
	{
		UWidget* Parent = Root->GetParent();
		UUserWidget* Up = Parent ? Parent->GetTypedOuter<UUserWidget>() : nullptr;
		if (!Up || Up == Root) break;
		Root = Up;
	}
	return Root->IsInViewport();
}

static TArray<TSharedPtr<FJsonValue>> TO_Tags(const AActor* A);
static bool TO_IsVehicle(APawn* P);
static TSharedPtr<FJsonObject> TO_LegPose(APawn* P);

static FString ToJson(const TSharedRef<FJsonObject>& J)
{
	FString S;
	auto W = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&S);
	FJsonSerializer::Serialize(J, W);
	return S;
}

static bool TO_IsGoalScreenSpace(UWidget* Widget)
{
 if(TO_IsScreenSpace(Widget))return true;
 if(!Widget||!Widget->GetCachedWidget().IsValid()||!FSlateApplication::IsInitialized())return false;
 const auto Window=FSlateApplication::Get().FindWidgetWindow(Widget->GetCachedWidget().ToSharedRef());
 return Window.IsValid()&&Window->IsVisible()&&!Window->IsVirtualWindow();
}
static void TO_VisibleGoalTexts(UWorld* World,TArray<TPair<FString,FString>>& Out)
{
 Out.Reset();
 for(TObjectIterator<UTextBlock> It;It;++It) {
  UTextBlock* T=*It;if(!T||T->GetWorld()!=World||!T->IsVisible()||!TO_IsGoalScreenSpace(T)||!T->GetCachedWidget().IsValid())continue;
  const FVector2D Size=T->GetCachedGeometry().GetAbsoluteSize();if(Size.X<1||Size.Y<1)continue;
  bool Shown=true;float Alpha=T->GetRenderOpacity()*T->GetColorAndOpacity().GetSpecifiedColor().A;
  for(UWidget* A=T->GetParent();A;A=A->GetParent()){if(!A->IsVisible())Shown=false;Alpha*=A->GetRenderOpacity();}
  for(UObject* O=T->GetOuter();O;O=O->GetOuter())if(UUserWidget* U=Cast<UUserWidget>(O)){if(!U->IsVisible())Shown=false;Alpha*=U->GetRenderOpacity();}
  if(!Shown||Alpha<=.05f)continue;
  const FString Text=T->GetText().ToString();Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)T,*Text),Text);
 }
 TArray<FTO_WidgetGeometry> Geometry;TO_CollectWidgetGeometry(World,World?World->GetFirstPlayerController():nullptr,Geometry);
 for(const auto& Item:Geometry)if(!Item.Text.IsEmpty()&&(Item.Kind==TEXT("rich_text")||Item.Space==TEXT("world")))Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)Item.Widget,*Item.Text),Item.Text);
 if(!FSlateApplication::IsInitialized())return;
 // Native Slate tooltips (including SetToolTipText) have no viewport UUserWidget.
 int32 Budget=10000;
 TFunction<void(TSharedRef<SWidget>)> Visit=[&](TSharedRef<SWidget> Widget) {
  if(--Budget<0||!Widget->GetVisibility().IsVisible())return;
  if(Widget->GetType()==FName(TEXT("STextBlock"))){const auto TextWidget=StaticCastSharedRef<STextBlock>(Widget);const FString Text=TextWidget->GetText().ToString();if(!Text.IsEmpty())Out.Emplace(FString::Printf(TEXT("slate:%p:%s"),(void*)&Widget.Get(),*Text),Text);}
  if(FChildren* Children=Widget->GetChildren())for(int32 Index=0;Index<Children->Num()&&Budget>0;++Index)Visit(Children->GetChildAt(Index));
 };
 TFunction<void(TSharedRef<SWindow>)> WindowVisit=[&](TSharedRef<SWindow> Window){if(!Window->IsVisible()||Window->IsVirtualWindow())return;if(Window->GetType()==EWindowType::ToolTip)Visit(Window);for(const auto& Child:Window->GetChildWindows())WindowVisit(Child);};
 for(const auto& Window:FSlateApplication::Get().GetTopLevelWindows())WindowVisit(Window);
}

static void TO_VisibleGoalTextsEligible(UWorld* World,TArray<TPair<FString,FString>>& Out)
{
 Out.Reset();
 for(TObjectIterator<UTextBlock> It;It;++It) {
  UTextBlock* T=*It;if(!T||T->GetWorld()!=World||!T->IsVisible()||!TO_IsGoalScreenSpace(T)||!T->GetCachedWidget().IsValid())continue;
  const FVector2D Size=T->GetCachedGeometry().GetAbsoluteSize();if(Size.X<1||Size.Y<1)continue;
  bool Shown=true;float Alpha=T->GetRenderOpacity()*T->GetColorAndOpacity().GetSpecifiedColor().A;
  for(UWidget* A=T->GetParent();A;A=A->GetParent()){if(!A->IsVisible())Shown=false;Alpha*=A->GetRenderOpacity();}
  for(UObject* O=T->GetOuter();O;O=O->GetOuter())if(UUserWidget* U=Cast<UUserWidget>(O)){if(!U->IsVisible())Shown=false;Alpha*=U->GetRenderOpacity();}
  if(!Shown||Alpha<=.05f)continue;
  const FString Text=T->GetText().ToString();Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)T,*Text),Text);
 }
 TArray<FTO_WidgetGeometry> Geometry;if(!TO_CollectWidgetGeometryEligible(World,World?World->GetFirstPlayerController():nullptr,Geometry)){Out.Reset();return;}
 for(const auto& Item:Geometry)if(!Item.Text.IsEmpty()&&(Item.Kind==TEXT("rich_text")||Item.Space==TEXT("world")))Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)Item.Widget,*Item.Text),Item.Text);
 if(!FSlateApplication::IsInitialized())return;
 // Native Slate tooltips (including SetToolTipText) have no viewport UUserWidget.
 int32 Budget=10000;
 TFunction<void(TSharedRef<SWidget>)> Visit=[&](TSharedRef<SWidget> Widget) {
  if(--Budget<0||!Widget->GetVisibility().IsVisible())return;
  if(Widget->GetType()==FName(TEXT("STextBlock"))){const auto TextWidget=StaticCastSharedRef<STextBlock>(Widget);const FString Text=TextWidget->GetText().ToString();if(!Text.IsEmpty())Out.Emplace(FString::Printf(TEXT("slate:%p:%s"),(void*)&Widget.Get(),*Text),Text);}
  if(FChildren* Children=Widget->GetChildren())for(int32 Index=0;Index<Children->Num()&&Budget>0;++Index)Visit(Children->GetChildAt(Index));
 };
 TFunction<void(TSharedRef<SWindow>)> WindowVisit=[&](TSharedRef<SWindow> Window){if(!Window->IsVisible()||Window->IsVirtualWindow())return;if(Window->GetType()==EWindowType::ToolTip)Visit(Window);for(const auto& Child:Window->GetChildWindows())WindowVisit(Child);};
 for(const auto& Window:FSlateApplication::Get().GetTopLevelWindows())WindowVisit(Window);
}

static bool TO_VisibleGoalTextsEligibleChecked(UWorld* World,TArray<TPair<FString,FString>>& Out)
{
 Out.Reset();
 if(!World||!World->GetFirstPlayerController()||!GEngine||!GEngine->GameViewport||!FSlateApplication::IsInitialized())return false;
 FVector2D ViewSize;GEngine->GameViewport->GetViewportSize(ViewSize);if(ViewSize.X<=0||ViewSize.Y<=0)return false;
 for(TObjectIterator<UTextBlock> It;It;++It) {
  UTextBlock* T=*It;if(!T||T->GetWorld()!=World||!T->IsVisible()||!TO_IsGoalScreenSpace(T)||!T->GetCachedWidget().IsValid())continue;
  const FVector2D Size=T->GetCachedGeometry().GetAbsoluteSize();if(Size.X<1||Size.Y<1)continue;
  bool Shown=true;float Alpha=T->GetRenderOpacity()*T->GetColorAndOpacity().GetSpecifiedColor().A;
  for(UWidget* A=T->GetParent();A;A=A->GetParent()){if(!A->IsVisible())Shown=false;Alpha*=A->GetRenderOpacity();}
  for(UObject* O=T->GetOuter();O;O=O->GetOuter())if(UUserWidget* U=Cast<UUserWidget>(O)){if(!U->IsVisible())Shown=false;Alpha*=U->GetRenderOpacity();}
  if(!Shown||Alpha<=.05f)continue;
  const FString Text=T->GetText().ToString();Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)T,*Text),Text);
 }
 TArray<FTO_WidgetGeometry> Geometry;if(!TO_CollectWidgetGeometryEligible(World,World?World->GetFirstPlayerController():nullptr,Geometry)){Out.Reset();return false;}
 for(const auto& Item:Geometry)if(!Item.Text.IsEmpty()&&(Item.Kind==TEXT("rich_text")||Item.Space==TEXT("world")))Out.Emplace(FString::Printf(TEXT("%p:%s"),(void*)Item.Widget,*Item.Text),Item.Text);
 if(!FSlateApplication::IsInitialized())return true;
 // Native Slate tooltips (including SetToolTipText) have no viewport UUserWidget.
 int32 Budget=10000;bool Exhausted=false;
 TFunction<void(TSharedRef<SWidget>)> Visit=[&](TSharedRef<SWidget> Widget) {
  if(--Budget<0){Exhausted=true;return;}if(!Widget->GetVisibility().IsVisible())return;
  if(Widget->GetType()==FName(TEXT("STextBlock"))){const auto TextWidget=StaticCastSharedRef<STextBlock>(Widget);const FString Text=TextWidget->GetText().ToString();if(!Text.IsEmpty())Out.Emplace(FString::Printf(TEXT("slate:%p:%s"),(void*)&Widget.Get(),*Text),Text);}
  if(FChildren* Children=Widget->GetChildren())for(int32 Index=0;Index<Children->Num();++Index){if(Budget<=0){Exhausted=true;break;}Visit(Children->GetChildAt(Index));}
 };
 TFunction<void(TSharedRef<SWindow>)> WindowVisit=[&](TSharedRef<SWindow> Window){if(!Window->IsVisible()||Window->IsVirtualWindow())return;if(Window->GetType()==EWindowType::ToolTip)Visit(Window);for(const auto& Child:Window->GetChildWindows())WindowVisit(Child);};
 for(const auto& Window:FSlateApplication::Get().GetTopLevelWindows())WindowVisit(Window);
 if(Exhausted){Out.Reset();return false;}return true;
}

static FString TO_RawScreenText(const FString& Decorated)
{
 int32 Sep=INDEX_NONE; if(!Decorated.FindLastChar(TEXT('|'),Sep))return Decorated; const FString Prefix=Decorated.Left(Sep); if(!Prefix.FindLastChar(TEXT('|'),Sep))return Decorated; return Prefix.Left(Sep);
}

static TSharedPtr<FJsonObject> TO_CloneJson(const TSharedPtr<FJsonObject>& Object)
{
 TSharedPtr<FJsonObject> Copy; const FString S=ToJson(Object.ToSharedRef()); auto Reader=TJsonReaderFactory<>::Create(S); FJsonSerializer::Deserialize(Reader,Copy); return Copy;
}

void UGameObserveSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);
	const TCHAR* Cmd = FCommandLine::Get();
	FString OutPath, TracePath;
	if (FParse::Value(Cmd, TEXT("GameObserveOut="), OutPath))
	{
		// unbuffered handle: every line reaches the OS with one write() (survives a game crash), without the per-line fdatasync
		// that FArchive::Flush does on Linux (hundreds of engine events in one frame would otherwise stall the game thread)
		IPlatformFile& PF = FPlatformFileManager::Get().GetPlatformFile();
		PF.CreateDirectoryTree(*FPaths::GetPath(OutPath));
		OutHandle.Reset(PF.OpenWrite(*OutPath, false, true));
		if (!OutHandle) OutFile.Reset(IFileManager::Get().CreateFileWriter(*OutPath, FILEWRITE_AllowRead));
	}
	FParse::Value(Cmd, TEXT("GameObserveEvery="), ObserveEvery);
	ObserveEvery = FMath::Max(1, ObserveEvery);
	FParse::Value(Cmd, TEXT("GameShotDir="), ShotDir);
	FParse::Value(Cmd, TEXT("GameObserveCensusMax="), CensusMax); CensusMax = FMath::Clamp(CensusMax, 1, 256);
	if (FParse::Value(Cmd, TEXT("GameInputTrace="), TracePath))
	{
		FString Txt;
		if (FFileHelper::LoadFileToString(Txt, *TracePath))
		{
			TArray<TSharedPtr<FJsonValue>> Arr;
			auto R = TJsonReaderFactory<>::Create(Txt);
			if (FJsonSerializer::Deserialize(R, Arr))
				for (auto& V : Arr) if (V->Type == EJson::Object) Trace.Add(V->AsObject());

		}
	}
	FParse::Value(Cmd, TEXT("GameObserveMaxEvents="), MaxEventsPerFrame);
	MaxEventsPerFrame = FMath::Max(16, MaxEventsPerFrame);
	bCompletion = FParse::Param(Cmd, TEXT("GameCompletion"));
	FParse::Value(Cmd, TEXT("GameObserveCensusPriority="), CensusPriority);
	FString ExtraTags;
	if (FParse::Value(Cmd, TEXT("GameObserveTags="), ExtraTags, false))
	{ TArray<FString> P; ExtraTags.ParseIntoArray(P, TEXT(",")); for (const FString& T : P) if (WatchTags.Num() < 32) WatchTags.AddUnique(FName(*T.TrimStartAndEnd())); }
	WorldInitHandle = FWorldDelegates::OnPostWorldInitialization.AddUObject(this, &UGameObserveSubsystem::OnWorldInit);
	WorldCleanupHandle = FWorldDelegates::OnWorldCleanup.AddUObject(this, &UGameObserveSubsystem::OnWorldCleanup);
	LastRealTime = FPlatformTime::Seconds();
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("t"), TEXT("start"));
	J->SetNumberField(TEXT("probe"), 1);
	J->SetNumberField(TEXT("trace_steps"), Trace.Num());
	WriteLine(ToJson(J));
}

void UGameObserveSubsystem::Deinitialize()
{
	if(bDragActive)TickDrag(true);
	UWorld* W = GetGameInstance() ? GetGameInstance()->GetWorld() : nullptr;
	APlayerController* PC = W ? W->GetFirstPlayerController() : nullptr;
	for (const FName K : TArray<FName>(HeldKeys.Array())) SetKey(PC, K, false);
	FlushTrack();
	UnbindWorld();
	FWorldDelegates::OnPostWorldInitialization.Remove(WorldInitHandle);
	FWorldDelegates::OnWorldCleanup.Remove(WorldCleanupHandle);
	TO_ResetRoles(); GTO_DamageDelegates.Reset();
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("t"), TEXT("end"));
	J->SetNumberField(TEXT("frame"), (double)Frame);
	WriteLine(ToJson(J));
	if (OutHandle) { OutHandle->Flush(); OutHandle.Reset(); }
	if (OutFile) { OutFile->Close(); OutFile.Reset(); }
	Super::Deinitialize();
}

UGameObserveSubsystem* UGameObserveSubsystem::Get(const UObject* Ctx)
{
	UWorld* W = GEngine ? GEngine->GetWorldFromContextObject(Ctx, EGetWorldErrorMode::ReturnNull) : nullptr;
	UGameInstance* GI = W ? W->GetGameInstance() : nullptr;
	return GI ? GI->GetSubsystem<UGameObserveSubsystem>() : nullptr;
}

void UGameObserveSubsystem::WriteLine(const FString& Line)
{
	FString L = Line + TEXT("\n");
	FTCHARToUTF8 U(*L);
	if (OutHandle) { OutHandle->Write((const uint8*)U.Get(), U.Length()); return; }
	if (!OutFile) return;
	OutFile->Serialize((void*)U.Get(), U.Length());
	OutFile->Flush();
}

static TSharedPtr<FJsonObject> GGameScenario;
double UGameObserveSubsystem::GetScenarioNumber(FName Key, double Default)
{
	if (!GGameScenario.IsValid())
	{
		GGameScenario = MakeShared<FJsonObject>();
		FString Path, Txt;
		if (FParse::Value(FCommandLine::Get(), TEXT("GameScenario="), Path) && FFileHelper::LoadFileToString(Txt, *Path))
		{ TSharedPtr<FJsonObject> J; auto R = TJsonReaderFactory<>::Create(Txt); if (FJsonSerializer::Deserialize(R, J) && J) GGameScenario = J; }
	}
	double V = Default; GGameScenario->TryGetNumberField(Key.ToString(), V);
	const TSharedPtr<FJsonObject>* Maps=nullptr;
	if(GGameScenario->TryGetObjectField(TEXT("map_overrides"),Maps)&&GEngine) for(const FWorldContext& WC:GEngine->GetWorldContexts()) if(UWorld* World=WC.World()) if(World->IsGameWorld()) {
		const TSharedPtr<FJsonObject>* Override=nullptr;
		if((*Maps)->TryGetObjectField(World->GetMapName(),Override)) {auto Field=(*Override)->TryGetField(Key.ToString());if(Field.IsValid()){if(Field->IsNull())return Default;double PerMap;if(Field->TryGetNumber(PerMap))return PerMap;}} break;
	}
	return V;
}

#include "GameObserveScenarioSetup.inl"

int64 UGameObserveSubsystem::ReportWorldToken(UWorld* World)
{
    if (!World) return 0;
    const TWeakObjectPtr<UWorld> Identity(World);
    if (const int64* Existing = ReportWorldTokens.Find(Identity)) return *Existing;
    const int64 Token = ++NextReportWorldToken;
    ReportWorldTokens.Add(Identity, Token);
    return Token;
}

void UGameObserveSubsystem::RecordReportOrigin(const UObject* Context, FName Key)
{
    UWorld* World = GEngine ? GEngine->GetWorldFromContextObject(Context, EGetWorldErrorMode::ReturnNull) : nullptr;
    auto Origin = MakeShared<FJsonObject>();
    Origin->SetNumberField(TEXT("frame"), (double)Frame);
    Origin->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(World));
    if (World) Origin->SetStringField(TEXT("map"), World->GetMapName());
    ReportOrigins.Add(Key, Origin);
}

void UGameObserveSubsystem::ReportNumber(const UObject* Ctx, FName Key, double Value)
{
	if (UGameObserveSubsystem* S = Get(Ctx))
	{
		S->Numbers.Add(Key, Value);
        S->RecordReportOrigin(Ctx, Key);
		TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("t"), TEXT("report"));
		J->SetNumberField(TEXT("frame"), (double)S->Frame);
		J->SetStringField(TEXT("key"), Key.ToString());
		J->SetNumberField(TEXT("num"), Value);
		S->WriteLine(ToJson(J));
	}
}

void UGameObserveSubsystem::ReportString(const UObject* Ctx, FName Key, const FString& Value)
{
	if (UGameObserveSubsystem* S = Get(Ctx))
	{
		S->Strings.Add(Key, Value);
        S->RecordReportOrigin(Ctx, Key);
		TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("t"), TEXT("report"));
		J->SetNumberField(TEXT("frame"), (double)S->Frame);
		J->SetStringField(TEXT("key"), Key.ToString());
		J->SetStringField(TEXT("str"), Value);
		S->WriteLine(ToJson(J));
	}
}

void UGameObserveSubsystem::ReportEvent(const UObject* Ctx, FName Name, const FString& PayloadJson)
{
	if (UGameObserveSubsystem* S = Get(Ctx))
	{
		TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("t"), TEXT("event"));
		J->SetNumberField(TEXT("frame"), (double)S->Frame);
		J->SetStringField(TEXT("name"), Name.ToString());
		J->SetStringField(TEXT("payload"), PayloadJson);
		if(S->GoalEvents.Num()>=16384)S->GoalEvents.RemoveAt(0,8192); S->GoalEvents.Add(J);
		S->WriteLine(ToJson(J));
	}
}

void UGameObserveSubsystem::Tick(float DeltaTime)
{
	const double Now = FPlatformTime::Seconds();
	if (Frame >= AssetSettleUntil)   // [VERSION 12] settle frames after a long render-asset wait are not measured
		RealFrameMs.Add((float)(FMath::Max(0.0, Now - LastRealTime - AssetWaitSec) * 1000.0));   // [VERSION 10] minus the render-asset wait
	AssetWaitSec = 0.0;
	LastRealTime = Now;
	++Frame;
	SimTime += DeltaTime;
	const double P0 = FPlatformTime::Seconds();
	TickProbe(GetGameInstance() ? GetGameInstance()->GetWorld() : nullptr);
	const double P1 = FPlatformTime::Seconds();
	PlayTrace();
	const double P2 = FPlatformTime::Seconds();
	if (Frame % ObserveEvery == 0) Observe();
	// this plugin's own cost on the game thread (passive part + observation; trace steps excluded)
	const double Cost = (P1 - P0) + (FPlatformTime::Seconds() - P2);
	ProbeSecAccum += Cost; ProbeSecMax = FMath::Max(ProbeSecMax, Cost); ++ProbeFrames;
}

void UGameObserveSubsystem::CollectScreenText(TArray<FString>& Out) const
{
	UWorld* World = GetGameInstance() ? GetGameInstance()->GetWorld() : nullptr;
	for (TObjectIterator<UTextBlock> It; It; ++It)
	{
		UTextBlock* T = *It;
		if (!T || T->GetWorld() != World || !T->GetCachedWidget().IsValid() || !T->IsVisible()) continue;
		const FGeometry& G = T->GetCachedGeometry();
		const FVector2D Sz = G.GetAbsoluteSize();
		if (Sz.X < 1.f || Sz.Y < 1.f) continue;   // laid out
		// must intersect the viewport
		FVector2D VSize(0, 0);
		if (GEngine && GEngine->GameViewport) GEngine->GameViewport->GetViewportSize(VSize);
		const FVector2D Pos = G.GetAbsolutePosition();
		if (VSize.X > 0 && (Pos.X + Sz.X < 0 || Pos.Y + Sz.Y < 0 || Pos.X > VSize.X || Pos.Y > VSize.Y)) continue;
		// effective opacity: own render opacity x text colour alpha x every ancestor's render opacity
		float Alpha = T->GetRenderOpacity() * T->GetColorAndOpacity().GetSpecifiedColor().A;
		for (UWidget* A = T->GetParent(); A; A = A->GetParent()) Alpha *= A->GetRenderOpacity();
		for (UObject* O = T->GetOuter(); O; O = O->GetOuter()) if (UUserWidget* UW = Cast<UUserWidget>(O)) Alpha *= UW->GetRenderOpacity();
		if (Alpha <= 0.05f) continue;
		// every ancestor must be visible too
		bool bShown = true;
		for (UWidget* W = T->GetParent(); W && bShown; W = W->GetParent()) bShown = W->IsVisible();
		if (UUserWidget* UW = T->GetTypedOuter<UUserWidget>()) bShown = bShown && UW->IsVisible();
		if (!bShown) continue;
		if (!TO_IsScreenSpace(T)) continue;   // in-world (3D widget component) text is not on-screen UI
		const FString S = T->GetText().ToString();
		if (!S.IsEmpty()) Out.Add(FString::Printf(TEXT("%s|%d|%.0fx%.0f"), *S, (int32)T->GetFont().Size, Sz.X, Sz.Y));
	}
}

void UGameObserveSubsystem::Observe()
{
	UWorld* World = GetGameInstance() ? GetGameInstance()->GetWorld() : nullptr;
	if (!World) return;
	FlushTrack();
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("t"), TEXT("obs"));
	J->SetNumberField(TEXT("frame"), (double)Frame);
	J->SetNumberField(TEXT("sim"), SimTime);
	J->SetStringField(TEXT("map"), World->GetMapName());

	// reported state snapshot
	TSharedRef<FJsonObject> Rep = MakeShared<FJsonObject>();
	for (auto& KV : Numbers) Rep->SetNumberField(KV.Key.ToString(), KV.Value);
	for (auto& KV : Strings) Rep->SetStringField(KV.Key.ToString(), KV.Value);
	J->SetObjectField(TEXT("reported"), Rep);
    if (bCompletion || bGoalActive)
    {
        auto Origins = MakeShared<FJsonObject>();
        for (const auto& Pair : ReportOrigins) if (Pair.Value.IsValid()) Origins->SetObjectField(Pair.Key.ToString(), Pair.Value);
        J->SetObjectField(TEXT("reported_meta"), Origins);
        J->SetNumberField(TEXT("engine_world_id"), (double)ReportWorldToken(World));
    }


	// independent observation of the player
	if (APlayerController* PC = World->GetFirstPlayerController())
	{
		if (APawn* P = PC->GetPawn())
		{
			TSharedRef<FJsonObject> PJ = MakeShared<FJsonObject>();
			PJ->SetStringField(TEXT("class"), P->GetClass()->GetName());
			const FVector L = P->GetActorLocation(), V = P->GetVelocity();
			PJ->SetArrayField(TEXT("loc"), { MakeShared<FJsonValueNumber>(L.X), MakeShared<FJsonValueNumber>(L.Y), MakeShared<FJsonValueNumber>(L.Z) });
			PJ->SetNumberField(TEXT("speed"), V.Size());
			PJ->SetNumberField(TEXT("fw"), FMath::RoundToDouble(FVector::DotProduct(V, P->GetActorForwardVector())));
			PJ->SetBoolField(TEXT("vehicle"), TO_IsVehicle(P));
			PJ->SetArrayField(TEXT("tags"), TO_Tags(P));
			if (P->IsHidden()) PJ->SetBoolField(TEXT("hidden"), true);
			if (UPawnMovementComponent* M = P->GetMovementComponent()) PJ->SetStringField(TEXT("movement"), M->GetClass()->GetName());
			TArray<AActor*> Att; P->GetAttachedActors(Att, true, true);
			TArray<TSharedPtr<FJsonValue>> AttJ;
			for (AActor* A : Att) if (A) AttJ.Add(MakeShared<FJsonValueString>(A->GetClass()->GetName()));
			PJ->SetArrayField(TEXT("attached"), AttJ);
			if (AActor* Parent = P->GetAttachParentActor()) PJ->SetStringField(TEXT("attached_to"), Parent->GetClass()->GetName());
			TArray<USkeletalMeshComponent*> Skels; P->GetComponents<USkeletalMeshComponent>(Skels);
			int32 Animated = 0;
			for (USkeletalMeshComponent* S : Skels)
				if (S && S->GetSkeletalMeshAsset() && (S->GetAnimInstance() || S->IsPlaying())) ++Animated;
			PJ->SetNumberField(TEXT("skel_meshes"), Skels.Num());
			PJ->SetNumberField(TEXT("skel_animated"), Animated);
			if (TSharedPtr<FJsonObject> LP = TO_LegPose(P)) PJ->SetObjectField(TEXT("legs"), LP);
			J->SetObjectField(TEXT("pawn"), PJ);
		}
	}

	// world population
	int32 Pawns = 0, MovingPawns = 0, AllyPawns = 0, Audio = 0;
	static const FName AllyTag(TEXT("Ally"));
	for (TActorIterator<APawn> It(World); It; ++It)
	{
		++Pawns;
		if (It->GetVelocity().SizeSquared() > 1.f) ++MovingPawns;
		if (It->ActorHasTag(AllyTag)) ++AllyPawns;   // pawns carrying the actor tag `Ally` (e.g. allied soldiers)
	}
	for (TObjectIterator<UAudioComponent> It; It; ++It)
		if (It->GetWorld() == World && It->IsPlaying()) ++Audio;
	// motion and proximity of the other pawns, measured by the engine (independent of the game's own reports):
	//  pawns_displaced = pawns (other than the player's) whose location changed by > 1 cm since the previous observation
	//  vehicles_displaced = the same, counting only vehicle-sized pawns (bounding box of the colliding components >= 300 cm long horizontally)
	//  nearest_pawn    = horizontal distance (cm) and class of the closest other visible pawn that is not attached to the player's pawn
	//  paused          = the world is paused (UGameplayStatics::SetGamePaused)
	{
		APawn* Me = World->GetFirstPlayerController() ? World->GetFirstPlayerController()->GetPawn() : nullptr;
		int32 Displaced = 0, VehDisplaced = 0; float NearD = -1.f; FString NearC;
		TMap<TWeakObjectPtr<APawn>, FVector> NewLoc;
		for (TActorIterator<APawn> It(World); It; ++It)
		{
			APawn* O = *It;
			if (O == Me) continue;
			const FVector L = O->GetActorLocation();
			if (const FVector* Prev = LastPawnLoc.Find(O)) if (FVector::DistSquared(*Prev, L) > 1.f)
			{
				++Displaced;
				const FVector Ext = O->GetComponentsBoundingBox(false).GetSize();   // colliding components only
				if (FMath::Max(Ext.X, Ext.Y) >= 300.f) ++VehDisplaced;
			}
			NewLoc.Add(O, L);
			if (!Me || O->IsHidden() || O->IsAttachedTo(Me) || Me->IsAttachedTo(O)) continue;
			const float D = FVector::Dist2D(L, Me->GetActorLocation());
			if (NearD < 0.f || D < NearD) { NearD = D; NearC = O->GetClass()->GetName(); }
		}
		LastPawnLoc = MoveTemp(NewLoc);
		J->SetNumberField(TEXT("pawns_displaced"), Displaced);
		J->SetNumberField(TEXT("vehicles_displaced"), VehDisplaced);
		J->SetBoolField(TEXT("paused"), World->IsPaused());
		if (NearD >= 0.f)
		{
			TSharedRef<FJsonObject> NJ = MakeShared<FJsonObject>();
			NJ->SetNumberField(TEXT("dist"), NearD); NJ->SetStringField(TEXT("class"), NearC);
			J->SetObjectField(TEXT("nearest_pawn"), NJ);
		}
	}
	J->SetNumberField(TEXT("pawns"), Pawns);
	J->SetNumberField(TEXT("pawns_moving"), MovingPawns);
	J->SetNumberField(TEXT("pawns_ally"), AllyPawns);
	J->SetNumberField(TEXT("audio_playing"), Audio);
	AddCensus(J, World);
	if (EventsDropped) J->SetNumberField(TEXT("ev_dropped"), EventsDropped);
	if (ProbeFrames)
	{
		J->SetNumberField(TEXT("probe_ms_avg"), FMath::RoundToDouble(ProbeSecAccum * 1e6 / ProbeFrames) / 1000.0);
		J->SetNumberField(TEXT("probe_ms_max"), FMath::RoundToDouble(ProbeSecMax * 1e6) / 1000.0);
		ProbeSecAccum = 0.0; ProbeSecMax = 0.0; ProbeFrames = 0;
	}

	// on-screen text (text|font size|pixel size)
	TArray<FString> Texts; CollectScreenText(Texts);
	TArray<TSharedPtr<FJsonValue>> TJ;
	for (const FString& S : Texts) TJ.Add(MakeShared<FJsonValueString>(S));
	J->SetArrayField(TEXT("screen_text"), TJ);

	// real frame times since last observation
	if (RealFrameMs.Num())
	{
		TArray<float> Sorted = RealFrameMs; Sorted.Sort();
		J->SetNumberField(TEXT("real_ms_p50"), Sorted[Sorted.Num() / 2]);
		J->SetNumberField(TEXT("real_ms_p95"), Sorted[FMath::Min(Sorted.Num() - 1, (int32)(Sorted.Num() * 0.95f))]);
		RealFrameMs.Reset();
	}
	WriteLine(ToJson(J));
}

void UGameObserveSubsystem::TickArmedShots()
{
	for (FArmedShot& A : ArmedShots)
	{
		if (A.bDone) continue;
		if (A.FireAt < 0)
		{
			const double* V = Numbers.Find(A.Key);
			if (V && ((A.bMin && *V >= A.Min) || (A.bMax && *V <= A.Max))) A.FireAt = Frame + A.Delay;
		}
		if (A.FireAt >= 0 && Frame >= A.FireAt)
		{
			if(A.AssetRounds==0)AssetWaitSpent.Remove(A.Name);
			const bool bWaitAssets=WaitRenderAssets(A.Name,TEXT("armed_shot"));
			if(bAssetWaitFailed){auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("name"),A.Name);J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("asset_not_ready"));WriteProbe(TEXT("capture_failure"),J);A.bDone=true;break;}
			if (bWaitAssets) { ++A.AssetRounds; A.FireAt = Frame + AssetSettleFrames(); AssetSettleUntil = A.FireAt + 1; break; }   // [VERSION 10/12]
			const FString Dir = ShotDir.IsEmpty() ? FPaths::ProjectSavedDir() / TEXT("GameShots") : ShotDir;
			FScreenshotRequest::RequestScreenshot(Dir / (A.Name + TEXT(".png")), true, false);
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("shot")); J->SetStringField(TEXT("name"), A.Name); J->SetBoolField(TEXT("armed"), true);
			J->SetNumberField(TEXT("frame"), (double)Frame);
			WriteLine(ToJson(J));
			A.bDone = true;
			break;   // one screenshot request per frame
		}
	}
}

void UGameObserveSubsystem::PlayTrace()
{
	// Give an already queued screenshot real render ticks before graceful shutdown.
	if (QuitCaptureWaitStart >= 0)
	{
		const bool bPending = FScreenshotRequest::IsScreenshotRequested();
		if (bPending && FPlatformTime::Seconds() - QuitCaptureWaitStart < 10.0) return;
		if (bPending) { auto J=MakeShared<FJsonObject>(); J->SetStringField(TEXT("reason"),TEXT("screenshot_still_pending")); WriteProbe(TEXT("quit_capture_timeout"),J); }
		QuitCaptureWaitStart = -1;
		Observe(); FPlatformMisc::RequestExit(false); return;
	}
	UWorld* World = GetGameInstance() ? GetGameInstance()->GetWorld() : nullptr;
	APlayerController* PC = World ? World->GetFirstPlayerController() : nullptr;
	UEnhancedInputLocalPlayerSubsystem* EIS = (PC && PC->GetLocalPlayer()) ? PC->GetLocalPlayer()->GetSubsystem<UEnhancedInputLocalPlayerSubsystem>() : nullptr;

	auto FindAction = [this](const FString& Path) -> UInputAction*
	{
		if (TObjectPtr<UInputAction>* Found = ActionCache.Find(Path)) return *Found;
		UInputAction* A = LoadObject<UInputAction>(nullptr, *Path);
		ActionCache.Add(Path, A);
		return A;
	};

	TickArmedShots();
	for (auto It = KeyReleaseFrames.CreateIterator(); It; ++It)
		if (Frame >= It.Value()) {
			SetKey(PC, It.Key(), false); if(Frame==HoldKeyUntil)StepReadyFrame=Frame;
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("t"), TEXT("hold_key")); J->SetStringField(TEXT("key"), It.Key().ToString());
			J->SetStringField(TEXT("event"), TEXT("release")); J->SetNumberField(TEXT("frame"), (double)Frame); J->SetStringField(TEXT("src"), TEXT("bot")); WriteLine(ToJson(J));
			It.RemoveCurrent();
		}
	if(bDragActive){TickDrag();if(bDragActive)return;}
	if (Frame < HoldKeyUntil) return;
	if (bGoalActive) { TickGoal(World, PC); if (bGoalActive) return; }
	if (bGotoActive) { TickGoto(PC); if (bGotoActive) return; }
	if (bCaptureActive) { TickCapture(World); if (bCaptureActive) return; }
	if (bWaitUntil) { TickWaitUntil(World); if (bWaitUntil) return; }
	int32 DispatchBudget=256;
	while (TraceIdx < Trace.Num() && DispatchBudget-- > 0)
	{
		if (AssetHoldUntil > Frame) break;   // [VERSION 10] rendering frames after a render-asset wait
		const bool bAssetResume = (AssetHoldIdx == TraceIdx);
		const TSharedPtr<FJsonObject>& E0 = Trace[TraceIdx];
		double F = 0, W = 0;
		if (!bAssetResume && E0->TryGetNumberField(TEXT("frame"), F) && F > Frame) break;
		if (!bAssetResume && E0->TryGetNumberField(TEXT("wait"), W) && StepReadyFrame + (int64)W > Frame) break;
		const TSharedPtr<FJsonObject> E = Trace[TraceIdx++];
		// [VERSION 15] a step resumed after a render-asset hold also restarts the clock of the following `wait` steps: before, the
		// next step's wait counted from the frame the held step first became ready, so e.g. a shot 10 frames after a held shot ran in
		// the same frame as it (two screenshot requests in one frame: the first file was lost) and relative timing after a hold shrank
		StepReadyFrame = Frame;
		if (!bAssetResume) AssetRounds = 0;
		AssetHoldIdx = -1;
		CurStepName.Reset(); E->TryGetStringField(TEXT("name"), CurStepName);
		bool CompletionFlag=false;
		if (E->TryGetBoolField(TEXT("completion"), CompletionFlag)) { bCompletion=bCompletion||CompletionFlag; continue; }
		if (bCompletion && (E->HasField(TEXT("damage")) || E->HasField(TEXT("teleport")) || E->HasField(TEXT("console")) || E->HasField(TEXT("camera")) || E->HasField(TEXT("action")) || E->HasField(TEXT("look_at")) || E->HasField(TEXT("look_at_actor"))))
		{
			TSharedRef<FJsonObject> J=MakeShared<FJsonObject>(); J->SetStringField(TEXT("t"),TEXT("goal_result")); J->SetStringField(TEXT("src"),TEXT("bot")); J->SetStringField(TEXT("outcome"),TEXT("failed")); J->SetBoolField(TEXT("ok"),false); J->SetStringField(TEXT("reason"),TEXT("forbidden_completion_step")); J->SetNumberField(TEXT("frame"),(double)Frame); WriteLine(ToJson(J)); TraceIdx=Trace.Num(); FPlatformMisc::RequestExit(false); return;
		}
		const TArray<TSharedPtr<FJsonValue>>* Fields=nullptr;
  if (E->TryGetArrayField(TEXT("observe_contacts"), Fields)) {
   ClearContactBindings(); ContactPairs.Reset();
   bool Valid = Fields->Num() <= 32;
   for (const auto& Value : *Fields) {
    FString ActorTag, OtherTag;
    if (Value->Type != EJson::Object || !Value->AsObject()->TryGetStringField(TEXT("actor_tag"), ActorTag) || !Value->AsObject()->TryGetStringField(TEXT("other_tag"), OtherTag) || ActorTag.IsEmpty() || OtherTag.IsEmpty()) { Valid = false; break; }
    ContactPairs.Emplace(FName(*ActorTag), FName(*OtherTag));
   }
   if (!Valid) ContactPairs.Reset();
   TSharedRef<FJsonObject> J = MakeShared<FJsonObject>(); J->SetBoolField(TEXT("ok"), Valid); J->SetNumberField(TEXT("pairs"), ContactPairs.Num()); WriteProbe(TEXT("observe_contacts"), J);
   for (TActorIterator<AActor> It(World); It; ++It) BindContactActor(*It);
   continue;
  }
		if (E->TryGetArrayField(TEXT("actor_fields"),Fields)) { ActorFields.Reset(); for (auto& V:*Fields) ActorFields.Add(V->AsString()); continue; }
		if (E->TryGetArrayField(TEXT("save_fields"),Fields)) { SaveFields.Reset(); for (auto& V:*Fields) SaveFields.Add(V->AsString()); continue; }
		const TSharedPtr<FJsonObject>* Defs=nullptr;
		if (E->TryGetObjectField(TEXT("procedures"),Defs)) { for(auto& KV:(*Defs)->Values) if(KV.Value->Type==EJson::Array) Procedures.Add(FString(*KV.Key),KV.Value->AsArray()); continue; }
		FString Proc;
		if(E->TryGetStringField(TEXT("_return_proc"),Proc)){ActiveCalls.Remove(Proc);continue;}
		if(Trace.Num()>200000){GoalSpec=E;GoalKind=TEXT("program");GoalName=CurStepName;GoalStart=Frame;FinishGoal(PC,false,TEXT("expansion_limit"));TraceIdx=Trace.Num();FPlatformMisc::RequestExit(false);return;}
		if(E->TryGetStringField(TEXT("call"),Proc)) { if(ActiveCalls.Contains(Proc)){GoalSpec=E;GoalKind=TEXT("call");GoalName=CurStepName;GoalStart=Frame;FinishGoal(PC,false,TEXT("recursive_call"));TraceIdx=Trace.Num();FPlatformMisc::RequestExit(false);return;} if(auto* Body=Procedures.Find(Proc)) { ActiveCalls.Add(Proc); int32 At=TraceIdx; for(auto& V:*Body) if(V->Type==EJson::Object) Trace.Insert(TO_CloneJson(V->AsObject()),At++); auto Return=MakeShared<FJsonObject>(); Return->SetStringField(TEXT("_return_proc"),Proc); Trace.Insert(Return,At); } else { GoalSpec=E; GoalKind=TEXT("call"); GoalName=CurStepName; GoalStart=Frame; FinishGoal(PC,false,TEXT("unknown_procedure")); } continue; }
		const TSharedPtr<FJsonObject>* Cond=nullptr;
		if(E->TryGetObjectField(TEXT("if"),Cond)) { const TArray<TSharedPtr<FJsonValue>>* Body=nullptr; if(E->TryGetArrayField(CheckWaitCondition(World,*Cond)?TEXT("then"):TEXT("else"),Body)) {int32 At=TraceIdx; for(auto& V:*Body) if(V->Type==EJson::Object) Trace.Insert(TO_CloneJson(V->AsObject()),At++);} continue; }
		if(E->TryGetObjectField(TEXT("loop"),Cond)) {
			auto L=*Cond; double Count=0; L->TryGetNumberField(TEXT("count"),Count); const TSharedPtr<FJsonObject>* Until=nullptr;
			bool Done=L->TryGetObjectField(TEXT("until"),Until)&&CheckWaitCondition(World,*Until);
			double Deadline=0; if(!L->TryGetNumberField(TEXT("_deadline"),Deadline)) {double Sec=60; L->TryGetNumberField(TEXT("timeout_s"),Sec); Deadline=SimTime+Sec; L->SetNumberField(TEXT("_deadline"),Deadline);}
			if(!Done && SimTime<Deadline && (!L->HasField(TEXT("count"))||Count>0)) {if(L->HasField(TEXT("count")))L->SetNumberField(TEXT("count"),Count-1); const TArray<TSharedPtr<FJsonValue>>* Body=nullptr; if(L->TryGetArrayField(TEXT("steps"),Body)) {int32 At=TraceIdx; for(auto& V:*Body)if(V->Type==EJson::Object)Trace.Insert(TO_CloneJson(V->AsObject()),At++); Trace.Insert(E,At);} } continue;
		}
		FString Milestone;
		if(E->TryGetStringField(TEXT("milestone"),Milestone)) { GoalMarks.Add(Milestone,Frame); SnapshotGoalNumbers(Milestone, World); TSharedRef<FJsonObject> J=MakeShared<FJsonObject>(); J->SetStringField(TEXT("t"),TEXT("milestone")); J->SetStringField(TEXT("src"),TEXT("bot")); J->SetStringField(TEXT("name"),Milestone); J->SetNumberField(TEXT("frame"),(double)Frame); WriteLine(ToJson(J)); continue; }
		bool StartedGoal=false;
		for(const TCHAR* K:{TEXT("reach"),TEXT("interact"),TEXT("dialogue"),TEXT("fight"),TEXT("collect"),TEXT("ui"),TEXT("survive"),TEXT("drive"),TEXT("aim")}) {
			const TSharedPtr<FJsonObject>* Spec=nullptr;
			if(E->TryGetObjectField(K,Spec)) {if(FloorGraph.IsValid()||bFloorGraphWorldLost)ResetFloorGraph(PC);GoalKind=K; GoalSpec=*Spec; GoalName=CurStepName; GoalStart=GoalLastProgress=Frame; GoalLastNumbers=Numbers; GoalActor.Reset(); bGoalApproaching=false; bGoalSawTarget=false;GoalLastAttackFrame=-1;GoalDamageCursor=0;GoalInputCheckFrame=Frame;GoalLearnedRange=0;GoalLastAttackDistance=0;GoalLastAttackActor.Reset();GoalLOSHeldTarget.Reset();GoalFightAttackReleaseFrame=-1;GoalCombatAimNextFrame=GoalCombatAimPressFrame=-1;bGoalCombatAimRepressPending=false;GoalLastAimFrame=-1;GoalLastAxisX=GoalLastAxisY=0;GoalMouseGainX=4;GoalMouseGainY=-4;GoalAimStableFrames=0;GoalAimTargetName.Reset();ResetGoalHoverSeconds();ResetGoalDropRetry();GoalHoverIndex=0;GoalHoverReadyFrame=0;GoalHoverPosition=FVector2D::ZeroVector;bGoalHoverPending=false;GoalHoverBaselineTexts.Reset();GoalUIClickWidget.Reset();GoalUIClickReadyFrame=-1;GoalUIRouteAttempt=0; if(PC&&PC->GetPawn())GoalInputCheckPosition=PC->GetPawn()->GetActorLocation();
				if(GoalKind==TEXT("aim")){bGoalActive=true;GoalNextInput=Frame;StartStandaloneAim(PC);if(bGoalActive)TickGoal(World,PC);StartedGoal=true;break;}
				double Seconds=60; GoalSpec->TryGetNumberField(TEXT("timeout_s"),Seconds); double Frames=Seconds*30; GoalSpec->TryGetNumberField(TEXT("max_frames"),Frames); GoalDeadline=Frame+FMath::Max<int64>(1,(int64)Frames); GoalNextInput=Frame; bGoalActive=true;
				if(PC&&PC->GetPawn())GoalLastPosition=PC->GetPawn()->GetActorLocation(); TickGoal(World,PC); StartedGoal=true; break; }
		}
		if(StartedGoal) { if(bGoalActive)return; continue; }
		// optional guard: {"unless": {"key": "xp", "min": 5}} skips the step (its wait still elapses) while the game's own
		// reported number `key` is >= min (e.g. stop attacking after the kill); {"unless": {"key": "dialogue_open", "max": 0}}
		// skips it while `key` is <= max (e.g. stop advancing a dialogue once it is closed). Unreported keys never skip.
		const TSharedPtr<FJsonObject>* Unless = nullptr;
		if (E->TryGetObjectField(TEXT("unless"), Unless) && Unless && Unless->IsValid())
		{
			FString UK; double UMin = 0.0, UMax = 0.0;
			(*Unless)->TryGetStringField(TEXT("key"), UK);
			const bool bHasMin = (*Unless)->TryGetNumberField(TEXT("min"), UMin);
			const bool bHasMax = (*Unless)->TryGetNumberField(TEXT("max"), UMax);
			const double* UV = UK.IsEmpty() ? nullptr : Numbers.Find(FName(*UK));
			if (UV && ((bHasMin && *UV >= UMin) || (bHasMax && *UV <= UMax) || (!bHasMin && !bHasMax && *UV >= 0.0)))
			{
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("t"), TEXT("skip")); J->SetStringField(TEXT("key"), UK); J->SetNumberField(TEXT("frame"), (double)Frame);
				WriteLine(ToJson(J));
				continue;
			}
		}
		const TSharedPtr<FJsonObject>* Drag=nullptr;
		if(E->TryGetObjectField(TEXT("drag"),Drag)) {
			const TArray<TSharedPtr<FJsonValue>>* From=nullptr;const TArray<TSharedPtr<FJsonValue>>* To=nullptr;double FX=0,FY=0,TX=0,TY=0,N=20;
			const bool Valid=(*Drag)->TryGetArrayField(TEXT("from"),From)&&(*Drag)->TryGetArrayField(TEXT("to"),To)&&From->Num()>=2&&To->Num()>=2&&(*From)[0]->TryGetNumber(FX)&&(*From)[1]->TryGetNumber(FY)&&(*To)[0]->TryGetNumber(TX)&&(*To)[1]->TryGetNumber(TY)&&FMath::IsFinite(FX)&&FMath::IsFinite(FY)&&FMath::IsFinite(TX)&&FMath::IsFinite(TY);
			if(!Valid){auto J=MakeShared<FJsonObject>();J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("invalid_drag"));WriteProbe(TEXT("drag"),J);continue;}
			(*Drag)->TryGetNumberField(TEXT("frames"),N);N=FMath::IsFinite(N)?N:1;FString Button;(*Drag)->TryGetStringField(TEXT("button"),Button);DragButton=FName(*(Button==TEXT("right")?FString(TEXT("RightMouseButton")):Button==TEXT("middle")?FString(TEXT("MiddleMouseButton")):Button.IsEmpty()||Button==TEXT("left")?FString(TEXT("LeftMouseButton")):Button));DragFrom=FVector2D(FX,FY);DragTo=FVector2D(TX,TY);DragStart=Frame;DragEnd=Frame+FMath::Max<int64>(1,(int64)N);bDragActive=true;TickDrag();return;
		}
		const TArray<TSharedPtr<FJsonValue>>* MouseAxis=nullptr;
		if(E->TryGetArrayField(TEXT("mouse_axis"),MouseAxis)) {
			double DX=0,DY=0;const bool Valid=MouseAxis->Num()>=2&&(*MouseAxis)[0]->TryGetNumber(DX)&&(*MouseAxis)[1]->TryGetNumber(DY)&&FMath::IsFinite(DX)&&FMath::IsFinite(DY)&&FMath::IsFinite((float)DX)&&FMath::IsFinite((float)DY)&&PC;
			if(Valid){FViewport* VP=GEngine&&GEngine->GameViewport?GEngine->GameViewport->Viewport:nullptr;PC->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::MouseX,IE_Axis,(float)DX,-1,INPUTDEVICEID_NONE,false,VP));PC->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::MouseY,IE_Axis,(float)DY,-1,INPUTDEVICEID_NONE,false,VP));}
			auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("key"),TEXT("MouseAxis"));J->SetStringField(TEXT("event"),TEXT("axis"));J->SetBoolField(TEXT("ok"),Valid);J->SetNumberField(TEXT("dx"),DX);J->SetNumberField(TEXT("dy"),DY);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));continue;
		}
		const TArray<TSharedPtr<FJsonValue>>* GotoArr;
		if (E->TryGetArrayField(TEXT("goto"), GotoArr) && GotoArr->Num() >= 2)
		{
			const FVector T((*GotoArr)[0]->AsNumber(), (*GotoArr)[1]->AsNumber(), GotoArr->Num() > 2 ? (*GotoArr)[2]->AsNumber() : 0.0);
			double R = 250, MF = 3000; E->TryGetNumberField(TEXT("radius"), R); E->TryGetNumberField(TEXT("max_frames"), MF);
			bool bUseNav = true; E->TryGetBoolField(TEXT("nav"), bUseNav);
			GotoActor.Reset();
			StartGoto(World, PC, T, (float)R, (int64)MF, bUseNav);
			{
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("goto_start")); J->SetNumberField(TEXT("frame"), (double)Frame); J->SetNumberField(TEXT("path_points"), PathPoints.Num());
				WriteLine(ToJson(J));
			}
			TickGoto(PC);
			return;
		}
		// ---------------- automation steps (each logs one {"t":"probe"} result row)
		const TSharedPtr<FJsonObject>* GotoActorSpec = nullptr;
		if (E->TryGetObjectField(TEXT("goto_actor"), GotoActorSpec) && GotoActorSpec && GotoActorSpec->IsValid())
		{
			AActor* A = ResolveActor(World, *GotoActorSpec, true, nullptr);
			double R = 250, MF = 3000; E->TryGetNumberField(TEXT("radius"), R); E->TryGetNumberField(TEXT("max_frames"), MF);
			(*GotoActorSpec)->TryGetNumberField(TEXT("radius"), R);
			bool bUseNav = true; E->TryGetBoolField(TEXT("nav"), bUseNav);
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetBoolField(TEXT("ok"), A != nullptr);
			if (A)
			{
				const FVector L = A->GetActorLocation();
				J->SetStringField(TEXT("class"), A->GetClass()->GetName()); J->SetStringField(TEXT("name"), A->GetName());
				J->SetArrayField(TEXT("target"), { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.Z)) });
				if (PC && PC->GetPawn()) J->SetNumberField(TEXT("dist"), FMath::RoundToDouble(FVector::Dist2D(L, PC->GetPawn()->GetActorLocation())));
			}
			if (!A) { WriteProbe(TEXT("goto_actor"), J); continue; }
			GotoActor = A;
			StartGoto(World, PC, A->GetActorLocation(), (float)R, (int64)MF, bUseNav);
			bGotoHadActor = true;
			double MS = 0, SS = 5, MinR = 0; E->TryGetNumberField(TEXT("max_speed"), MS); E->TryGetNumberField(TEXT("stop_speed"), SS); E->TryGetNumberField(TEXT("min_radius"), MinR);
			GotoMaxSpeed = (float)MS; GotoStopSpeed = (float)SS; GotoMinRadius = (float)MinR;
			E->TryGetBoolField(TEXT("stop"), bGotoStop); E->TryGetBoolField(TEXT("stop_on_nav"), bGotoStopOnNav); E->TryGetBoolField(TEXT("end_when_gone"), bGotoEndWhenGone);
			J->SetNumberField(TEXT("path_points"), PathPoints.Num());
			WriteProbe(TEXT("goto_actor"), J);
			TickGoto(PC);
			return;
		}
		const TSharedPtr<FJsonObject>* LookActorSpec = nullptr;
		if (E->TryGetObjectField(TEXT("look_at_actor"), LookActorSpec) && LookActorSpec && LookActorSpec->IsValid())
		{
			AActor* A = ResolveActor(World, *LookActorSpec, true, nullptr);
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetBoolField(TEXT("ok"), A != nullptr && PC != nullptr);
			if (A && PC)
			{
				FVector Origin, Ext; A->GetActorBounds(true, Origin, Ext);
				if (Ext.IsNearlyZero()) Origin = A->GetActorLocation();
				FVector Eye; FRotator EyeRot; PC->GetPlayerViewPoint(Eye, EyeRot);
				const FRotator Rot = (Origin - Eye).Rotation();
				PC->SetControlRotation(Rot);
				J->SetStringField(TEXT("class"), A->GetClass()->GetName()); J->SetStringField(TEXT("name"), A->GetName());
				J->SetNumberField(TEXT("yaw"), FMath::RoundToDouble(Rot.Yaw)); J->SetNumberField(TEXT("pitch"), FMath::RoundToDouble(Rot.Pitch));
				J->SetNumberField(TEXT("dist"), FMath::RoundToDouble(FVector::Dist(Origin, Eye)));
				double TrackN = 0; E->TryGetNumberField(TEXT("track"), TrackN); (*LookActorSpec)->TryGetNumberField(TEXT("track"), TrackN);
				if (TrackN > 0) { AimActor = A; AimUntil = Frame + (int64)TrackN; J->SetNumberField(TEXT("track"), TrackN); }
			}
			WriteProbe(TEXT("look_at_actor"), J);
			continue;
		}
		if (E->HasField(TEXT("damage")) && World)
		{
			// {"damage": "player" | {"tag":T | "class":regex | "name":N, "nearest":true, "all":false}, "amount": 50, "instigator": "player"|"none"}
			TArray<AActor*> Targets;
			const TSharedPtr<FJsonValue> DV = E->TryGetField(TEXT("damage"));
			FString DS;
			if (DV.IsValid() && DV->TryGetString(DS) && DS == TEXT("player")) { if (PC && PC->GetPawn()) Targets.Add(PC->GetPawn()); }
			else if (DV.IsValid() && DV->Type == EJson::Object)
			{
				bool bAll = false; DV->AsObject()->TryGetBoolField(TEXT("all"), bAll);
				if (bAll) ResolveActor(World, DV->AsObject(), false, &Targets);
				else if (AActor* A = ResolveActor(World, DV->AsObject(), true, nullptr)) Targets.Add(A);
			}
			double Amount = 10.0; E->TryGetNumberField(TEXT("amount"), Amount);
			// defaults: instigator = the player's controller, causer = none (damage applied by this step has no causer and its
			// damage rows carry "probe": true); "instigator":"none", "causer":"player" change that
			FString Inst = TEXT("player"); E->TryGetStringField(TEXT("instigator"), Inst);
			FString CauserOpt = TEXT("none"); E->TryGetStringField(TEXT("causer"), CauserOpt);
			TArray<TSharedPtr<FJsonValue>> Applied;
			for (AActor* A : Targets)
			{
				if (!IsValid(A)) continue;
				const bool bSelf = PC && A == PC->GetPawn();
				AController* IC = (Inst == TEXT("player") && !bSelf) ? PC : nullptr;
				AActor* Causer = (CauserOpt == TEXT("player") && !bSelf && PC) ? PC->GetPawn() : nullptr;
				const FString Cls = A->GetClass()->GetName(), Nm = A->GetName();
				const bool bCan = A->CanBeDamaged();
				TArray<TSharedPtr<FJsonValue>> TagsBefore = TO_Tags(A);
				bProbeDamage = true;
				const float Got = UGameplayStatics::ApplyDamage(A, (float)Amount, IC, Causer, UDamageType::StaticClass());
				bProbeDamage = false;
				TSharedRef<FJsonObject> O = MakeShared<FJsonObject>();
				O->SetStringField(TEXT("class"), Cls); O->SetStringField(TEXT("name"), Nm); O->SetNumberField(TEXT("returned"), Got);
				O->SetBoolField(TEXT("can_be_damaged"), bCan); O->SetArrayField(TEXT("tags"), TagsBefore);
				Applied.Add(MakeShared<FJsonValueObject>(O));
			}
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetBoolField(TEXT("ok"), Applied.Num() > 0); J->SetNumberField(TEXT("amount"), Amount);
			J->SetNumberField(TEXT("targets"), Applied.Num()); J->SetArrayField(TEXT("applied"), Applied);
			WriteProbe(TEXT("damage"), J);
			continue;
		}
		if (E->HasField(TEXT("sweep")) && World)
		{
			// {"sweep": {"from":[x,y,z], "to":[x,y,z], "radius":34, "half_height":88, "ignore_player":true, "channel":"pawn"|"visibility"}}
			const TSharedPtr<FJsonObject>* SW = nullptr;
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			FVector From, To; FString D1, D2;
			if (E->TryGetObjectField(TEXT("sweep"), SW) && SW && SW->IsValid() && ResolvePoint(World, (*SW)->TryGetField(TEXT("from")), From, D1) && ResolvePoint(World, (*SW)->TryGetField(TEXT("to")), To, D2))
			{
				double Rad = 34, HH = 88; (*SW)->TryGetNumberField(TEXT("radius"), Rad); (*SW)->TryGetNumberField(TEXT("half_height"), HH);
				bool bIgnore = true; (*SW)->TryGetBoolField(TEXT("ignore_player"), bIgnore);
				FString Ch = TEXT("pawn"); (*SW)->TryGetStringField(TEXT("channel"), Ch);
				FCollisionQueryParams QP(FName(TEXT("GameObserveSweep")), false);
				if (bIgnore && PC && PC->GetPawn()) QP.AddIgnoredActor(PC->GetPawn());
				FHitResult H;
				const bool bHit = World->SweepSingleByChannel(H, From, To, FQuat::Identity, Ch == TEXT("visibility") ? ECC_Visibility : ECC_Pawn,
					FCollisionShape::MakeCapsule((float)Rad, (float)HH), QP);
				J->SetBoolField(TEXT("ok"), true); J->SetBoolField(TEXT("blocked"), bHit);
				J->SetNumberField(TEXT("length"), FMath::RoundToDouble(FVector::Dist(From, To)));
				if (bHit)
				{
					J->SetNumberField(TEXT("dist"), FMath::RoundToDouble(H.Distance));
					J->SetNumberField(TEXT("frac"), FMath::RoundToDouble(H.Time * 1000.0) / 1000.0);
					J->SetBoolField(TEXT("start_penetrating"), H.bStartPenetrating);
					if (AActor* HA = H.GetActor())
					{
						J->SetStringField(TEXT("actor_class"), HA->GetClass()->GetName()); J->SetStringField(TEXT("actor"), HA->GetName());
						TArray<TSharedPtr<FJsonValue>> Tg; for (const FName& N : HA->Tags) Tg.Add(MakeShared<FJsonValueString>(N.ToString()));
						J->SetArrayField(TEXT("actor_tags"), Tg);
					}
					if (UPrimitiveComponent* HC = H.GetComponent()) J->SetStringField(TEXT("component"), HC->GetName());
					J->SetArrayField(TEXT("at"), { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(H.Location.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(H.Location.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(H.Location.Z)) });
				}
			}
			else J->SetBoolField(TEXT("ok"), false);
			WriteProbe(TEXT("sweep"), J);
			continue;
		}
		if (E->HasField(TEXT("nav_path")) && World)
		{
			// {"nav_path": {"from": [x,y,z] | "player" | {"tag":T}, "to": [x,y,z] | {"tag":T}}}
			const TSharedPtr<FJsonObject>* NPj = nullptr;
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			FVector From, To; FString D1, D2;
			if (E->TryGetObjectField(TEXT("nav_path"), NPj) && NPj && NPj->IsValid() && ResolvePoint(World, (*NPj)->TryGetField(TEXT("from")), From, D1) && ResolvePoint(World, (*NPj)->TryGetField(TEXT("to")), To, D2))
			{
				J->SetStringField(TEXT("from_desc"), D1); J->SetStringField(TEXT("to_desc"), D2);
				J->SetArrayField(TEXT("from"), { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(From.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(From.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(From.Z)) });
				J->SetArrayField(TEXT("to"), { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(To.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(To.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(To.Z)) });
				J->SetNumberField(TEXT("straight"), FMath::RoundToDouble(FVector::Dist(From, To)));
				UNavigationSystemV1* NS = FNavigationSystem::GetCurrent<UNavigationSystemV1>(World);
				bool bOk = false;
				if (NS)
				{
					FNavLocation P1, P2; const FVector Ext(500.f, 500.f, 1000.f);
					const bool b1 = NS->ProjectPointToNavigation(From, P1, Ext), b2 = NS->ProjectPointToNavigation(To, P2, Ext);
					J->SetBoolField(TEXT("from_on_nav"), b1); J->SetBoolField(TEXT("to_on_nav"), b2);
					if (UNavigationPath* NP = UNavigationSystemV1::FindPathToLocationSynchronously(World, b1 ? P1.Location : From, b2 ? P2.Location : To))
						if (NP->IsValid())
						{
							bOk = true;
							J->SetNumberField(TEXT("length"), FMath::RoundToDouble(NP->GetPathLength()));
							J->SetNumberField(TEXT("points"), NP->PathPoints.Num());
							J->SetBoolField(TEXT("partial"), NP->IsPartial());
						}
					// raw: no projection of the end points (what a game calling FindPathToLocationSynchronously itself gets)
					if (UNavigationPath* RP = UNavigationSystemV1::FindPathToLocationSynchronously(World, From, To))
					{ J->SetBoolField(TEXT("raw_ok"), RP->IsValid()); if (RP->IsValid()) J->SetNumberField(TEXT("raw_length"), FMath::RoundToDouble(RP->GetPathLength())); }
				}
				J->SetBoolField(TEXT("navmesh"), NS != nullptr);
				J->SetBoolField(TEXT("ok"), bOk);
			}
			else J->SetBoolField(TEXT("ok"), false);
			WriteProbe(TEXT("nav_path"), J);
			continue;
		}
		const TSharedPtr<FJsonObject>* WaitSp = nullptr;
		if (E->TryGetObjectField(TEXT("wait_until"), WaitSp) && WaitSp && WaitSp->IsValid())
		{
			// {"wait_until": {cond}, "max_frames": 900, "hold_frames": 1}: blocks the trace until the condition held for hold_frames
			double MF = 900, HF = 1; E->TryGetNumberField(TEXT("max_frames"), MF); E->TryGetNumberField(TEXT("hold_frames"), HF);
			WaitSpec = *WaitSp; WaitStart = Frame; WaitDeadline = Frame + (int64)MF; WaitHold = FMath::Max(1, (int32)HF); WaitHeld = 0;
			WaitName = CurStepName; bWaitUntil = true;
			TickWaitUntil(World);
			if (bWaitUntil) return;
			continue;
		}
		FString NewCensusPriority;
		if (E->TryGetStringField(TEXT("census_priority"), NewCensusPriority))
		{
			if (NewCensusPriority == TEXT("nearest") || NewCensusPriority == TEXT("active_goal") || NewCensusPriority == TEXT("legacy")) CensusPriority = NewCensusPriority;
			continue;
		}
		if (E->HasField(TEXT("observe_damage_delegates")))
		{
			TArray<FTODamageDelegateSpec> Parsed; FString DError;
			const TArray<TSharedPtr<FJsonValue>>* DA = nullptr;
			const bool bOk = E->TryGetArrayField(TEXT("observe_damage_delegates"), DA) && DA && TO_ParseDamageDelegates(*DA, Parsed, DError);
			TSharedRef<FJsonObject> PJ = MakeShared<FJsonObject>(); PJ->SetBoolField(TEXT("ok"), bOk);
			if (bOk) { GTO_DamageDelegates.Reset(); GTO_DamageDelegates.Specs = MoveTemp(Parsed); PJ->SetNumberField(TEXT("specs"), GTO_DamageDelegates.Specs.Num()); }
			else PJ->SetStringField(TEXT("error"), DError.IsEmpty() ? TEXT("observe_damage_delegates must be an array") : DError);
			WriteProbe(TEXT("observe_damage_delegates"), PJ);
			continue;
		}
		if (E->HasField(TEXT("observe_roles")))
		{
			TArray<FTORoleSpec> Parsed; FString RoleError;
			const TSharedPtr<FJsonObject>* RO = nullptr;
			bool bOk = E->TryGetObjectField(TEXT("observe_roles"), RO) && RO && TO_ParseRoles(*RO, Parsed, RoleError);
			if (bOk) { TArray<FName> UnionTags = WatchTags; for (const FTORoleSpec& R : Parsed) UnionTags.AddUnique(R.Role); bOk = UnionTags.Num() <= 32; }
			TSharedRef<FJsonObject> PJ = MakeShared<FJsonObject>(); PJ->SetBoolField(TEXT("ok"), bOk);
			if (bOk)
			{
				TO_ResetRoles();
				TArray<TSharedPtr<FJsonValue>> Names;
				for (FTORoleSpec& R : Parsed)
				{
					const int32 ExistingBit = WatchTags.IndexOfByKey(R.Role);
					const int32 RoleBit = ExistingBit == INDEX_NONE ? WatchTags.Add(R.Role) : ExistingBit;
					TagBaselineBits |= 1u << RoleBit;   // existing members of every configured role are baseline
					Names.Add(MakeShared<FJsonValueString>(R.Role.ToString()));
					GTO_Roles.Add(MoveTemp(R));
				}
				PJ->SetArrayField(TEXT("roles"), Names);
			}
			else PJ->SetStringField(TEXT("error"), RoleError.IsEmpty() ? TEXT("invalid observe_roles or more than 32 watched tags") : RoleError);
			WriteProbe(TEXT("observe_roles"), PJ);
			continue;
		}
		const TArray<TSharedPtr<FJsonValue>>* WT = nullptr;
		if (E->TryGetArrayField(TEXT("watch_tags"), WT))
		{
			for (const TSharedPtr<FJsonValue>& V : *WT)
			{
				FString T; if (!V->TryGetString(T) || WatchTags.Num() >= 32 || WatchTags.Contains(FName(*T))) continue;
				TagBaselineBits |= 1u << WatchTags.Add(FName(*T));   // actors already carrying a newly watched tag are its baseline
			}
			continue;
		}
		bool bNRH = false;
		if (E->TryGetBoolField(TEXT("notify_rigid_hits"), bNRH)) { bNotifyRigidHits = bNRH; continue; }
		double CMax = 0;
		if (E->TryGetNumberField(TEXT("census_max"), CMax)) { CensusMax = FMath::Clamp((int32)CMax, 1, 256); continue; }
		bool bFAE = false;
		// {"force_anim_update": true}: every pawn's main skeletal mesh updates its pose even when not rendered (re-applied to later pawns
		// at each census), so census pose_d_mm is meaningful off screen. Measurement only: it costs CPU.
		if (E->TryGetBoolField(TEXT("force_anim_update"), bFAE)) { bForceAnimUpdate = bFAE; continue; }
		const TSharedPtr<FJsonObject>* PQ = nullptr;
		if (E->TryGetObjectField(TEXT("point_query"), PQ) && PQ && PQ->IsValid() && World)
		{
			// {"point_query": {"at": [x,y,z], "radius": 50}}: the physics/water volume containing the point and the actors overlapping a
			// sphere there. Row: ok, volume_class, water (a water physics volume, or an overlapping actor whose class name contains Water),
			// overlaps (class names), tags (actor tags of the overlapping actors).
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			FVector At; FString D1;
			if (ResolvePoint(World, (*PQ)->TryGetField(TEXT("at")), At, D1))
			{
				double Rad = 50; (*PQ)->TryGetNumberField(TEXT("radius"), Rad);
				bool bWater = false; FString VolClass; int32 VolPri = MIN_int32;
				for (TActorIterator<APhysicsVolume> It(World); It; ++It)
				{
					APhysicsVolume* PV = *It;
					if (!PV || !PV->EncompassesPoint(At)) continue;
					bWater |= PV->bWaterVolume;
					if (PV->Priority > VolPri) { VolPri = PV->Priority; VolClass = PV->GetClass()->GetName(); }
				}
				TArray<FOverlapResult> Ov;
				FCollisionQueryParams QP(FName(TEXT("GameObservePoint")), false);
				if (PC && PC->GetPawn()) QP.AddIgnoredActor(PC->GetPawn());
				World->OverlapMultiByObjectType(Ov, At, FQuat::Identity, FCollisionObjectQueryParams(FCollisionObjectQueryParams::AllObjects), FCollisionShape::MakeSphere((float)Rad), QP);
				TSet<FString> Cls, Tgs;
				for (const FOverlapResult& O : Ov)
				{
					AActor* A = O.GetActor(); if (!A) continue;
					const FString CN = A->GetClass()->GetName(); Cls.Add(CN);
					if (CN.Contains(TEXT("Water"))) bWater = true;
					if (APhysicsVolume* PV = Cast<APhysicsVolume>(A)) bWater |= PV->bWaterVolume;
					for (const FName& T : A->Tags) Tgs.Add(T.ToString());
				}
				TArray<TSharedPtr<FJsonValue>> CJ, TJ;
				for (const FString& X : Cls) CJ.Add(MakeShared<FJsonValueString>(X));
				for (const FString& X : Tgs) TJ.Add(MakeShared<FJsonValueString>(X));
				J->SetBoolField(TEXT("ok"), true); J->SetBoolField(TEXT("water"), bWater);
				if (!VolClass.IsEmpty()) J->SetStringField(TEXT("volume_class"), VolClass);
				J->SetArrayField(TEXT("overlaps"), CJ); J->SetArrayField(TEXT("tags"), TJ);
				J->SetArrayField(TEXT("at"), { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(At.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(At.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(At.Z)) });
			}
			else J->SetBoolField(TEXT("ok"), false);
			WriteProbe(TEXT("point_query"), J);
			continue;
		}
		{
			// [VERSION 10] before a shot or capture: finish pending texture / shader compilation and streaming (capped), then render
			// 2 frames and run the step again (at most 5 rounds); a no-op when nothing is pending
			FString WN; const TSharedPtr<FJsonObject>* WC = nullptr;
			const bool bShot = E->TryGetStringField(TEXT("shot"), WN);
			if (!bShot && E->TryGetObjectField(TEXT("capture"), WC) && WC && WC->IsValid()) (*WC)->TryGetStringField(TEXT("name"), WN);
			if((bShot||WC)&&!bAssetResume)AssetWaitSpent.Remove(WN);
			const bool bWaitAssets=(bShot||WC)&&WaitRenderAssets(WN,bShot?TEXT("shot"):TEXT("capture"));
			if((bShot||WC)&&bAssetWaitFailed){TSharedRef<FJsonObject> J=MakeShared<FJsonObject>();J->SetStringField(TEXT("name"),WN);J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("asset_not_ready"));WriteProbe(TEXT("capture_failure"),J);continue;}
			if (bWaitAssets)
			{
				++AssetRounds; --TraceIdx; AssetHoldIdx = TraceIdx; AssetHoldUntil = Frame + AssetSettleFrames(); AssetSettleUntil = AssetHoldUntil + 1;
				break;
			}
		}
		const TSharedPtr<FJsonObject>* CapSpec = nullptr;
		if (E->TryGetObjectField(TEXT("capture"), CapSpec) && CapSpec && CapSpec->IsValid() && World)
		{
			// {"capture": {"name": "vista", "camera": [x,y,z,pitch,yaw], "fov": 90, "settle": 8}}
			const TArray<TSharedPtr<FJsonValue>>* C = nullptr;
			FString Name = TEXT("capture"); (*CapSpec)->TryGetStringField(TEXT("name"), Name);
			double Fov = 90, Settle = 8; (*CapSpec)->TryGetNumberField(TEXT("fov"), Fov); (*CapSpec)->TryGetNumberField(TEXT("settle"), Settle);
			if (!(*CapSpec)->TryGetArrayField(TEXT("camera"), C) || C->Num() < 5)
			{
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>(); J->SetBoolField(TEXT("ok"), false); J->SetStringField(TEXT("name"), Name);
				WriteProbe(TEXT("capture"), J); continue;
			}
			const FVector L((*C)[0]->AsNumber(), (*C)[1]->AsNumber(), (*C)[2]->AsNumber());
			const FRotator R((*C)[3]->AsNumber(), (*C)[4]->AsNumber(), 0.0);
			if (!IsValid(CaptureActor) || CaptureActor->GetWorld() != World)
			{
				FActorSpawnParameters SP; SP.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
				CaptureActor = World->SpawnActor<ASceneCapture2D>(L, R, SP);
			}
			if (!CaptureRT)
			{
				CaptureRT = NewObject<UTextureRenderTarget2D>(this);
				CaptureRT->ClearColor = FLinearColor::Black;
				CaptureRT->InitCustomFormat(CaptureW, CaptureH, PF_B8G8R8A8, false);
				CaptureRT->UpdateResourceImmediate(true);
			}
			if (CaptureActor && CaptureRT)
			{
				CaptureActor->SetActorLocationAndRotation(L, R);
				USceneCaptureComponent2D* CC = CaptureActor->GetCaptureComponent2D();
				CC->TextureTarget = CaptureRT; CC->CaptureSource = ESceneCaptureSource::SCS_FinalColorLDR; CC->FOVAngle = (float)Fov;
				CC->bAlwaysPersistRenderingState = true; CC->bCaptureEveryFrame = true; CC->bCaptureOnMovement = false;
				bCaptureActive = true; CaptureFramesLeft = FMath::Max(1, (int32)Settle); CaptureName = Name;
				TickCapture(World);
				if (bCaptureActive) return;
				continue;
			}
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>(); J->SetBoolField(TEXT("ok"), false); J->SetStringField(TEXT("name"), Name);
			WriteProbe(TEXT("capture"), J);
			continue;
		}
		if (E->HasField(TEXT("text_input")))
		{
			auto J=TO_DispatchTextInput(E);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));continue;
		}
		const TArray<TSharedPtr<FJsonValue>>* ArmArr = nullptr;
		const TSharedPtr<FJsonObject>* When = nullptr;
		if (E->TryGetArrayField(TEXT("arm_shots"), ArmArr) && E->TryGetObjectField(TEXT("when"), When) && When && When->IsValid())
		{
			FString WK; double WMin = 0.0, WMax = 0.0;
			(*When)->TryGetStringField(TEXT("key"), WK);
			const bool bWMin = (*When)->TryGetNumberField(TEXT("min"), WMin), bWMax = (*When)->TryGetNumberField(TEXT("max"), WMax);
			for (const TSharedPtr<FJsonValue>& V : *ArmArr)
			{
				const TArray<TSharedPtr<FJsonValue>>* P = nullptr;
				if (!V.IsValid() || !V->TryGetArray(P) || !P || P->Num() < 1 || WK.IsEmpty()) continue;
				FArmedShot A; A.Name = (*P)[0]->AsString(); A.Delay = P->Num() > 1 ? (int32)(*P)[1]->AsNumber() : 0;
				A.Key = FName(*WK); A.bMin = bWMin; A.Min = WMin; A.bMax = bWMax; A.Max = WMax;
				if (!A.Name.IsEmpty()) ArmedShots.Add(A);
			}
			continue;
		}
		FString S;
		if (E->TryGetStringField(TEXT("action"), S))
		{
			FVector V(1, 0, 0);
			const TArray<TSharedPtr<FJsonValue>>* Arr;
			if (E->TryGetArrayField(TEXT("value"), Arr))
				for (int32 i = 0; i < FMath::Min(3, Arr->Num()); ++i) V[i] = (*Arr)[i]->AsNumber();
			bool bHold = false; E->TryGetBoolField(TEXT("hold"), bHold);
			bool bRelease = false; E->TryGetBoolField(TEXT("release"), bRelease);
			if (bRelease) HeldActions.Remove(S);
			else if (bHold) HeldActions.Add(S, V);
			else if (EIS) if (UInputAction* A = FindAction(S)) EIS->InjectInputForAction(A, FInputActionValue(V), {}, {});
		}
		else if (E->TryGetStringField(TEXT("hold_key"), S) && PC)
		{
			double N = 1; E->TryGetNumberField(TEXT("frames"), N);
			const FName K(*S); SetKey(PC, K, true);
			HoldKeyUntil = Frame + FMath::Max<int64>(1, (int64)N);
			KeyReleaseFrames.Add(K, HoldKeyUntil);
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("t"), TEXT("hold_key")); J->SetStringField(TEXT("key"), S);
			J->SetStringField(TEXT("event"), TEXT("press")); J->SetNumberField(TEXT("frame"), (double)Frame); J->SetNumberField(TEXT("release_frame"), (double)HoldKeyUntil); J->SetStringField(TEXT("src"), TEXT("bot")); WriteLine(ToJson(J));
			return;
		}
		else if (E->TryGetStringField(TEXT("key"), S) && (PC || E->HasField(TEXT("slate"))))
		{
			FString Ev = TEXT("press"); E->TryGetStringField(TEXT("event"), Ev);
			const FKey Key(*S);
			const EInputEvent IE = Ev == TEXT("release") ? IE_Released : IE_Pressed;
			bool bSlate = false; E->TryGetBoolField(TEXT("slate"), bSlate);
			if (bSlate)
			{
				// [VERSION 13] {"key": K, "event": "press"|"release", "slate": true}: the key goes through Slate like a real keyboard
				// (FSlateApplication::ProcessKeyDownEvent / ProcessKeyUpEvent), so a focused UI widget (UI-only input mode) receives
				// OnKeyDown / OnKeyUp; with the game viewport focused the game's input sees it as usual. Default (no "slate") unchanged.
				bool bOk = false;
				if (FSlateApplication::IsInitialized())
				{
					FSlateApplication& App = FSlateApplication::Get();
					const uint32* KeyCode = nullptr; const uint32* CharCode = nullptr;
					FInputKeyManager::Get().GetCodesFromKey(Key, KeyCode, CharCode);
					const FKeyEvent KE(Key, App.GetModifierKeys(), 0, false, CharCode ? *CharCode : 0, KeyCode ? *KeyCode : 0);
					bOk = IE == IE_Pressed ? App.ProcessKeyDownEvent(KE) : App.ProcessKeyUpEvent(KE);
				}
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("slate_key")); J->SetStringField(TEXT("key"), Key.ToString()); J->SetStringField(TEXT("event"), Ev);
				J->SetBoolField(TEXT("handled"), bOk); J->SetNumberField(TEXT("frame"), (double)Frame);
				WriteLine(ToJson(J));
			}
			else if (PC)
			{
				FViewport* VP = (GEngine && GEngine->GameViewport) ? GEngine->GameViewport->Viewport : nullptr;
				PC->InputKey(FInputKeyEventArgs::CreateSimulated(Key, IE, IE == IE_Pressed ? 1.f : 0.f, -1, INPUTDEVICEID_NONE, false, VP));
				if(bCompletion){auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("key"),S);J->SetStringField(TEXT("event"),Ev);J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));}
			}
		}
		else if (E->HasField(TEXT("mouse_move")))
		{
			// [VERSION 13] {"mouse_move": [x, y]}: move the Slate cursor to (x, y) of a 1280x720 viewport (scaled to the real size) and
			// send a mouse-move event, without any button (e.g. to choose a section of a radial menu); same coordinates as `click`.
			const TArray<TSharedPtr<FJsonValue>>& C = E->GetArrayField(TEXT("mouse_move"));
			if (C.Num() >= 2 && GEngine && GEngine->GameViewport && FSlateApplication::IsInitialized())
			{
				FVector2D VSize; GEngine->GameViewport->GetViewportSize(VSize);
				TSharedPtr<SWindow> Win = GEngine->GameViewport->GetWindow();
				const FVector2D Origin = Win.IsValid() ? Win->GetPositionInScreen() : FVector2D::ZeroVector;
				const FVector2D Pos = Origin + FVector2D(C[0]->AsNumber() * VSize.X / 1280.0, C[1]->AsNumber() * VSize.Y / 720.0);
				FSlateApplication& App = FSlateApplication::Get();
				const FVector2D Last = App.GetCursorPos();
				App.SetCursorPos(Pos);
				FPointerEvent Move(0, Pos, Last, TSet<FKey>(), EKeys::Invalid, 0.f, App.GetModifierKeys());
				App.ProcessMouseMoveEvent(Move);
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("mouse_move")); J->SetNumberField(TEXT("x"), C[0]->AsNumber()); J->SetNumberField(TEXT("y"), C[1]->AsNumber()); J->SetNumberField(TEXT("frame"), (double)Frame);
				WriteLine(ToJson(J));
			}
		}
		else if (E->HasField(TEXT("camera")) && PC)
		{
			const TArray<TSharedPtr<FJsonValue>>& C = E->GetArrayField(TEXT("camera"));
			if (C.Num() >= 5)
			{
				const FVector L(C[0]->AsNumber(), C[1]->AsNumber(), C[2]->AsNumber());
				const FRotator R(C[3]->AsNumber(), C[4]->AsNumber(), 0.0);
				if (!IsValid(ShotCamera) || ShotCamera->GetWorld() != World) { FActorSpawnParameters SP; SP.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn; ShotCamera = World->SpawnActor<ACameraActor>(L, R, SP); }
				if (ShotCamera) { ShotCamera->SetActorLocationAndRotation(L, R); PC->SetViewTarget(ShotCamera); }
			}
		}
		else if (E->HasField(TEXT("click")))
		{
			const TArray<TSharedPtr<FJsonValue>>& C = E->GetArrayField(TEXT("click"));
			if (C.Num() >= 2 && GEngine && GEngine->GameViewport)
			{
				FVector2D VSize; GEngine->GameViewport->GetViewportSize(VSize);
				FString Button; E->TryGetStringField(TEXT("button"), Button);
				const FKey BK = Button == TEXT("right") ? EKeys::RightMouseButton : Button == TEXT("middle") ? EKeys::MiddleMouseButton : Button.IsEmpty() || Button == TEXT("left") ? EKeys::LeftMouseButton : FKey(*Button);
				TO_ClickAtViewport(FVector2D(C[0]->AsNumber() * VSize.X / 1280.0, C[1]->AsNumber() * VSize.Y / 720.0), BK);
				TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("click")); J->SetNumberField(TEXT("x"), C[0]->AsNumber()); J->SetNumberField(TEXT("y"), C[1]->AsNumber()); J->SetNumberField(TEXT("frame"), (double)Frame);
				WriteLine(ToJson(J));
			}
		}
		else if (E->TryGetStringField(TEXT("click_text"), S))
		{
			// click the centre of the first visible on-screen text matching S (regex, case-insensitive)
			const FRegexPattern Pat(S, ERegexPatternFlags::CaseInsensitive);
			bool bDone = false; FString Hit;
			double Nth = 0; E->TryGetNumberField(TEXT("index"), Nth); int32 Match = 0;
			FString Button; E->TryGetStringField(TEXT("button"), Button);
			const FKey BK = Button == TEXT("right") ? EKeys::RightMouseButton : Button == TEXT("middle") ? EKeys::MiddleMouseButton : Button.IsEmpty() || Button == TEXT("left") ? EKeys::LeftMouseButton : FKey(*Button);
			for (TObjectIterator<UTextBlock> It; It && !bDone; ++It)
			{
				UTextBlock* T = *It;
				if (!T || T->GetWorld() != World || !T->GetCachedWidget().IsValid() || !T->IsVisible() || !TO_IsScreenSpace(T)) continue;
				const FString Txt = T->GetText().ToString();
				FRegexMatcher M(Pat, Txt);
				if (!M.FindNext()) continue;
				const FGeometry& G = T->GetCachedGeometry();
				const FVector2D Sz = G.GetAbsoluteSize(); if (Sz.X < 1 || Sz.Y < 1) continue;
				TSharedPtr<SWindow> Win = GEngine->GameViewport ? GEngine->GameViewport->GetWindow() : nullptr;
				const FVector2D Origin = Win.IsValid() ? Win->GetPositionInScreen() : FVector2D::ZeroVector;
				if (Match++ != FMath::Max(0, (int32)Nth)) continue;
				TO_ClickAtViewport(G.GetAbsolutePosition() - Origin + Sz * 0.5f, BK);
				bDone = true; Hit = Txt;
			}
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("click_text")); J->SetStringField(TEXT("pattern"), S); J->SetBoolField(TEXT("ok"), bDone);
			J->SetStringField(TEXT("hit"), Hit); J->SetNumberField(TEXT("frame"), (double)Frame);
			WriteLine(ToJson(J));
		}
		else if (E->HasField(TEXT("look_at")) && PC && PC->GetPawn())
		{
			const TArray<TSharedPtr<FJsonValue>>& C = E->GetArrayField(TEXT("look_at"));
			if (C.Num() >= 3)
			{
				const FVector Target(C[0]->AsNumber(), C[1]->AsNumber(), C[2]->AsNumber());
				FVector Eye; FRotator EyeRot; PC->GetPlayerViewPoint(Eye, EyeRot);
				PC->SetControlRotation((Target - Eye).Rotation());
			}
		}
		else if (E->HasField(TEXT("camera_release")) && PC)
		{
			if (APawn* P = PC->GetPawn()) PC->SetViewTarget(P);
		}
		else if (E->TryGetStringField(TEXT("mark"), S))
		{
			GoalMarks.Add(S, Frame);
			SnapshotGoalNumbers(S, World);
			Observe();   // snapshot at the boundary
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("mark")); J->SetStringField(TEXT("name"), S); J->SetNumberField(TEXT("frame"), (double)Frame);
			WriteLine(ToJson(J));
		}
		else if (E->TryGetStringField(TEXT("shot"), S))
		{
			const FString Dir = ShotDir.IsEmpty() ? FPaths::ProjectSavedDir() / TEXT("GameShots") : ShotDir;
			FScreenshotRequest::RequestScreenshot(Dir / (S + TEXT(".png")), true, false);
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("shot")); J->SetStringField(TEXT("name"), S); J->SetNumberField(TEXT("frame"), (double)Frame);
			WriteLine(ToJson(J));
		}
		else
		{
			bool bQuit = false;
			if (E->TryGetBoolField(TEXT("quit"), bQuit) && bQuit) {
				if (FScreenshotRequest::IsScreenshotRequested()) {
					QuitCaptureWaitStart = FPlatformTime::Seconds();
					auto J=MakeShared<FJsonObject>(); WriteProbe(TEXT("quit_capture_pending"),J); return;
				}
				Observe(); FPlatformMisc::RequestExit(false);
			}
		}
	}
	if (EIS)
		for (auto& KV : HeldActions)
			if (UInputAction* A = FindAction(KV.Key)) EIS->InjectInputForAction(A, FInputActionValue(KV.Value), {}, {});
}

void UGameObserveSubsystem::SetKey(APlayerController* PC, const FName& Key, bool bDown)
{
	if (!PC) return;
	const bool bHeld = HeldKeys.Contains(Key);
	if (bDown == bHeld) return;
	FViewport* VP = (GEngine && GEngine->GameViewport) ? GEngine->GameViewport->Viewport : nullptr;
	PC->InputKey(FInputKeyEventArgs::CreateSimulated(FKey(Key), bDown ? IE_Pressed : IE_Released, bDown ? 1.f : 0.f, -1, INPUTDEVICEID_NONE, false, VP));
	if (bDown) HeldKeys.Add(Key); else HeldKeys.Remove(Key);
	if(bGoalActive||bCompletion){auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("bot_input"));J->SetStringField(TEXT("src"),TEXT("bot"));J->SetStringField(TEXT("key"),Key.ToString());J->SetStringField(TEXT("event"),bDown?TEXT("press"):TEXT("release"));J->SetNumberField(TEXT("frame"),(double)Frame);WriteLine(ToJson(J));}
}

void UGameObserveSubsystem::EndGoto(APlayerController* PC, bool bOk)
{
	for (const FName K : TArray<FName>(HeldKeys.Array())) SetKey(PC, K, false);
	bGotoActive = false;
	GotoFightVerticalTolerance=-1;bGotoFightLOS=bGotoFightCompletePathRequired=false;
	GotoActor.Reset();
	const bool bWasGone = bGotoGone;
	bGotoHadActor = false; bGotoGone = false; bGotoStop = false; bGotoStopping = false; bGotoStopOnNav = false; bGotoEndWhenGone = false;
	GotoMaxSpeed = 0.f; GotoMinRadius = 0.f;
	StepReadyFrame = Frame;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("src"), TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("goto_done")); J->SetBoolField(TEXT("ok"), bOk);
	J->SetNumberField(TEXT("frame"), (double)Frame); J->SetNumberField(TEXT("frames"), (double)(Frame - GotoStart));
	J->SetNumberField(TEXT("dist"), BestDist);
	if (bWasGone) J->SetBoolField(TEXT("gone"), true);
	if (APawn* P = PC ? PC->GetPawn() : nullptr) J->SetNumberField(TEXT("speed"), FMath::RoundToDouble(P->GetVelocity().Size()));
	WriteLine(ToJson(J));
}

void UGameObserveSubsystem::TickGoto(APlayerController* PC)
{
	APawn* P = PC ? PC->GetPawn() : nullptr;
	if (!P) { if (Frame > GotoDeadline) EndGoto(PC, false); return; }
	if (bGotoHadActor && bGotoEndWhenGone && (!GotoActor.IsValid() || GotoActor->IsHidden()))
	{ bGotoGone = true; EndGoto(PC, true); return; }
	const bool bVeh = [P]() { const FString Mv = P->GetMovementComponent() ? P->GetMovementComponent()->GetClass()->GetName() : FString();
		return Mv.Contains(TEXT("Vehicle")) || Mv.Contains(TEXT("Wheeled")) || P->GetClass()->GetName().Contains(TEXT("Vehicle")) || P->GetClass()->GetName().Contains(TEXT("Car")); }();
	if (bGotoStopping)
	{
		// stop phase: no throttle, handbrake (SpaceBar) until the speed stays <= stop_speed for 5 frames
		SetKey(PC, FName("W"), false); SetKey(PC, FName("S"), false); SetKey(PC, FName("A"), false); SetKey(PC, FName("D"), false);
		if (bVeh) SetKey(PC, FName("SpaceBar"), true);
		GotoStopFrames = P->GetVelocity().Size() <= GotoStopSpeed ? GotoStopFrames + 1 : 0;
		if (GotoStopFrames >= 5)
		{
			if (bGotoEndWhenGone && bGotoHadActor && GotoRadius > GotoMinRadius && Frame <= GotoDeadline)
			{
				if (GotoStopFrames < 60) return;   // stopped, target still there: wait 2 s, then creep closer with a smaller radius
				GotoRadius = FMath::Max(GotoMinRadius, GotoRadius * 0.6f); bGotoStopping = false; SetKey(PC, FName("SpaceBar"), false);
				return;
			}
			EndGoto(PC, true); return;
		}
		if (Frame > GotoDeadline + 300) EndGoto(PC, false);
		return;
	}
	if (AActor* GA = GotoActor.Get())
	{
		// goto_actor: the target follows the actor; re-path when it has moved > 400 cm from the last path target (at most every 60 frames)
		GotoTarget = GA->GetActorLocation();
		if (bGotoNav && Frame - GotoRepathFrame >= 60 && FVector::Dist2D(GotoTarget, GotoPathTarget) > 400.f)
		{
			GotoRepathFrame = Frame; GotoPathTarget = GotoTarget; PathPoints.Reset(); PathIdx = 0; bGotoNativePathComplete=false;
			if (UNavigationPath* NP = UNavigationSystemV1::FindPathToLocationSynchronously(P->GetWorld(), P->GetActorLocation(), GotoTarget))
				if (NP->IsValid() && NP->PathPoints.Num() > 1) { PathPoints = NP->PathPoints; PathIdx = 1; bGotoNativePathComplete=!NP->IsPartial(); }
		}
	}
	if(bGotoFightCompletePathRequired&&!bGotoNativePathComplete){EndGoto(PC,false);return;}
	const bool bFightHeightOK=GotoFightVerticalTolerance<0||FMath::Abs(GotoTarget.Z-P->GetActorLocation().Z)<=GotoFightVerticalTolerance;
	const bool bFightSightOK=!bGotoFightLOS||(GotoActor.IsValid()&&GoalSpec.IsValid()&&TO_FightCameraClear(P->GetWorld(),PC,GotoActor.Get(),TO_FightDesiredAim(GotoActor.Get(),GoalSpec)));
	const bool bFightArrivalOK=bFightHeightOK&&bFightSightOK;
	FVector To = GotoTarget - P->GetActorLocation(); To.Z = 0;
	const float Dist = To.Size();
	// steer toward the next navmesh waypoint (if a path exists), final target otherwise
	FVector Steer = To;
	while (PathIdx > 0 && PathIdx < PathPoints.Num())
	{
		FVector W = PathPoints[PathIdx] - P->GetActorLocation(); W.Z = 0;
		// plain `goto` keeps its 120 cm waypoint switch; `goto_actor` in a vehicle switches at 450 cm
		if (W.Size() < ((bVeh && bGotoHadActor) ? 300.f : 120.f) && TO_FightWaypointLayer(P->GetWorld(),P,PathPoints[PathIdx],GotoFightVerticalTolerance) && PathIdx < PathPoints.Num() - 1) { ++PathIdx; continue; }
		Steer = W; break;
	}
	if(bGotoFightLOS||GotoFightVerticalTolerance>=0){double ProgressDistance=Dist;
	 if(PathIdx>0&&PathIdx<PathPoints.Num()){const FVector Feet=P->GetActorLocation()-FVector(0,0,TO_FightNavBodyOffset(P));ProgressDistance=FVector::Dist(Feet,PathPoints[PathIdx]);for(int32 Index=PathIdx+1;Index<PathPoints.Num();++Index)ProgressDistance+=FVector::Dist(PathPoints[Index-1],PathPoints[Index]);}
	 if (ProgressDistance + 50.f < BestDist) { BestDist = ProgressDistance; LastProgressFrame = Frame; }
	}else{if (Dist + 50.f < BestDist) { BestDist = Dist; LastProgressFrame = Frame; }}
	bool bNavOk = true;
	if (Dist <= GotoRadius && bFightArrivalOK && bGotoStopOnNav && Dist > GotoMinRadius)
		if (UNavigationSystemV1* NS = FNavigationSystem::GetCurrent<UNavigationSystemV1>(P->GetWorld()))
		{ FNavLocation NL; bNavOk = NS->ProjectPointToNavigation(P->GetActorLocation(), NL); }   // default query extent, as path finding uses
	if (Dist <= GotoRadius && bFightArrivalOK && !bNavOk) { Steer = To; }   // keep creeping toward the target until the pawn stands on the navmesh
	else if (Dist <= GotoRadius && bFightArrivalOK) { if (bGotoStop) { bGotoStopping = true; GotoStopFrames = 0; TickGoto(PC); } else EndGoto(PC, true); return; }
	if (Frame > GotoDeadline) { EndGoto(PC, false); return; }
	const bool bVehicle = bVeh;
	const float TargetYaw = Steer.Rotation().Yaw;
	if (bVehicle)
	{
		const float Delta = FMath::FindDeltaAngleDegrees(P->GetActorRotation().Yaw, TargetYaw);
		const bool bStuck = Frame - LastProgressFrame > 120;
		bool bThrottle = true, bBrake = false;
		if (GotoMaxSpeed > 0.f && !bStuck)
		{
			// speed-limited approach: slower near the target and in sharp turns, brake when too fast
			const double Fw = FVector::DotProduct(P->GetVelocity(), P->GetActorForwardVector());
			float VDes = FMath::Min(GotoMaxSpeed, FMath::Max(150.f, (Dist - GotoRadius) * 0.5f + 150.f));
			if (FMath::Abs(Delta) > 35.f) VDes = FMath::Min(VDes, 450.f);
			bThrottle = Fw < VDes; bBrake = Fw > VDes + 150.f;
		}
		SetKey(PC, FName("SpaceBar"), false);
		if (bStuck) { SetKey(PC, FName("S"), true); SetKey(PC, FName("W"), false); }
		else { SetKey(PC, FName("W"), bThrottle); SetKey(PC, FName("S"), bBrake && !bThrottle); }
		// stall recovery: reverse with full steer, alternating sides between episodes, so the next attempt takes a different
		// line (reversing straight back can re-hit the same obstacle indefinitely)
		if (bStuck && !bWasStuck) ++StuckEpisode;
		bWasStuck = bStuck;
		if (bStuck) { const bool bLeft = (StuckEpisode % 2) == 1; SetKey(PC, FName("A"), bLeft); SetKey(PC, FName("D"), !bLeft); }
		else { SetKey(PC, FName("D"), Delta > 8.f); SetKey(PC, FName("A"), Delta < -8.f); }
		if (bStuck && Frame - LastProgressFrame > 200) { LastProgressFrame = Frame; BestDist = Dist; }
	}
	else
	{
		if (bGoalActive || bCompletion) GoalAim(PC, P->GetActorLocation()+Steer+FVector(0,0,50));
		else { FRotator R = PC->GetControlRotation(); R.Yaw = TargetYaw; R.Pitch = -10.f; PC->SetControlRotation(R); }
		SetKey(PC, FName("W"), !(bGoalActive||bCompletion)||FMath::Abs(FMath::FindDeltaAngleDegrees(PC->GetControlRotation().Yaw,TargetYaw))<60.f);
		const int64 Stall = Frame - LastProgressFrame;
		const bool bStuck = Stall > 60;
		SetKey(PC, FName("SpaceBar"), bStuck && (Frame % 20) < 3);
		// stall recovery: strafe alternately left/right in 40-frame bursts, re-path after long stalls
		const bool bStrafe = Stall > 90; const bool bLeft = ((Stall / 80) % 2) == 0;
		SetKey(PC, FName("A"), bStrafe && bLeft); SetKey(PC, FName("D"), bStrafe && !bLeft);
		if (Stall > 400 && PathIdx > 0 && PathIdx < PathPoints.Num() - 1) { ++PathIdx; LastProgressFrame = Frame; }
	}
}

// =====================================================================================================================
// Engine-measured facts: observed by the engine itself (not reported by the game).
// =====================================================================================================================

static TSharedPtr<FJsonValue> TO_Vec(const FVector& V)
{
	return MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{ MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V.X)),
		MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V.Z)) });
}

static TArray<TSharedPtr<FJsonValue>> TO_Tags(const AActor* A)
{
	TArray<TSharedPtr<FJsonValue>> T;
	if (A) for (const FName& N : A->Tags) T.Add(MakeShared<FJsonValueString>(N.ToString()));
	if (A && GTO_Roles.Num()) { TArray<FName> Alias; TO_AliasRoles(A, Alias); for (const FName& N : Alias) T.Add(MakeShared<FJsonValueString>(N.ToString())); }
	return T;
}

static FString TO_Class(const UObject* O) { return O ? O->GetClass()->GetName() : FString(); }

// The skinned mesh whose bones drive the pawn's visible pose: ACharacter::GetMesh() (or its leader-pose component), else the
// skeletal mesh component with the most bones.
static USkinnedMeshComponent* TO_MainSkel(APawn* P)
{
	if (!P) return nullptr;
	USkinnedMeshComponent* Best = nullptr;
	if (ACharacter* C = Cast<ACharacter>(P)) Best = C->GetMesh();
	if (!Best || !Best->GetSkinnedAsset())
	{
		Best = nullptr; int32 BestN = 0;
		TArray<USkeletalMeshComponent*> Skels; P->GetComponents<USkeletalMeshComponent>(Skels);
		for (USkeletalMeshComponent* S : Skels)
			if (S && S->GetSkinnedAsset() && S->GetNumComponentSpaceTransforms() > BestN) { Best = S; BestN = S->GetNumComponentSpaceTransforms(); }
	}
	if (Best && Best->LeaderPoseComponent.IsValid()) Best = Best->LeaderPoseComponent.Get();
	return (Best && Best->GetNumComponentSpaceTransforms() > 0) ? Best : nullptr;
}

// Leg pose of a humanoid skeleton: positions (cm, rounded) of the pelvis, thighs, calves (knees), feet and toes in the ACTOR's frame
// (x forward, y right, z up, origin at the actor location), found by standard bone names (UE mannequin, Mixamo, generic): bone names
// are compared lower-case with non-alphanumerics removed and any namespace prefix ("mixamorig:") dropped. Fields: the found joints
// (pelvis, thigh_l, calf_l, foot_l, ball_l and _r), "hh" (capsule half height when the pawn has a capsule root, so the ground is at
// z = -hh). Returns null when the pelvis, thighs, calves or feet cannot all be found (not measurable).
static TSharedPtr<FJsonObject> TO_LegPose(APawn* P)
{
	USkinnedMeshComponent* SC = TO_MainSkel(P);
	if (!SC || !SC->GetSkinnedAsset()) return nullptr;
	static const TCHAR* Roles[][7] = {
		{ TEXT("pelvis"), TEXT("pelvis"), TEXT("hips"), TEXT("hip"), TEXT("root_pelvis"), nullptr },
		{ TEXT("thigh_l"), TEXT("thighl"), TEXT("leftupleg"), TEXT("lthigh"), TEXT("upperlegl"), TEXT("leftthigh"), nullptr },
		{ TEXT("calf_l"), TEXT("calfl"), TEXT("leftleg"), TEXT("lcalf"), TEXT("lowerlegl"), TEXT("shinl"), nullptr },
		{ TEXT("foot_l"), TEXT("footl"), TEXT("leftfoot"), TEXT("lfoot"), TEXT("anklel"), nullptr },
		{ TEXT("ball_l"), TEXT("balll"), TEXT("lefttoebase"), TEXT("ltoe"), TEXT("toel"), TEXT("toesl"), nullptr },
		{ TEXT("thigh_r"), TEXT("thighr"), TEXT("rightupleg"), TEXT("rthigh"), TEXT("upperlegr"), TEXT("rightthigh"), nullptr },
		{ TEXT("calf_r"), TEXT("calfr"), TEXT("rightleg"), TEXT("rcalf"), TEXT("lowerlegr"), TEXT("shinr"), nullptr },
		{ TEXT("foot_r"), TEXT("footr"), TEXT("rightfoot"), TEXT("rfoot"), TEXT("ankler"), nullptr },
		{ TEXT("ball_r"), TEXT("ballr"), TEXT("righttoebase"), TEXT("rtoe"), TEXT("toer"), TEXT("toesr"), nullptr } };
	auto Norm = [](const FString& In) { FString S = In; int32 C; if (S.FindLastChar(TEXT(':'), C)) S = S.Mid(C + 1); S = S.ToLower(); FString O;
		for (TCHAR Ch : S) if (FChar::IsAlnum(Ch)) O.AppendChar(Ch); return O; };
	const int32 NB = SC->GetNumBones();
	TSharedPtr<FJsonObject> J = MakeShared<FJsonObject>();
	const FTransform AT = P->GetActorTransform();
	int32 Found = 0;
	for (int32 r = 0; r < 9; ++r)
	{
		FName Hit = NAME_None;
		for (int32 b = 0; b < NB && Hit.IsNone(); ++b)
		{
			const FName BN = SC->GetBoneName(b); const FString N = Norm(BN.ToString());
			for (int32 k = 1; k < 7 && Roles[r][k]; ++k) if (N == Roles[r][k]) { Hit = BN; break; }
		}
		if (Hit.IsNone()) continue;
		const FVector L = AT.InverseTransformPosition(SC->GetBoneLocation(Hit, EBoneSpaces::WorldSpace));
		J->SetArrayField(Roles[r][0], { MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.Y)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(L.Z)) });
		if (r != 4 && r != 8) ++Found;
	}
	if (Found < 7) return nullptr;
	if (ACharacter* C = Cast<ACharacter>(P)) if (C->GetCapsuleComponent()) J->SetNumberField(TEXT("hh"), FMath::RoundToDouble(C->GetCapsuleComponent()->GetScaledCapsuleHalfHeight()));
	return J;
}

// mean bone displacement (component space, cm) between Cur and Prev over sampled bones; updates Prev. -1 if no previous pose.
static float TO_PoseDelta(USkinnedMeshComponent* C, TArray<FVector>& Prev, int32 MaxBones)
{
	const TArray<FTransform>& CS = C->GetComponentSpaceTransforms();
	const int32 N = CS.Num(); if (N == 0) return -1.f;
	const int32 Stride = FMath::Max(1, N / FMath::Max(1, MaxBones));
	const int32 M = (N + Stride - 1) / Stride;
	float Sum = 0.f; const bool bHave = Prev.Num() == M;
	if (!bHave) Prev.SetNum(M);
	for (int32 i = 0, k = 0; i < N && k < M; i += Stride, ++k)
	{
		const FVector L = CS[i].GetLocation();
		if (bHave) Sum += FVector::Dist(L, Prev[k]);
		Prev[k] = L;
	}
	return bHave ? Sum / M : -1.f;
}

float UGameObserveSubsystem::PoseDeviation(USkinnedMeshComponent* C)
{
	USkinnedAsset* Asset = C ? C->GetSkinnedAsset() : nullptr;
	if (!Asset) return -1.f;
	TArray<FVector>* Ref = RefPoseCache.Find(Asset);
	if (!Ref)
	{
		const FReferenceSkeleton& RS = Asset->GetRefSkeleton();
		const TArray<FTransform>& Local = RS.GetRefBonePose();
		TArray<FTransform> CSRef; CSRef.SetNum(Local.Num());
		for (int32 i = 0; i < Local.Num(); ++i)
		{
			const int32 Par = RS.GetParentIndex(i);
			CSRef[i] = (Par >= 0 && Par < i) ? Local[i] * CSRef[Par] : Local[i];
		}
		TArray<FVector> Pos; Pos.SetNum(CSRef.Num());
		for (int32 i = 0; i < CSRef.Num(); ++i) Pos[i] = CSRef[i].GetLocation();
		Ref = &RefPoseCache.Add(Asset, MoveTemp(Pos));
	}
	const TArray<FTransform>& CS = C->GetComponentSpaceTransforms();
	const int32 N = FMath::Min(CS.Num(), Ref->Num()); if (N == 0) return -1.f;
	float Sum = 0.f;
	for (int32 i = 0; i < N; ++i) Sum += FVector::Dist(CS[i].GetLocation(), (*Ref)[i]);
	return Sum / N;
}

// name of the animation that currently drives the mesh: active montage > single-node asset > highest-weight asset player
static FString TO_AnimName(USkinnedMeshComponent* SC)
{
	USkeletalMeshComponent* S = Cast<USkeletalMeshComponent>(SC);
	if (!S) return FString();
	UAnimInstance* AI = S->GetAnimInstance();
	if (AI)
	{
		if (UAnimMontage* M = AI->GetCurrentActiveMontage()) return TEXT("montage:") + M->GetName();
		if (UAnimSingleNodeInstance* SN = Cast<UAnimSingleNodeInstance>(AI)) { if (UAnimationAsset* A = SN->GetAnimationAsset()) return A->GetName(); }
		const UAnimationAsset* Best = nullptr; float BestW = 0.f;
		for (const FAnimTickRecord& R : AI->GetUngroupedActivePlayersRead())
			if (R.SourceAsset && R.EffectiveBlendWeight > BestW) { Best = R.SourceAsset; BestW = R.EffectiveBlendWeight; }
		for (const TPair<FName, FAnimGroupInstance>& G : AI->GetSyncGroupMapRead())
			for (const FAnimTickRecord& R : G.Value.ActivePlayers)
				if (R.SourceAsset && R.EffectiveBlendWeight > BestW) { Best = R.SourceAsset; BestW = R.EffectiveBlendWeight; }
		if (Best) return Best->GetName();
		return TEXT("instance:") + AI->GetClass()->GetName();
	}
	return FString();
}

static bool TO_IsVehicle(APawn* P)
{
	if (!P) return false;
	const FString Mv = P->GetMovementComponent() ? P->GetMovementComponent()->GetClass()->GetName() : FString();
	return Mv.Contains(TEXT("Vehicle")) || Mv.Contains(TEXT("Wheeled"));
}

static bool TO_IsPhys(APawn* P)
{
	if (!P) return false;
	if (UPrimitiveComponent* R = Cast<UPrimitiveComponent>(P->GetRootComponent())) if (R->IsSimulatingPhysics()) return true;
	TArray<USkeletalMeshComponent*> Skels; P->GetComponents<USkeletalMeshComponent>(Skels);
	for (USkeletalMeshComponent* S : Skels) if (S && S->IsAnySimulatingPhysics()) return true;
	return false;
}

bool UGameObserveSubsystem::EventBudget()
{
	if (EventsFrame != Frame) { EventsFrame = Frame; EventsThisFrame = 0; }
	if (EventsThisFrame >= MaxEventsPerFrame) { ++EventsDropped; return false; }
	++EventsThisFrame; return true;
}

void UGameObserveSubsystem::WriteEngineEvent(const TCHAR* Name, const TSharedRef<FJsonObject>& J)
{
	J->SetStringField(TEXT("t"), TEXT("engine_event")); J->SetStringField(TEXT("name"), Name); J->SetStringField(TEXT("src"), TEXT("engine"));
	if (!J->HasField(TEXT("frame"))) J->SetNumberField(TEXT("frame"), (double)Frame);
	J->SetNumberField(TEXT("ms"), FMath::RoundToDouble(SimTime * 1000.0));
	if (GoalEvents.Num() >= 16384) GoalEvents.RemoveAt(0,8192); GoalEvents.Add(J);
	WriteLine(ToJson(J));
}

void UGameObserveSubsystem::WriteProbe(const TCHAR* Step, const TSharedRef<FJsonObject>& J)
{
	J->SetStringField(TEXT("src"),TEXT("bot")); J->SetStringField(TEXT("t"), TEXT("probe")); J->SetStringField(TEXT("step"), Step);
	if (!CurStepName.IsEmpty() && !J->HasField(TEXT("name"))) J->SetStringField(TEXT("name"), CurStepName);
	J->SetNumberField(TEXT("frame"), (double)Frame); J->SetNumberField(TEXT("ms"), FMath::RoundToDouble(SimTime * 1000.0));
	WriteLine(ToJson(J));
}

void UGameObserveSubsystem::OnWorldInit(UWorld* World, const UWorld::InitializationValues IVS)
{
	if (World && World->IsGameWorld() && World->GetGameInstance() == GetGameInstance()) BindWorld(World);
}

void UGameObserveSubsystem::OnWorldCleanup(UWorld* World, bool, bool)
{
	if (World && World == BoundWorld.Get()) { FlushTrack(); UnbindWorld(); }
}

void UGameObserveSubsystem::BindWorld(UWorld* World)
{
	if (!World || World == BoundWorld.Get()) return;
	UnbindWorld();
	BoundWorld = World;
	SpawnHandle = World->AddOnActorSpawnedHandler(FOnActorSpawned::FDelegate::CreateUObject(this, &UGameObserveSubsystem::HandleActorSpawned));
	DestroyHandle = World->AddOnActorDestroyedHandler(FOnActorDestroyed::FDelegate::CreateUObject(this, &UGameObserveSubsystem::HandleActorDestroyed));
	SweepDamageBindings(World, true);
}

void UGameObserveSubsystem::UnbindWorld()
{
 if(FloorGraph.IsValid())ResetFloorGraph(BoundWorld.IsValid()?BoundWorld->GetFirstPlayerController():nullptr,true);
 GTO_DamageDelegates.ResetBindings();
 ClearContactBindings();
	if (UWorld* W = BoundWorld.Get())
	{
		W->RemoveOnActorSpawnedHandler(SpawnHandle);
#if UE_VERSION_OLDER_THAN(5, 5, 0)
		W->RemoveOnActorDestroyededHandler(DestroyHandle);
#else
		W->RemoveOnActorDestroyedHandler(DestroyHandle);
#endif
	}
	BoundWorld.Reset(); SpawnHandle.Reset(); DestroyHandle.Reset();
	PendingSpawns.Reset(); DamageBound.Reset(); SpawnRowsPerClass.Reset();
	LastHitFrame.Reset(); LastOverlapFrame.Reset(); RecentlyDamaged.Reset(); CensusPose.Reset();
	HitBoundPawn.Reset(); PrevPose.Reset(); PrevPoseComp.Reset();
	if(bGoalDropRetryArmed&&bDragActive){TickDrag(true);bDragActive=false;}ResetGoalHoverSeconds();ResetGoalDropRetry();WatchedMask.Reset(); HitBoundTagged.Reset(); PairHitFrame.Reset(); AimActor.Reset(); TagBaselineBits = 0xFFFFFFFFu;
}

// which actors get an OnTakeAnyDamage binding: pawns, tagged actors, Blueprint classes and game-module classes (not plain engine
// actors such as StaticMeshActor or lights)
static bool TO_WantsDamage(AActor* A)
{
	if (!A) return false;
	if (A->IsA<APawn>() || A->Tags.Num() > 0) return true;
	UClass* C = A->GetClass();
	if (Cast<UBlueprintGeneratedClass>(C)) return true;
	const FString Pkg = C->GetOutermost()->GetName();
	return !(Pkg.StartsWith(TEXT("/Script/Engine")) || Pkg.StartsWith(TEXT("/Script/Landscape")) || Pkg.StartsWith(TEXT("/Script/Foliage"))
		|| Pkg.StartsWith(TEXT("/Script/Niagara")) || Pkg.StartsWith(TEXT("/Script/Water")) || Pkg.StartsWith(TEXT("/Script/GameObserve")));
}

void UGameObserveSubsystem::BindActorDamage(AActor* A)
{
	if (!IsValid(A) || DamageBound.Contains(A) || !TO_WantsDamage(A)) return;
	A->OnTakeAnyDamage.AddUniqueDynamic(this, &UGameObserveSubsystem::OnAnyDamage);
	DamageBound.Add(A);
}

void UGameObserveSubsystem::SweepDamageBindings(UWorld* World, bool bAllActors)
{
	if (!World) return;
	if (bAllActors) { for (TActorIterator<AActor> It(World); It; ++It) BindActorDamage(*It); }
	else { for (TActorIterator<APawn> It(World); It; ++It) BindActorDamage(*It); }
}

void UGameObserveSubsystem::HandleActorSpawned(AActor* A)
{
	if (!A) return;
	BindActorDamage(A);
 BindContactActor(A);
	// the row is written on the next tick (tags/components set in BeginPlay are then present); its frame is the spawn frame
	PendingSpawns.Add(TPair<TWeakObjectPtr<AActor>, int64>(A, Frame));
}

void UGameObserveSubsystem::WriteSpawnRow(AActor* A, int64 SpawnFrame)
{
	if (!A || !(A->IsA<APawn>() || A->Tags.Num() > 0 || (GTO_Roles.Num() && WatchMaskOf(A)))) return;
	int32& N = SpawnRowsPerClass.FindOrAdd(A->GetClass()->GetFName());
	if (++N > MaxSpawnRowsPerClass) { ++EventsDropped; return; }
	if (!EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetNumberField(TEXT("frame"), (double)SpawnFrame);
	J->SetStringField(TEXT("class"), TO_Class(A)); J->SetStringField(TEXT("actor"), A->GetName());
	J->SetArrayField(TEXT("tags"), TO_Tags(A)); J->SetField(TEXT("loc"), TO_Vec(A->GetActorLocation()));
	J->SetBoolField(TEXT("pawn"), A->IsA<APawn>());
	if (APawn* SP = Cast<APawn>(A)) J->SetStringField(TEXT("controller"), TO_Class(SP->GetController()));
    J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(A->GetWorld()));
	WriteEngineEvent(TEXT("spawn"), J);
}

void UGameObserveSubsystem::HandleActorDestroyed(AActor* A)
{
	UWorld* W = A ? A->GetWorld() : nullptr;
	if (!A || !W || W->bIsTearingDown || W != BoundWorld.Get()) return;
	const bool bPreviouslyWatched = WatchedMask.Contains(A);
	DamageBound.Remove(A); HitBoundTagged.Remove(A);
	// spawned and destroyed before its deferred spawn row was written: write the spawn row first (tags as of now)
	for (int32 i = 0; i < PendingSpawns.Num(); ++i)
		if (PendingSpawns[i].Key.Get() == A) { const int64 F = PendingSpawns[i].Value; PendingSpawns.RemoveAt(i); WriteSpawnRow(A, F); break; }
	if (const uint32* M = WatchedMask.Find(A))
	{
		for (int32 b = 0; b < WatchTags.Num(); ++b) if (*M & (1u << b)) EmitTagRow(A, b, false, true);
		WatchedMask.Remove(A);
	}
	else
	{
		// gained and lost between two tag scans (e.g. a pickup collected in the tick it spawned)
		const uint32 M2 = WatchMaskOf(A) & ~TagBaselineBits;
		for (int32 b = 0; b < WatchTags.Num(); ++b) if (M2 & (1u << b)) { EmitTagRow(A, b, true, false); EmitTagRow(A, b, false, true); }
	}
	const bool bCompletionTerminal = (bCompletion || bGoalActive) && (bPreviouslyWatched || RecentlyDamaged.Contains(A));
	if (!(A->IsA<APawn>() || A->Tags.Num() > 0 || bCompletionTerminal || (GTO_Roles.Num() && (bPreviouslyWatched || WatchMaskOf(A))))) return;
	if (!EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("class"), TO_Class(A)); J->SetStringField(TEXT("actor"), A->GetName());
	J->SetArrayField(TEXT("tags"), TO_Tags(A)); J->SetField(TEXT("loc"), TO_Vec(A->GetActorLocation()));
	J->SetBoolField(TEXT("pawn"), A->IsA<APawn>());
	APlayerController* PC = W->GetFirstPlayerController();
	J->SetBoolField(TEXT("player"), PC && PC->GetPawn() == A); J->SetObjectField(TEXT("numeric"), NumericFields(A));
    J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(W));
	WriteEngineEvent(TEXT("destroy"), J);
}

void UGameObserveSubsystem::OnAnyDamage(AActor* Victim, float Damage, const UDamageType* DamageType, AController* InstigatedBy, AActor* Causer)
{
	if (!Victim) return;
	RecentlyDamaged.Add(Victim, Frame);
	if (!EventBudget()) return;
	UWorld* W = Victim->GetWorld();
	APlayerController* PC = W ? W->GetFirstPlayerController() : nullptr;
	APawn* Me = PC ? PC->GetPawn() : nullptr;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetNumberField(TEXT("amount"), Damage);
	J->SetStringField(TEXT("victim_class"), TO_Class(Victim)); J->SetStringField(TEXT("victim"), Victim->GetName());
	J->SetArrayField(TEXT("victim_tags"), TO_Tags(Victim)); J->SetField(TEXT("victim_loc"), TO_Vec(Victim->GetActorLocation()));
	J->SetBoolField(TEXT("victim_is_player"), Me && Victim == Me);
	J->SetBoolField(TEXT("victim_pawn"), Victim->IsA<APawn>());
	J->SetStringField(TEXT("damage_type"), DamageType ? DamageType->GetClass()->GetName() : FString());
	APawn* InstPawn = InstigatedBy ? InstigatedBy->GetPawn() : nullptr;
	J->SetStringField(TEXT("instigator_class"), InstPawn ? TO_Class(InstPawn) : TO_Class(InstigatedBy));
	J->SetBoolField(TEXT("instigator_is_player"), PC && InstigatedBy == PC);
	J->SetArrayField(TEXT("instigator_tags"), TO_Tags(InstPawn));
	J->SetStringField(TEXT("causer_owner"), Causer && Causer->GetOwner()?Causer->GetOwner()->GetName():FString()); J->SetArrayField(TEXT("causer_owner_tags"),TO_Tags(Causer?Causer->GetOwner():nullptr));
	J->SetStringField(TEXT("causer_instigator"), Causer && Causer->GetInstigator()?Causer->GetInstigator()->GetName():FString()); J->SetArrayField(TEXT("causer_instigator_tags"),TO_Tags(Causer?Causer->GetInstigator():nullptr));
	J->SetStringField(TEXT("causer_class"), TO_Class(Causer));
	J->SetArrayField(TEXT("causer_tags"), TO_Tags(Causer));
	// the player caused it: the causer is the player's pawn, or the causer's instigator / owner is (a projectile or weapon actor)
	const bool bCauserPlayer = Me && Causer && (Causer == Me || Causer->GetInstigator() == Me || Causer->GetOwner() == Me);
	J->SetBoolField(TEXT("causer_is_player"), bCauserPlayer);
	J->SetBoolField(TEXT("by_player"), bCauserPlayer || (PC && InstigatedBy == PC));
	if (bProbeDamage) J->SetBoolField(TEXT("probe"), true);   // damage applied by a `damage` trace step
    J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(W));
	WriteEngineEvent(TEXT("damage"), J);
}

void UGameObserveSubsystem::OnPawnHit(AActor* Self, AActor* Other, FVector NormalImpulse, const FHitResult& Hit)
{
	// at most one row per other actor every 30 frames (a pawn pressed against a wall reports a blocking hit every frame)
	int64& Last = LastHitFrame.FindOrAdd(Other, -1000);
	if (Frame - Last < 30) return;
	Last = Frame;
	if (!EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("self_class"), TO_Class(Self));
	J->SetStringField(TEXT("other_class"), TO_Class(Other)); J->SetStringField(TEXT("other"), Other ? Other->GetName() : FString());
	J->SetArrayField(TEXT("other_tags"), TO_Tags(Other));
	J->SetBoolField(TEXT("other_pawn"), Other && Other->IsA<APawn>());
	if (UPrimitiveComponent* C = Hit.GetComponent()) J->SetStringField(TEXT("component"), C->GetName());
	J->SetField(TEXT("at"), TO_Vec(Hit.ImpactPoint));
	J->SetNumberField(TEXT("impulse"), FMath::RoundToDouble(NormalImpulse.Size()));
	J->SetNumberField(TEXT("normal_z"), FMath::RoundToDouble(Hit.ImpactNormal.Z * 100.0) / 100.0);
	J->SetNumberField(TEXT("self_speed"), Self ? FMath::RoundToDouble(Self->GetVelocity().Size()) : 0.0);
	J->SetNumberField(TEXT("other_speed"), Other ? FMath::RoundToDouble(Other->GetVelocity().Size()) : 0.0);
	WriteEngineEvent(TEXT("hit"), J);
}

void UGameObserveSubsystem::OnPawnOverlap(AActor* Self, AActor* Other)
{
	int64& Last = LastOverlapFrame.FindOrAdd(Other, -1000);
	if (Frame - Last < 30) return;
	Last = Frame;
	if (!EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("self_class"), TO_Class(Self));
	J->SetStringField(TEXT("other_class"), TO_Class(Other)); J->SetStringField(TEXT("other"), Other ? Other->GetName() : FString());
	J->SetArrayField(TEXT("other_tags"), TO_Tags(Other));
	J->SetBoolField(TEXT("other_pawn"), Other && Other->IsA<APawn>());
	if (Other) J->SetField(TEXT("other_loc"), TO_Vec(Other->GetActorLocation()));
	WriteEngineEvent(TEXT("overlap"), J);
}

void UGameObserveSubsystem::TickProbe(UWorld* World)
{
	if (!World) return;
	if (World != BoundWorld.Get() && World->IsGameWorld()) BindWorld(World);   // fallback if the init delegate was missed
	APlayerController* PC = World->GetFirstPlayerController();
	APawn* P = PC ? PC->GetPawn() : nullptr;
	if (World != LastTickWorld.Get())
	{
		LastTickWorld = World; bPossessKnown = false; bPauseKnown = false;
		if(bGoalActive) { GoalLastAimFrame=-1;GoalLastAxisX=GoalLastAxisY=0;GoalMouseGainX=4;GoalMouseGainY=-4;GoalAimStableFrames=0;GoalAimTargetName.Reset(); GoalActor.Reset();GoalLOSHeldTarget.Reset();GoalFightAttackReleaseFrame=-1;GoalCombatAimNextFrame=GoalCombatAimPressFrame=-1;bGoalCombatAimRepressPending=false; bGoalApproaching=false; bGotoActive=false; PathPoints.Reset(); HeldKeys.Reset(); KeyReleaseFrames.Reset(); GoalLastProgress=Frame; }
		int32 Actors = 0, Pawns = 0;
		for (TActorIterator<AActor> It(World); It; ++It) { ++Actors; if (It->IsA<APawn>()) ++Pawns; }
		TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("map"), World->GetMapName()); J->SetNumberField(TEXT("actors"), Actors); J->SetNumberField(TEXT("pawns"), Pawns);
        J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(World));
		WriteEngineEvent(TEXT("map_loaded"), J);
		ScanSaveGames(bSaveScanned);
	}
	// spawn rows (one tick late, frame = spawn frame); pawns and tagged actors only, capped per class
	if (PendingSpawns.Num())
	{
		TArray<TPair<TWeakObjectPtr<AActor>, int64>> Q = MoveTemp(PendingSpawns); PendingSpawns.Reset();
		for (auto& E : Q) if (AActor* A = E.Key.Get()) WriteSpawnRow(A, E.Value);
	}
	// possession of the first player controller
	if (!bPossessKnown || P != LastPlayerPawn.Get())
	{
		const FString NewC = TO_Class(P), NewN = P ? P->GetName() : FString();
		if (!bPossessKnown || NewN != LastPlayerPawnName)
		{
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("old_class"), bPossessKnown ? LastPlayerPawnClass : FString()); J->SetStringField(TEXT("new_class"), NewC);
			J->SetStringField(TEXT("old"), bPossessKnown ? LastPlayerPawnName : FString()); J->SetStringField(TEXT("new"), NewN);
			J->SetBoolField(TEXT("initial"), !bPossessKnown);
			if (P) { const FString Mv = TO_Class(P->GetMovementComponent()); J->SetBoolField(TEXT("vehicle"), Mv.Contains(TEXT("Vehicle")) || Mv.Contains(TEXT("Wheeled"))); J->SetStringField(TEXT("movement"), Mv); }
			if (APawn* Old = LastPlayerPawn.Get()) J->SetNumberField(TEXT("from_speed"), FMath::RoundToDouble(Old->GetVelocity().Size()));
			WriteEngineEvent(TEXT("possess"), J);
		}
		bPossessKnown = true; LastPlayerPawn = P; LastPlayerPawnClass = NewC; LastPlayerPawnName = NewN;
		PrevPose.Reset(); PrevPoseComp.Reset();
	}
	// hit / overlap bindings follow the player's pawn
	if (HitBoundPawn.Get() != P)
	{
		if (APawn* Old = HitBoundPawn.Get())
		{
			Old->OnActorHit.RemoveDynamic(this, &UGameObserveSubsystem::OnPawnHit);
			Old->OnActorBeginOverlap.RemoveDynamic(this, &UGameObserveSubsystem::OnPawnOverlap);
		}
		if (P)
		{
			P->OnActorHit.AddUniqueDynamic(this, &UGameObserveSubsystem::OnPawnHit);
			P->OnActorBeginOverlap.AddUniqueDynamic(this, &UGameObserveSubsystem::OnPawnOverlap);
		}
		HitBoundPawn = P;
	}
	// pause transitions
	const bool bPaused = World->IsPaused();
	if (!bPauseKnown || bPaused != bLastPaused)
	{
		if (bPauseKnown || bPaused)
		{
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>(); J->SetBoolField(TEXT("paused"), bPaused);
			WriteEngineEvent(TEXT("pause"), J);
		}
		bPauseKnown = true; bLastPaused = bPaused;
	}
	if (PC && AimActor.IsValid() && Frame <= AimUntil)
	{
		FVector Origin, Ext; AimActor->GetActorBounds(true, Origin, Ext);
		if (Ext.IsNearlyZero()) Origin = AimActor->GetActorLocation();
		FVector Eye; FRotator EyeRot; PC->GetPlayerViewPoint(Eye, EyeRot);
		PC->SetControlRotation((Origin - Eye).Rotation());
	}
	if (bNotifyRigidHits && P)
		if (UPrimitiveComponent* Root = Cast<UPrimitiveComponent>(P->GetRootComponent()))
			if (Root->IsSimulatingPhysics() && !Root->BodyInstance.bNotifyRigidBodyCollision) Root->SetNotifyRigidBodyCollision(true);
	if (Frame % 2 == 0) { ScanWatchedTags(World); if (!ContactPairs.IsEmpty()) { for (auto It=ContactComponents.CreateIterator(); It; ++It) if (!It->IsValid()) It.RemoveCurrent(); for (TActorIterator<AActor> It(World); It; ++It) BindContactActor(*It); } }
	if (PC && P) RecordTrack(PC, P);
	if (Frame % 30 == 0) ScanSaveGames(true);
	if (Frame % 300 == 0) SweepDamageBindings(World, true);   // world-partition / streamed actors are loaded, not spawned
	if (RecentlyDamaged.Num() > 256)
		for (auto It = RecentlyDamaged.CreateIterator(); It; ++It) if (!It.Key().IsValid() || Frame - It.Value() > 300) It.RemoveCurrent();
}

void UGameObserveSubsystem::RecordTrack(APlayerController* PC, APawn* P)
{
	const FVector L = P->GetActorLocation(), V = P->GetVelocity();
	const FRotator CR = PC->GetControlRotation();
	int32 Ground = -1, Mode = -1;
	if (UCharacterMovementComponent* CM = Cast<UCharacterMovementComponent>(P->GetMovementComponent()))
	{
		Ground = CM->IsMovingOnGround() ? 1 : 0; Mode = (int32)CM->MovementMode.GetValue();
	}
	const bool bPhys = TO_IsPhys(P);
	float PD = -1.f, PV = -1.f;
	USkinnedMeshComponent* SC = TO_MainSkel(P);
	if (SC)
	{
		if (PrevPoseComp.Get() != SC) { PrevPose.Reset(); PrevPoseComp = SC; }
		PD = TO_PoseDelta(SC, PrevPose, 256);
		PV = PoseDeviation(SC);
		const FString Anim = TO_AnimName(SC);
		if (Anim != LastTrackAnim)
		{
			LastTrackAnim = Anim;
			TrackAnims.Add(MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{ MakeShared<FJsonValueNumber>((double)Frame), MakeShared<FJsonValueString>(Anim) }));
		}
	}
	auto N = [](double X) { return MakeShared<FJsonValueNumber>(FMath::RoundToDouble(X)); };
	TrackRows.Add(MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{
		N((double)Frame), N(SimTime * 1000.0), N(L.X), N(L.Y), N(L.Z), N(V.X), N(V.Y), N(V.Z), N(CR.Yaw), N(CR.Pitch),
		N(Ground), N(Mode), N(bPhys ? 1 : 0), N(PD < 0 ? -1.0 : PD * 10.0), N(PV < 0 ? -1.0 : PV * 10.0),
		N(FVector::DotProduct(V, P->GetActorForwardVector())), N(TO_IsVehicle(P) ? 1 : 0) }));
	if (TrackRows.Num() >= 120) FlushTrack();
}

void UGameObserveSubsystem::FlushTrack()
{
	if (!TrackRows.Num()) { TrackAnims.Reset(); return; }
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("t"), TEXT("track"));
	J->SetNumberField(TEXT("frame"), (double)Frame);
	static const TCHAR* Cols[] = { TEXT("f"), TEXT("ms"), TEXT("x"), TEXT("y"), TEXT("z"), TEXT("vx"), TEXT("vy"), TEXT("vz"), TEXT("yaw"), TEXT("pitch"),
		TEXT("ground"), TEXT("mode"), TEXT("phys"), TEXT("pose_d_mm"), TEXT("pose_dev_mm"), TEXT("fw"), TEXT("veh") };
	TArray<TSharedPtr<FJsonValue>> CJ; for (const TCHAR* C : Cols) CJ.Add(MakeShared<FJsonValueString>(C));
	J->SetArrayField(TEXT("cols"), CJ);
	J->SetArrayField(TEXT("rows"), TrackRows);
	J->SetStringField(TEXT("pawn"), LastPlayerPawnClass);
	if (TrackAnims.Num()) J->SetArrayField(TEXT("anims"), TrackAnims);
	WriteLine(ToJson(J));
	TrackRows.Reset(); TrackAnims.Reset();
}

void UGameObserveSubsystem::ScanSaveGames(bool bEmit)
{
	const FString Dir = FPaths::ProjectSavedDir() / TEXT("SaveGames");
	TMap<FString, TPair<int64, int64>> Now;
	IFileManager::Get().IterateDirectoryStat(*Dir, [&Now](const TCHAR* Path, const FFileStatData& St)
	{
		if (!St.bIsDirectory) Now.Add(FPaths::GetCleanFilename(Path), TPair<int64, int64>(St.FileSize, St.ModificationTime.GetTicks()));
		return true;
	});
	if (bEmit)
	{
		for (auto& KV : Now)
		{
			const TPair<int64, int64>* Old = SaveFiles.Find(KV.Key);
			if (Old && *Old == KV.Value) continue;
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("file"), KV.Key); J->SetNumberField(TEXT("size"), (double)KV.Value.Key);
			J->SetStringField(TEXT("change"), Old ? TEXT("modified") : TEXT("created"));
			WriteEngineEvent(TEXT("save_file"), J);
			if (SaveFields.Num()) {
				TArray<uint8> Bytes;
				if(FFileHelper::LoadFileToArray(Bytes,*(Dir/KV.Key))) if(USaveGame* Save=UGameplayStatics::LoadGameFromMemory(Bytes)) {
					TSharedRef<FJsonObject> D=MakeShared<FJsonObject>(); D->SetStringField(TEXT("file"),KV.Key); D->SetStringField(TEXT("content_base64"),FBase64::Encode(Bytes)); TSharedRef<FJsonObject> Values=MakeShared<FJsonObject>();
					for(const FString& Field:SaveFields) if(FProperty* P=Save->GetClass()->FindPropertyByName(FName(*Field))) {const void* Ptr=P->ContainerPtrToValuePtr<void>(Save); if(FNumericProperty* NP=CastField<FNumericProperty>(P)) Values->SetNumberField(Field,NP->IsFloatingPoint()?NP->GetFloatingPointPropertyValue(Ptr):(double)NP->GetSignedIntPropertyValue(Ptr)); else if(FBoolProperty* BP=CastField<FBoolProperty>(P))Values->SetBoolField(Field,BP->GetPropertyValue(Ptr)); else if(FStrProperty* SP=CastField<FStrProperty>(P))Values->SetStringField(Field,SP->GetPropertyValue(Ptr));}
					D->SetObjectField(TEXT("fields"),Values); WriteEngineEvent(TEXT("save_decoded"),D);
				}
			}
		}
		for (auto& KV : SaveFiles) if (!Now.Contains(KV.Key))
		{
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("file"), KV.Key); J->SetStringField(TEXT("change"), TEXT("deleted"));
			WriteEngineEvent(TEXT("save_file"), J);
		}
	}
	SaveFiles = MoveTemp(Now); bSaveScanned = true;
}

void UGameObserveSubsystem::AddCensus(const TSharedRef<FJsonObject>& J, UWorld* World)
{
	APlayerController* PC = World->GetFirstPlayerController();
	APawn* Me = PC ? PC->GetPawn() : nullptr;
	const FVector MeL = Me ? Me->GetActorLocation() : FVector::ZeroVector;
	TMap<FString, int32> ByTag, ByTagLive, ByClass;
	struct FEnt { APawn* P; float D; bool bDamaged; bool bPhys; };
	TArray<FEnt> Ents;
	int32 N = 0;
	for (TActorIterator<APawn> It(World); It; ++It)
	{
		APawn* O = *It; if (!O || O == Me) continue;
		++N;
		BindActorDamage(O);
		// "live" = not simulating physics (no ragdoll) and not hidden: an engine-side proxy for alive
		const bool bPhys = TO_IsPhys(O), bLive = !bPhys && !O->IsHidden();
		for (const FName& T : O->Tags) { ByTag.FindOrAdd(T.ToString())++; if (bLive) ByTagLive.FindOrAdd(T.ToString())++; }
		ByClass.FindOrAdd(O->GetClass()->GetName())++;
		const int64* DF = RecentlyDamaged.Find(O);
		Ents.Add({ O, (float)FVector::Dist(O->GetActorLocation(), MeL), DF && Frame - *DF <= 300, bPhys });
	}
	Ents.Sort([](const FEnt& A, const FEnt& B) { return A.bDamaged != B.bDamaged ? A.bDamaged : A.D < B.D; });
	TSharedRef<FJsonObject> C = MakeShared<FJsonObject>();
	C->SetNumberField(TEXT("n"), N);
	TSharedRef<FJsonObject> TJ = MakeShared<FJsonObject>(); for (auto& KV : ByTag) TJ->SetNumberField(KV.Key, KV.Value);
	TSharedRef<FJsonObject> CJ = MakeShared<FJsonObject>(); for (auto& KV : ByClass) CJ->SetNumberField(KV.Key, KV.Value);
	TSharedRef<FJsonObject> LJ = MakeShared<FJsonObject>(); for (auto& KV : ByTagLive) LJ->SetNumberField(KV.Key, KV.Value);
	C->SetObjectField(TEXT("by_tag"), TJ); C->SetObjectField(TEXT("by_tag_live"), LJ); C->SetObjectField(TEXT("by_class"), CJ);
	TArray<TSharedPtr<FJsonValue>> L;
	TMap<TWeakObjectPtr<APawn>, TArray<FVector>> NewPose;
	if (bForceAnimUpdate)
		for (const FEnt& En : Ents)
			if (USkinnedMeshComponent* SC = TO_MainSkel(En.P)) { SC->VisibilityBasedAnimTickOption = EVisibilityBasedAnimTickOption::AlwaysTickPoseAndRefreshBones; SC->bEnableUpdateRateOptimizations = false; }
	for (int32 i = 0; i < Ents.Num() && i < CensusMax; ++i)
	{
		APawn* O = Ents[i].P;
		TSharedRef<FJsonObject> E = MakeShared<FJsonObject>();
		E->SetStringField(TEXT("id"), O->GetName()); E->SetStringField(TEXT("class"), O->GetClass()->GetName());
		E->SetArrayField(TEXT("tags"), TO_Tags(O)); E->SetField(TEXT("loc"), TO_Vec(O->GetActorLocation()));
		E->SetNumberField(TEXT("speed"), FMath::RoundToDouble(O->GetVelocity().Size()));
		E->SetNumberField(TEXT("dist"), FMath::RoundToDouble(Ents[i].D));
		if (Ents[i].bPhys) E->SetBoolField(TEXT("phys"), true);
		if (O->IsHidden()) E->SetBoolField(TEXT("hidden"), true);
		if (!O->GetController()) E->SetBoolField(TEXT("no_controller"), true);
		// rendered = drawn on screen within the last 0.25 s (skeletal meshes that are not rendered may skip their pose update);
		// size = largest horizontal extent of the colliding components (cm), e.g. to tell characters from vehicles
		E->SetBoolField(TEXT("rendered"), O->WasRecentlyRendered(0.25f));
		E->SetBoolField(TEXT("character"), O->IsA(ACharacter::StaticClass()));   // a Character pawn (walking characters, not vehicles)
		// leg pose (TO_LegPose) of on-screen pawns within 40 m
		if (Ents[i].D < 4000.f && O->WasRecentlyRendered(0.25f)) if (TSharedPtr<FJsonObject> LP = TO_LegPose(O)) E->SetObjectField(TEXT("legs"), LP);
		{ const FVector Ext = O->GetComponentsBoundingBox(false).GetSize(); E->SetNumberField(TEXT("size"), FMath::RoundToDouble(FMath::Max(Ext.X, Ext.Y))); }
		if (USkinnedMeshComponent* SC = TO_MainSkel(O))
		{
			E->SetBoolField(TEXT("skel"), true);
			TArray<FVector> Prev; if (TArray<FVector>* F = CensusPose.Find(O)) Prev = MoveTemp(*F);
			const float PD = TO_PoseDelta(SC, Prev, 32);
			if (PD >= 0.f) E->SetNumberField(TEXT("pose_d_mm"), FMath::RoundToDouble(PD * 10.0));
			NewPose.Add(O, MoveTemp(Prev));
		}
		L.Add(MakeShared<FJsonValueObject>(E));
	}
	CensusPose = MoveTemp(NewPose);
	C->SetArrayField(TEXT("list"), L);
	// other vehicle-sized / vehicle-movement pawns: [id, speed, x, y] (traffic)
	TArray<TSharedPtr<FJsonValue>> VJ;
	for (const FEnt& En : Ents)
	{
		if (VJ.Num() >= 80) break;
		if (!TO_IsVehicle(En.P)) continue;
		const FVector VL = En.P->GetActorLocation();
		VJ.Add(MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{ MakeShared<FJsonValueString>(En.P->GetName()),
			MakeShared<FJsonValueNumber>(FMath::RoundToDouble(En.P->GetVelocity().Size())), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(VL.X)), MakeShared<FJsonValueNumber>(FMath::RoundToDouble(VL.Y)) }));
	}
	if (VJ.Num()) C->SetArrayField(TEXT("vehicles"), VJ);
	// watched public tags over ALL actors (not only pawns), from the latest tag scan
	TMap<FName, int32> Counts;
	TMap<FName, TArray<TSharedPtr<FJsonValue>>> Lists;
	auto AddWatched = [&](AActor* Actor, uint32 Mask)
	{
		AActor* A = Actor; if (!IsValid(A)) return;
		for (int32 b = 0; b < WatchTags.Num(); ++b)
		{
			if (!(Mask & (1u << b))) continue;
			Counts.FindOrAdd(WatchTags[b])++;
			TArray<TSharedPtr<FJsonValue>>& LL = Lists.FindOrAdd(WatchTags[b]);
			if (LL.Num() >= 40) continue;
			TSharedRef<FJsonObject> E = MakeShared<FJsonObject>();
			E->SetStringField(TEXT("id"), A->GetName()); E->SetStringField(TEXT("class"), TO_Class(A));
			if (GTO_Roles.Num() && !A->Tags.Contains(WatchTags[b])) E->SetBoolField(TEXT("alias"), true);
			E->SetField(TEXT("loc"), TO_Vec(A->GetActorLocation()));
			E->SetNumberField(TEXT("speed"), FMath::RoundToDouble(A->GetVelocity().Size()));
			if (A->IsHidden()) E->SetBoolField(TEXT("hidden"), true);
			if (AActor* Par = A->GetAttachParentActor()) E->SetStringField(TEXT("attached_to"), Par->GetName());
			if (APawn* AP = Cast<APawn>(A)) { if (AP->GetController()) E->SetBoolField(TEXT("ctl"), true); if (TO_IsPhys(AP)) E->SetBoolField(TEXT("phys"), true); }
			LL.Add(MakeShared<FJsonValueObject>(E));
		}
	};
	if (CensusPriority == TEXT("nearest") || CensusPriority == TEXT("active_goal"))
	{
		struct FWatchedEntry { AActor* Actor; uint32 Mask; double Distance; bool Active; FString Identity; };
		TArray<FWatchedEntry> Ordered;
		for (auto& KV : WatchedMask) if (AActor* A = KV.Key.Get()) if (IsValid(A))
			Ordered.Add({A, KV.Value, FVector::DistSquared(A->GetActorLocation(), MeL), CensusPriority == TEXT("active_goal") && ((bGoalActive && GoalActor.Get() == A) || (bGotoActive && GotoActor.Get() == A)), A->GetName()});
		Ordered.Sort([](const FWatchedEntry& A, const FWatchedEntry& B) { if (A.Active != B.Active) return A.Active; if (A.Distance != B.Distance) return A.Distance < B.Distance; return A.Identity < B.Identity; });
		for (const FWatchedEntry& Entry : Ordered) AddWatched(Entry.Actor, Entry.Mask);
		C->SetStringField(TEXT("tagged_priority"), CensusPriority);
	}
	else
	{
		// Preserve legacy TMap iteration, row fields, counts and cap without an opt-in.
		for (auto& KV : WatchedMask) AddWatched(KV.Key.Get(), KV.Value);
	}
	TSharedRef<FJsonObject> AJ = MakeShared<FJsonObject>();
	for (const FName& T : WatchTags) AJ->SetNumberField(T.ToString(), Counts.FindRef(T));
	C->SetObjectField(TEXT("tags_all"), AJ);
	TSharedRef<FJsonObject> TGJ = MakeShared<FJsonObject>();
	for (auto& KV : Lists) TGJ->SetArrayField(KV.Key.ToString(), KV.Value);
	C->SetObjectField(TEXT("tagged"), TGJ);
	J->SetObjectField(TEXT("census"), C);
}

AActor* UGameObserveSubsystem::ResolveActor(UWorld* World, const TSharedPtr<FJsonObject>& Spec, bool bDefaultNearest, TArray<AActor*>* OutAll) const
{
	// {"tag": T, "class": regex, "name": exact, "nearest": true, "pawns_only": false, "include_player": false}
	if (!World || !Spec.IsValid()) return nullptr;
	FString Tag, ClassRx, Name; Spec->TryGetStringField(TEXT("tag"), Tag); Spec->TryGetStringField(TEXT("class"), ClassRx); Spec->TryGetStringField(TEXT("name"), Name);
	bool bNearest = bDefaultNearest, bPawns = false, bInclPlayer = false;
	Spec->TryGetBoolField(TEXT("nearest"), bNearest); Spec->TryGetBoolField(TEXT("pawns_only"), bPawns); Spec->TryGetBoolField(TEXT("include_player"), bInclPlayer);
	if (Tag.IsEmpty() && ClassRx.IsEmpty() && Name.IsEmpty()) return nullptr;
	APlayerController* PC = World->GetFirstPlayerController();
	APawn* Me = PC ? PC->GetPawn() : nullptr;
	FVector From = Me ? Me->GetActorLocation() : FVector::ZeroVector;
	if (!Me && PC) { FRotator R; PC->GetPlayerViewPoint(From, R); }
	const FName TagN(*Tag);
	TUniquePtr<FRegexPattern> Pat; if (!ClassRx.IsEmpty()) Pat = MakeUnique<FRegexPattern>(ClassRx, ERegexPatternFlags::CaseInsensitive);
	AActor* Best = nullptr; double BestD = 1e30;
	for (TActorIterator<AActor> It(World); It; ++It)
	{
		AActor* A = *It;
		if (!IsValid(A) || (A == Me && !bInclPlayer) || (bPawns && !A->IsA<APawn>())) continue;
		if (!Tag.IsEmpty() && !A->ActorHasTag(TagN)) continue;
		if (!Name.IsEmpty() && A->GetName() != Name) continue;
		if (Pat) { FRegexMatcher M(*Pat, A->GetClass()->GetName()); if (!M.FindNext()) continue; }
		if (OutAll) OutAll->Add(A);
		const double D = FVector::DistSquared(A->GetActorLocation(), From);
		if (!Best || (bNearest && D < BestD)) { Best = A; BestD = D; }
	}
	return Best;
}

bool UGameObserveSubsystem::ResolvePoint(UWorld* World, const TSharedPtr<FJsonValue>& V, FVector& Out, FString& Desc) const
{
	if (!V.IsValid()) return false;
	FString S;
	if (V->TryGetString(S))
	{
		APlayerController* PC = World->GetFirstPlayerController();
		if (S == TEXT("player") && PC && PC->GetPawn()) { Out = PC->GetPawn()->GetActorLocation(); Desc = TEXT("player"); return true; }
		return false;
	}
	const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
	if (V->TryGetArray(Arr) && Arr->Num() >= 3) { Out = FVector((*Arr)[0]->AsNumber(), (*Arr)[1]->AsNumber(), (*Arr)[2]->AsNumber()); Desc = TEXT("point"); return true; }
	if (V->Type == EJson::Object)
		if (AActor* A = ResolveActor(World, V->AsObject(), true, nullptr)) { Out = A->GetActorLocation(); Desc = A->GetName(); return true; }
	return false;
}

void UGameObserveSubsystem::StartGoto(UWorld* World, APlayerController* PC, const FVector& Target, float Radius, int64 MaxFrames, bool bUseNav)
{
	GotoFightVerticalTolerance=-1;bGotoFightLOS=bGotoFightCompletePathRequired=false;
	GotoTarget = Target; GotoPathTarget = Target; GotoRepathFrame = Frame; bGotoNav = bUseNav;
	GotoRadius = Radius; GotoStart = Frame; GotoDeadline = Frame + MaxFrames; LastProgressFrame = Frame; BestDist = 1e30f;
	bGotoActive = true;
	PathPoints.Reset(); PathIdx = 0; bGotoNativePathComplete=false;
	FVector NavTarget = GotoTarget;
	if (UNavigationSystemV1* NS = bUseNav ? FNavigationSystem::GetCurrent<UNavigationSystemV1>(World) : nullptr)
	{
		FNavLocation Proj;
		if (NS->ProjectPointToNavigation(GotoTarget, Proj, FVector(500.f, 500.f, 1000.f))) NavTarget = Proj.Location;
	}
	if (bUseNav && PC && PC->GetPawn())
		if (UNavigationPath* NP = UNavigationSystemV1::FindPathToLocationSynchronously(World, PC->GetPawn()->GetActorLocation(), NavTarget))
			if (NP->IsValid() && NP->PathPoints.Num() > 1) { PathPoints = NP->PathPoints; PathIdx = 1; bGotoNativePathComplete=!NP->IsPartial(); }
}

void UGameObserveSubsystem::TickCapture(UWorld* World)
{
	if (!bCaptureActive) return;
	if (--CaptureFramesLeft > 0) return;
	// [VERSION 10] the capture view has now been rendered (its textures requested): wait for them, render 2 more frames
	const bool bWaitAssets=WaitRenderAssets(CaptureName,TEXT("capture_view"));
	if(bAssetWaitFailed){bCaptureActive=false;auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("name"),CaptureName);J->SetBoolField(TEXT("ok"),false);J->SetStringField(TEXT("reason"),TEXT("asset_not_ready"));WriteProbe(TEXT("capture_failure"),J);StepReadyFrame=Frame;return;}
	if (bWaitAssets) { ++AssetRounds; CaptureFramesLeft = AssetSettleFrames(); AssetSettleUntil = Frame + CaptureFramesLeft + 1; return; }
	bCaptureActive = false;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("name"), CaptureName);
	bool bOk = false;
	if (IsValid(CaptureActor) && CaptureRT)
	{
		USceneCaptureComponent2D* CC = CaptureActor->GetCaptureComponent2D();
		CC->CaptureScene();
		CC->bCaptureEveryFrame = false;
		TArray<FColor> Px;
		if (FTextureRenderTargetResource* Res = CaptureRT->GameThread_GetRenderTargetResource())
			if (Res->ReadPixels(Px) && Px.Num() == CaptureW * CaptureH)
			{
				double Sum = 0.0;
				for (FColor& C : Px) { C.A = 255; Sum += (C.R + C.G + C.B) / 3.0; }
				TArray64<uint8> Png;
				FImageUtils::PNGCompressImageArray(CaptureW, CaptureH, TArrayView64<const FColor>(Px.GetData(), Px.Num()), Png);
				const FString Dir = ShotDir.IsEmpty() ? FPaths::ProjectSavedDir() / TEXT("GameShots") : ShotDir;
				bOk = FFileHelper::SaveArrayToFile(Png, *(Dir / (CaptureName + TEXT(".png"))));
				J->SetNumberField(TEXT("mean"), FMath::RoundToDouble(Sum / Px.Num()));
			}
	}
	J->SetBoolField(TEXT("ok"), bOk);
	WriteProbe(TEXT("capture"), J);
	StepReadyFrame = Frame;
}


uint32 UGameObserveSubsystem::WatchMaskOf(const AActor* A) const
{
	uint32 M = 0;
	if (A && A->Tags.Num())
		for (int32 b = 0; b < WatchTags.Num(); ++b) if (A->Tags.Contains(WatchTags[b])) M |= (1u << b);
	if (A && GTO_Roles.Num()) { TArray<FName> Alias; TO_AliasRoles(A, Alias); for (const FName& N : Alias) { const int32 b = WatchTags.IndexOfByKey(N); if (b != INDEX_NONE) M |= (1u << b); } }
	return M;
}

void UGameObserveSubsystem::EmitTagRow(AActor* A, int32 Bit, bool bGained, bool bDestroyed)
{
	if (!A || !EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("tag"), WatchTags[Bit].ToString());
	if (GTO_Roles.Num() && !A->Tags.Contains(WatchTags[Bit])) J->SetBoolField(TEXT("alias"), true);
	J->SetStringField(TEXT("class"), TO_Class(A)); J->SetStringField(TEXT("actor"), A->GetName());
	J->SetField(TEXT("loc"), TO_Vec(A->GetActorLocation())); J->SetBoolField(TEXT("pawn"), A->IsA<APawn>());
	if (!bGained) J->SetBoolField(TEXT("destroyed"), bDestroyed);
    J->SetNumberField(TEXT("world_id"), (double)ReportWorldToken(A ? A->GetWorld() : nullptr));
	WriteEngineEvent(bGained ? TEXT("tag_gained") : TEXT("tag_lost"), J);
}

void UGameObserveSubsystem::BindDamageDelegateTaps(UWorld* World)
{
	for (auto It = GTO_DamageDelegates.Bound.CreateIterator(); It; ++It) if (!It.Key().IsValid()) { if (It.Value().IsValid()) It.Value()->UnbindPassive(); It.RemoveCurrent(); }
	for (TActorIterator<AActor> It(World); It; ++It)
	{
		AActor* A = *It;
		if (!IsValid(A) || GTO_DamageDelegates.Seen.Contains(A)) continue;
		const FTODamageDelegateSpec* Spec = GTO_DamageDelegates.Match(A);
		if (!Spec) continue;   // not yet matching (tags may be added later); re-checked next scan
		GTO_DamageDelegates.Seen.Add(A);
		const FTODamageDelegateSpec S = *Spec;
		TStrongObjectPtr<UGameObserveDelegateTap> Tap(NewObject<UGameObserveDelegateTap>());
		FString Error; TWeakObjectPtr<UGameObserveSubsystem> Self(this);
		const bool bOk = Tap->BindPassive(A, S.Delegate, {S.Amount}, {S.Instigator, S.Causer, S.CauserOwner}, [Self, S](AActor* Victim, UFunction* F, void* Params)
		{
			UGameObserveSubsystem* Sub = Self.Get(); UWorld* W = Victim ? Victim->GetWorld() : nullptr;
			if (!Sub || !W || W != Sub->BoundWorld.Get()) return;
			FNumericProperty* AP = FindFProperty<FNumericProperty>(F, S.Amount);
			if (!AP) return;
			const double Amount = AP->GetFloatingPointPropertyValue(AP->ContainerPtrToValuePtr<void>(Params));
			if (!FMath::IsFinite(Amount)) return;
			Sub->RecentlyDamaged.Add(Victim, Sub->Frame);
			if (!Sub->EventBudget()) return;
			AActor* Inst = TO_TapActor(F, Params, S.Instigator); AActor* Causer = TO_TapActor(F, Params, S.Causer); AActor* Owner = TO_TapActor(F, Params, S.CauserOwner);
			if (!Owner && Causer) Owner = Causer->GetOwner();
			APlayerController* PC = W->GetFirstPlayerController(); APawn* Me = PC ? PC->GetPawn() : nullptr;
			auto IsMe = [&](AActor* X) { return Me && X && (X == Me || X == PC); };
			const bool bInstPlayer = IsMe(Inst);
			const bool bCauserPlayer = Me && Causer && (IsMe(Causer) || Causer->GetInstigator() == Me || Causer->GetOwner() == Me || IsMe(Owner));
			TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("hook"), TEXT("delegate")); J->SetStringField(TEXT("delegate"), S.Delegate.ToString());
			J->SetNumberField(TEXT("amount"), Amount);
			J->SetStringField(TEXT("victim_class"), TO_Class(Victim)); J->SetStringField(TEXT("victim"), Victim->GetName());
			J->SetArrayField(TEXT("victim_tags"), TO_Tags(Victim)); J->SetField(TEXT("victim_loc"), TO_Vec(Victim->GetActorLocation()));
			J->SetBoolField(TEXT("victim_is_player"), Me && Victim == Me); J->SetBoolField(TEXT("victim_pawn"), Victim->IsA<APawn>());
			J->SetStringField(TEXT("instigator_class"), TO_Class(Inst)); J->SetBoolField(TEXT("instigator_is_player"), bInstPlayer); J->SetArrayField(TEXT("instigator_tags"), TO_Tags(Inst));
			J->SetStringField(TEXT("causer_class"), TO_Class(Causer)); J->SetArrayField(TEXT("causer_tags"), TO_Tags(Causer));
			J->SetStringField(TEXT("causer_owner"), Owner ? Owner->GetName() : FString()); J->SetArrayField(TEXT("causer_owner_tags"), TO_Tags(Owner));
			J->SetStringField(TEXT("causer_instigator"), Causer && Causer->GetInstigator() ? Causer->GetInstigator()->GetName() : FString()); J->SetArrayField(TEXT("causer_instigator_tags"), TO_Tags(Causer ? Causer->GetInstigator() : nullptr));
			J->SetBoolField(TEXT("causer_is_player"), bCauserPlayer); J->SetBoolField(TEXT("by_player"), bCauserPlayer || bInstPlayer);
			J->SetNumberField(TEXT("world_id"), (double)Sub->ReportWorldToken(W));
			Sub->WriteEngineEvent(TEXT("damage"), J);
		}, Error);
		if (bOk) GTO_DamageDelegates.Bound.Add(A, MoveTemp(Tap));
		else if (!GTO_DamageDelegates.ReportedFailure.Contains(A->GetClass()))
		{
			GTO_DamageDelegates.ReportedFailure.Add(A->GetClass());
			TSharedRef<FJsonObject> PJ = MakeShared<FJsonObject>(); PJ->SetBoolField(TEXT("ok"), false); PJ->SetStringField(TEXT("class"), TO_Class(A)); PJ->SetStringField(TEXT("error"), Error);
			WriteProbe(TEXT("damage_delegate_bind"), PJ);
		}
	}
}

void UGameObserveSubsystem::ScanWatchedTags(UWorld* World)
{
	// every 2 frames: which actors carry which watched tag. Rows when an actor gains a tag (spawned with it or tag added) or loses
	// it (tag removed; destruction is reported from the destroy handler with destroyed:true). Actors carrying a tag at the first scan
	// of a map are the baseline (no rows).
	const uint32 Silent = TagBaselineBits; TagBaselineBits = 0;
	if (GTO_DamageDelegates.Specs.Num()) BindDamageDelegateTaps(World);
	for (TActorIterator<AActor> It(World); It; ++It)
	{
		AActor* A = *It;
		if (!IsValid(A)) continue;
		const uint32 M = WatchMaskOf(A);
		uint32* Old = WatchedMask.Find(A);
		if (!M && !Old) continue;
		const uint32 O = Old ? *Old : 0;
		if (M != O)
			for (int32 b = 0; b < WatchTags.Num(); ++b)
			{
				const uint32 Bit = 1u << b;
				if (Silent & Bit) continue;
				if ((M & Bit) && !(O & Bit)) EmitTagRow(A, b, true, false);
				else if (!(M & Bit) && (O & Bit)) EmitTagRow(A, b, false, false);
			}
		if (M) WatchedMask.Add(A, M); else WatchedMask.Remove(A);
		if (!M) continue;
		if (!HitBoundTagged.Contains(A))
		{
			A->OnActorHit.AddUniqueDynamic(this, &UGameObserveSubsystem::OnTaggedHit);
			HitBoundTagged.Add(A);
		}
		if (bNotifyRigidHits)
			if (UPrimitiveComponent* Root = Cast<UPrimitiveComponent>(A->GetRootComponent()))
				if (Root->IsSimulatingPhysics() && !Root->BodyInstance.bNotifyRigidBodyCollision) Root->SetNotifyRigidBodyCollision(true);
	}
	for (auto It = WatchedMask.CreateIterator(); It; ++It) if (!It.Key().IsValid()) It.RemoveCurrent();
}

void UGameObserveSubsystem::OnTaggedHit(AActor* Self, AActor* Other, FVector NormalImpulse, const FHitResult& Hit)
{
	UWorld* W = Self ? Self->GetWorld() : nullptr;
	APlayerController* PC = W ? W->GetFirstPlayerController() : nullptr;
	if (!Self || (PC && PC->GetPawn() == Self)) return;   // the player's pawn has its own `hit` rows
	const uint64 Key = (uint64)(UPTRINT)Self ^ ((uint64)(UPTRINT)Other << 1);
	int64& Last = PairHitFrame.FindOrAdd(Key, -1000);
	if (Frame - Last < 15) return;
	Last = Frame;
	if (!EventBudget()) return;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("self_class"), TO_Class(Self)); J->SetStringField(TEXT("self"), Self->GetName()); J->SetArrayField(TEXT("self_tags"), TO_Tags(Self));
	J->SetBoolField(TEXT("self_player"), false);
	J->SetStringField(TEXT("other_class"), TO_Class(Other)); J->SetStringField(TEXT("other"), Other ? Other->GetName() : FString());
	J->SetArrayField(TEXT("other_tags"), TO_Tags(Other));
	J->SetBoolField(TEXT("other_pawn"), Other && Other->IsA<APawn>());
	J->SetBoolField(TEXT("other_player"), PC && Other && PC->GetPawn() == Other);
	J->SetField(TEXT("at"), TO_Vec(Hit.ImpactPoint));
	J->SetNumberField(TEXT("impulse"), FMath::RoundToDouble(NormalImpulse.Size()));
	J->SetNumberField(TEXT("self_speed"), FMath::RoundToDouble(Self->GetVelocity().Size()));
	J->SetNumberField(TEXT("other_speed"), Other ? FMath::RoundToDouble(Other->GetVelocity().Size()) : 0.0);
	WriteEngineEvent(TEXT("hit"), J);
}

void UGameObserveSubsystem::SnapshotGoalNumbers(const FString& Mark, UWorld* World)
{
	FGoalNumberBaseline Baseline; Baseline.World = World;
	for (const auto& Pair : Numbers) if (FMath::IsFinite(Pair.Value)) Baseline.Values.Add(Pair.Key, Pair.Value);
	GoalNumberBaselines.Add(Mark, MoveTemp(Baseline));
}

bool UGameObserveSubsystem::CheckWaitConditionEligible(UWorld* World,const TSharedPtr<FJsonObject>& C,bool& Available) const
{
 Available=true;if(!World){Available=false;return false;}if(!C.IsValid())return false;
 const TArray<TSharedPtr<FJsonValue>>* Sub=nullptr;
 if(C->TryGetArrayField(TEXT("all"),Sub)){
  bool Unknown=false;for(const auto& V:*Sub){if(V->Type!=EJson::Object)return false;bool Known=true;const bool Value=CheckWaitConditionEligible(World,V->AsObject(),Known);if(Known&&!Value)return false;if(!Known)Unknown=true;}Available=!Unknown;return !Unknown;
 }
 if(C->TryGetArrayField(TEXT("any"),Sub)){
  bool Unknown=false;for(const auto& V:*Sub){if(V->Type!=EJson::Object)continue;bool Known=true;const bool Value=CheckWaitConditionEligible(World,V->AsObject(),Known);if(Known&&Value)return true;if(!Known)Unknown=true;}Available=!Unknown;return false;
 }
 const TSharedPtr<FJsonObject>* Not=nullptr;if(C->TryGetObjectField(TEXT("not"),Not)){const bool Value=CheckWaitConditionEligible(World,*Not,Available);return Available&&!Value;}
 FString Pattern;
 if(C->TryGetStringField(TEXT("map"),Pattern))return CheckWaitCondition(World,C);
 if(C->TryGetStringField(TEXT("text"),Pattern)){TArray<TPair<FString,FString>> Texts;if(!TO_VisibleGoalTextsEligibleChecked(World,Texts)){Available=false;return false;}for(const auto& S:Texts){FRegexMatcher M(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),S.Value);if(M.FindNext())return true;}return false;}
 return CheckWaitCondition(World,C);
}

bool UGameObserveSubsystem::CheckWaitCondition(UWorld* World, const TSharedPtr<FJsonObject>& C) const
{
	// {"tag":T, "count_min"|"count_max"|"near"} | {"key":K,"min"|"max"} | {"speed_max"|"speed_min"} | {"possessed":"vehicle"|"foot"}
	// | {"all":[...]} | {"any":[...]}
	if (!C.IsValid() || !World) return false;
	const TArray<TSharedPtr<FJsonValue>>* Sub = nullptr;
	if (C->TryGetArrayField(TEXT("all"), Sub)) { for (auto& V : *Sub) if (V->Type != EJson::Object || !CheckWaitCondition(World, V->AsObject())) return false; return true; }
	if (C->TryGetArrayField(TEXT("any"), Sub)) { for (auto& V : *Sub) if (V->Type == EJson::Object && CheckWaitCondition(World, V->AsObject())) return true; return false; }
	const TSharedPtr<FJsonObject>* Not=nullptr; if(C->TryGetObjectField(TEXT("not"),Not))return !CheckWaitCondition(World,*Not);
	FString Pattern;
	if(C->TryGetStringField(TEXT("map"),Pattern)){FRegexMatcher M(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),World->GetMapName());return M.FindNext();}
	if(C->TryGetStringField(TEXT("text"),Pattern)){TArray<TPair<FString,FString>> Texts;TO_VisibleGoalTexts(World,Texts);for(const auto& S:Texts){FRegexMatcher M(FRegexPattern(Pattern,ERegexPatternFlags::CaseInsensitive),S.Value);if(M.FindNext())return true;}return false;}
	if(C->TryGetStringField(TEXT("str"),Pattern)){const FString* S=Strings.Find(FName(*Pattern));FString Equals;C->TryGetStringField(TEXT("equals"),Equals);return S&&*S==Equals;}
	const TSharedPtr<FJsonObject>* Relative = nullptr;
	const bool bDelta = C->TryGetObjectField(TEXT("number_delta_since"), Relative);
	if (bDelta || C->TryGetObjectField(TEXT("changed_since"), Relative))
	{
		FString MarkName, NumberKey;
		if (!(*Relative)->TryGetStringField(TEXT("mark"), MarkName) || !(*Relative)->TryGetStringField(TEXT("key"), NumberKey)) return false;
		const FGoalNumberBaseline* Baseline = GoalNumberBaselines.Find(MarkName);
		if (!Baseline || Baseline->World.Get() != World) return false;
		const double* Before = Baseline->Values.Find(FName(*NumberKey));
		const double* Current = Numbers.Find(FName(*NumberKey));
		if (!Before || !Current || !FMath::IsFinite(*Current)) return false;
		const double Delta = *Current - *Before;
		if (!FMath::IsFinite(Delta)) return false;
		if (!bDelta) return Delta != 0.0;
		double Minimum = 0.0, Maximum = 0.0;
		const bool bMinimum = (*Relative)->TryGetNumberField(TEXT("min"), Minimum);
		const bool bMaximum = (*Relative)->TryGetNumberField(TEXT("max"), Maximum);
		if ((!bMinimum && !bMaximum) || (bMinimum && (!FMath::IsFinite(Minimum) || Delta < Minimum)) || (bMaximum && (!FMath::IsFinite(Maximum) || Delta > Maximum))) return false;
		return true;
	}
	const TSharedPtr<FJsonObject>* Event=nullptr;
	if(C->TryGetObjectField(TEXT("engine_since"),Event)||C->TryGetObjectField(TEXT("event_since"),Event)) {FString Mark,Name,Tag;(*Event)->TryGetStringField(TEXT("mark"),Mark);(*Event)->TryGetStringField(TEXT("name"),Name);(*Event)->TryGetStringField(TEXT("tag"),Tag);const int64* Since=GoalMarks.Find(Mark);if(!Since)return false;double Need=1;(*Event)->TryGetNumberField(TEXT("count_min"),Need);int32 Count=0;for(auto& R:GoalEvents){double F=0;R->TryGetNumberField(TEXT("frame"),F);FString N;R->TryGetStringField(TEXT("name"),N);FString Type;R->TryGetStringField(TEXT("t"),Type);if((C->HasField(TEXT("engine_since"))&&Type!=TEXT("engine_event"))||F<*Since||(!Name.IsEmpty()&&Name!=N))continue;bool Match=Tag.IsEmpty();const TArray<TSharedPtr<FJsonValue>>* Tags=nullptr;if(R->TryGetArrayField(TEXT("tags"),Tags)||R->TryGetArrayField(TEXT("victim_tags"),Tags))for(auto& T:*Tags)if(T->AsString()==Tag)Match=true;if(Match)++Count;}return Count>=Need;}
	if(C->TryGetStringField(TEXT("saved_since"),Pattern)) {const int64* Since=GoalMarks.Find(Pattern);if(!Since)return false;for(auto& R:GoalEvents){FString N;double F=0;R->TryGetStringField(TEXT("name"),N);R->TryGetNumberField(TEXT("frame"),F);if(N==TEXT("save_file")&&F>=*Since)return true;}return false;}
	const TSharedPtr<FJsonObject>* ActorCondition=nullptr;
	if(C->TryGetObjectField(TEXT("alive"),ActorCondition)) {AActor* A=ResolveActor(World,*ActorCondition,true,nullptr);return A&&!A->IsHidden()&&(!A->IsA<APawn>()||!TO_IsPhys(Cast<APawn>(A)));}
	APlayerController* PC = World->GetFirstPlayerController();
	APawn* Me = PC ? PC->GetPawn() : nullptr;
	if(C->TryGetObjectField(TEXT("near"),ActorCondition)) {AActor* A=ResolveActor(World,*ActorCondition,true,nullptr);double Radius=250;(*ActorCondition)->TryGetNumberField(TEXT("radius"),Radius);return A&&Me&&FVector::Dist2D(A->GetActorLocation(),Me->GetActorLocation())<=Radius;}
	bool Responsive=false;if(C->TryGetBoolField(TEXT("input_responsive"),Responsive)){const bool Moved=Me&&GoalInputCheckFrame>0&&FVector::DistSquared(GoalInputCheckPosition,Me->GetActorLocation())>100;return Me&&GoalInputCheckFrame>0&&Frame>GoalInputCheckFrame&&Responsive==Moved;}
	FString Tag, Key, Poss; double V = 0;
	if (C->TryGetStringField(TEXT("tag"), Tag))
	{
		const FName TN(*Tag); int32 N = 0; double Near = 1e30;
		for (TActorIterator<AActor> It(World); It; ++It)
		{
			if (!IsValid(*It) || !It->ActorHasTag(TN) || *It == Me) continue;
			++N;
			if (Me && !It->IsHidden() && !It->IsAttachedTo(Me)) Near = FMath::Min(Near, (double)FVector::Dist2D(It->GetActorLocation(), Me->GetActorLocation()));
		}
		if (C->TryGetNumberField(TEXT("count_min"), V) && N < V) return false;
		if (C->TryGetNumberField(TEXT("count_max"), V) && N > V) return false;
		if (C->TryGetNumberField(TEXT("near"), V) && Near > V) return false;
		return true;
	}
	if (C->TryGetStringField(TEXT("key"), Key))
	{
		const double* R = Numbers.Find(FName(*Key)); if (!R) return false;
		if (C->TryGetNumberField(TEXT("min"), V) && *R < V) return false;
		if (C->TryGetNumberField(TEXT("max"), V) && *R > V) return false;
		return true;
	}
	if (C->TryGetNumberField(TEXT("speed_max"), V)) return Me && Me->GetVelocity().Size() <= V;
	if (C->TryGetNumberField(TEXT("speed_min"), V)) return Me && Me->GetVelocity().Size() >= V;
	if (C->TryGetStringField(TEXT("possessed"), Poss)) return Me && (TO_IsVehicle(Me) == (Poss == TEXT("vehicle")));
	return false;
}

void UGameObserveSubsystem::TickWaitUntil(UWorld* World)
{
	if (!bWaitUntil) return;
	WaitHeld = CheckWaitCondition(World, WaitSpec) ? WaitHeld + 1 : 0;
	const bool bOk = WaitHeld >= WaitHold;
	if (!bOk && Frame <= WaitDeadline) return;
	bWaitUntil = false;
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetBoolField(TEXT("ok"), bOk); J->SetNumberField(TEXT("frames"), (double)(Frame - WaitStart));
	if (!WaitName.IsEmpty()) J->SetStringField(TEXT("name"), WaitName);
	WriteProbe(TEXT("wait_until"), J);
	StepReadyFrame = Frame;
}

#include "GameObserveUIRoutes.inl"
#include "GameObserveStandaloneAim.inl"
#include "GameObserveFloorGraph.inl"
#include "GameObserveGoals.inl"

// [VERSION 10] Finish what a frame needs to render as the game really looks: in an uncooked (editor -game) run with a cold DDC, textures
// and shaders are built on first use and drawn as placeholders (placeholder grid texture / default material) until done. Blocks the game thread
// until no asset compilation, shader job or streaming request is pending, capped at AssetWaitCapSec (log line + probe flag if hit).
// Returns false at no cost when nothing is pending.
bool UGameObserveSubsystem::WaitRenderAssets(const FString& Name, const TCHAR* Step)
{
	bAssetWaitFailed=false;
	int32 NAssets = 0, NTex = 0;
#if WITH_EDITOR
	NAssets = FAssetCompilingManager::Get().GetNumRemainingAssets();
	NTex = FTextureCompilingManager::Get().GetNumRemainingTextures();
#endif
	const int32 NShader = GShaderCompilingManager ? GShaderCompilingManager->GetNumRemainingJobs() : 0;
	const int32 NStream = IStreamingManager::Get().GetNumWantingResources();
	if (NAssets + NShader == 0) return false;   // streaming alone (always some in an open world) does not trigger a wait
	double Budget=60.0;FParse::Value(FCommandLine::Get(),TEXT("GameAssetWaitBudget="),Budget);
	const double Cap=FMath::Max(0.0,Budget-AssetWaitSpent.FindRef(Name)),T0=FPlatformTime::Seconds();
	bool bCapHit = false;
	for (;;)
	{
		int32 A = 0, S = 0;
#if WITH_EDITOR
		FAssetCompilingManager::Get().ProcessAsyncTasks(false);
		A = FAssetCompilingManager::Get().GetNumRemainingAssets();
#endif
		if (GShaderCompilingManager) { GShaderCompilingManager->ProcessAsyncResults(false, false); S = GShaderCompilingManager->GetNumRemainingJobs(); }
		if (A + S == 0) break;
		if (FPlatformTime::Seconds() - T0 > Cap) { bCapHit = true; break; }
		FPlatformProcess::Sleep(0.02f);
	}
	int32 StreamLeft = 0;
	const double Left = Cap - (FPlatformTime::Seconds() - T0);
	if (!bCapHit && Left > 0.0)
	{
		IStreamingManager::Get().UpdateResourceStreaming(0.0f, true);
		StreamLeft = IStreamingManager::Get().BlockTillAllRequestsFinished((float)FMath::Min(Left, 20.0), false);
	}
	const double Wall = FPlatformTime::Seconds() - T0;
	AssetWaitSec += Wall; LastAssetWaitWall = Wall; AssetWaitSpent.FindOrAdd(Name)+=Wall; bAssetWaitFailed=bCapHit;
	if(bCapHit){const FString Dir=ShotDir.IsEmpty()?FPaths::ProjectSavedDir()/TEXT("GameShots"):ShotDir;IFileManager::Get().Delete(*(Dir/(Name+TEXT(".png"))),false,true);}
	if (bCapHit) UE_LOG(LogTemp, Warning, TEXT("GameObserve: render-asset wait cap (%.0f s) hit before %s '%s'"), Cap, Step, *Name);
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("name"), Name); J->SetStringField(TEXT("before"), Step);
	J->SetNumberField(TEXT("assets"), NAssets); J->SetNumberField(TEXT("textures"), NTex); J->SetNumberField(TEXT("shader_jobs"), NShader);
	J->SetNumberField(TEXT("streaming"), NStream); J->SetNumberField(TEXT("stream_left"), StreamLeft);
	J->SetNumberField(TEXT("wall_s"), FMath::RoundToDouble(Wall * 1000.0) / 1000.0); J->SetNumberField(TEXT("cumulative_wall_s"),AssetWaitSpent.FindRef(Name)); J->SetBoolField(TEXT("ok"),!bCapHit);J->SetStringField(TEXT("reason"),bCapHit?TEXT("asset_not_ready"):TEXT("ready")); J->SetBoolField(TEXT("cap_hit"), bCapHit);
	WriteProbe(TEXT("asset_wait"), J);
	return true;
}

// [VERSION 12] frames to render after a render-asset wait before the shot is taken: 2 after a short wait; after a wait longer than
// 0.5 s (shaders / textures just finished, eye adaptation and lighting not yet converged) 45 frames, which run with the normal game
// delta time (sim time advances by these frames; the trace is held meanwhile) and are left out of the real frame-time windows
int32 UGameObserveSubsystem::AssetSettleFrames() const
{
	FString OverrideText;
	if (FParse::Value(FCommandLine::Get(), TEXT("GameAssetSettleFrames="), OverrideText, false) && !OverrideText.IsEmpty())
	{
		int32 Frames = 0;
		bool bValid = true;
		for (TCHAR Digit : OverrideText)
		{
			if (Digit < '0' || Digit > '9') { bValid = false; break; }
			Frames = Frames * 10 + (Digit - '0');
			if (Frames > 300) { bValid = false; break; }
		}
		if (bValid) return Frames;
	}
	return LastAssetWaitWall > 0.5 ? 45 : 2;
}

#include "GameObserveContacts.inl"
