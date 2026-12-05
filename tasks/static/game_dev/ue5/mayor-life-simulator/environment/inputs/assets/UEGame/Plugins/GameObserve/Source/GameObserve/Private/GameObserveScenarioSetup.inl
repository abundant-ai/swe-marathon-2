// Optional public start-state bridge. The GAME applies declared values; this code only reads requests and records claims.
struct FTO_ScenarioRequest
{
 TSharedPtr<FJsonValue> Value;
 bool Present=false;
 FString Scope=TEXT("none"),Status=TEXT("absent");
};

static FTO_ScenarioRequest TO_ReadScenarioRequest(UWorld* World,FName Key)
{
 FTO_ScenarioRequest Result;
 if(!World||Key.IsNone()){Result.Status=TEXT("invalid_context_or_key");return Result;}
 FString Path,Text;
 if(!FParse::Value(FCommandLine::Get(),TEXT("GameScenario="),Path)){Result.Status=TEXT("no_scenario");return Result;}
 if(!FFileHelper::LoadFileToString(Text,*Path)){Result.Status=TEXT("scenario_unreadable");return Result;}
 TSharedPtr<FJsonObject> Root;auto Reader=TJsonReaderFactory<>::Create(Text);
 if(!FJsonSerializer::Deserialize(Reader,Root)||!Root.IsValid()){Result.Status=TEXT("scenario_malformed");return Result;}
 Result.Value=Root->TryGetField(Key.ToString());Result.Present=Result.Value.IsValid();
 if(Result.Present){Result.Scope=TEXT("root");Result.Status=TEXT("present");}
 const auto Maps=Root->TryGetField(TEXT("map_overrides"));
 if(Maps.IsValid()){
  if(Maps->Type!=EJson::Object){Result.Value.Reset();Result.Status=TEXT("invalid_map_overrides");return Result;}
  const auto Map=Maps->AsObject()->TryGetField(World->GetMapName());
  if(Map.IsValid()){
   if(Map->Type!=EJson::Object){Result.Value.Reset();Result.Status=TEXT("invalid_map_override");return Result;}
   const auto Override=Map->AsObject()->TryGetField(Key.ToString());
   if(Override.IsValid()){Result.Value=Override;Result.Present=true;Result.Scope=TEXT("map");Result.Status=Override->IsNull()?TEXT("map_opt_out"):TEXT("present");}
  }
 }
 if(Result.Value.IsValid()&&Result.Value->IsNull()&&Result.Status==TEXT("present"))Result.Status=TEXT("null_request");
 return Result;
}

static UWorld* TO_ScenarioContextWorld(const UObject* Context)
{
 return GEngine?GEngine->GetWorldFromContextObject(Context,EGetWorldErrorMode::ReturnNull):nullptr;
}

static bool TO_ScenarioRequestValid(const FTO_ScenarioRequest& Request,EJson Type)
{
 if(Request.Status!=TEXT("present")||!Request.Value.IsValid()||Request.Value->Type!=Type)return false;
 return Type!=EJson::Number||FMath::IsFinite(Request.Value->AsNumber());
}

bool UGameObserveSubsystem::TryGetScenarioNumber(const UObject* Context,FName Key,double& Value)
{
 Value=0;const auto Request=TO_ReadScenarioRequest(TO_ScenarioContextWorld(Context),Key);
 if(!TO_ScenarioRequestValid(Request,EJson::Number))return false;Value=Request.Value->AsNumber();return true;
}

bool UGameObserveSubsystem::TryGetScenarioString(const UObject* Context,FName Key,FString& Value)
{
 Value.Reset();const auto Request=TO_ReadScenarioRequest(TO_ScenarioContextWorld(Context),Key);
 if(!TO_ScenarioRequestValid(Request,EJson::String))return false;Value=Request.Value->AsString();return true;
}

bool UGameObserveSubsystem::TryGetScenarioBool(const UObject* Context,FName Key,bool& Value)
{
 Value=false;const auto Request=TO_ReadScenarioRequest(TO_ScenarioContextWorld(Context),Key);
 if(!TO_ScenarioRequestValid(Request,EJson::Boolean))return false;Value=Request.Value->AsBool();return true;
}

void UGameObserveSubsystem::RecordScenarioApplication(const UObject* Context,FName Key,const FString& ValueType,const TSharedPtr<FJsonValue>& Actual,bool ActualValid)
{
 UGameObserveSubsystem* S=Get(Context);if(!S)return;
 UWorld* World=TO_ScenarioContextWorld(Context);auto Request=TO_ReadScenarioRequest(World,Key);
 const EJson Expected=ValueType==TEXT("number")?EJson::Number:ValueType==TEXT("string")?EJson::String:EJson::Boolean;
 const bool RequestValid=TO_ScenarioRequestValid(Request,Expected);
 if(Request.Status==TEXT("present")&&!RequestValid)Request.Status=Request.Value.IsValid()&&Request.Value->Type==EJson::Number&&!FMath::IsFinite(Request.Value->AsNumber())?TEXT("nonfinite_request"):TEXT("invalid_type");
 bool Match=false;
 if(RequestValid&&ActualValid&&Actual.IsValid()&&Actual->Type==Expected){
  if(Expected==EJson::Number)Match=Request.Value->AsNumber()==Actual->AsNumber();
  else if(Expected==EJson::String)Match=Request.Value->AsString()==Actual->AsString();
  else Match=Request.Value->AsBool()==Actual->AsBool();
 }
 auto J=MakeShared<FJsonObject>();J->SetStringField(TEXT("t"),TEXT("scenario_setup"));J->SetStringField(TEXT("src"),TEXT("game"));J->SetStringField(TEXT("phase"),TEXT("setup"));J->SetStringField(TEXT("evidence_kind"),TEXT("game_reported_readback"));J->SetBoolField(TEXT("independent"),false);
 J->SetStringField(TEXT("key"),Key.ToString());J->SetStringField(TEXT("value_type"),ValueType);J->SetStringField(TEXT("request_scope"),Request.Scope);J->SetStringField(TEXT("resolution_status"),Request.Status);
 J->SetBoolField(TEXT("request_present"),Request.Present);J->SetBoolField(TEXT("request_valid"),RequestValid);J->SetBoolField(TEXT("actual_valid"),ActualValid);J->SetBoolField(TEXT("request_matches"),Match);
 J->SetStringField(TEXT("status"),!ActualValid?TEXT("invalid_actual"):!RequestValid?*Request.Status:Match?TEXT("matching_game_readback"):TEXT("readback_mismatch"));
 // Invalid/nonfinite values are never serialized as numeric JSON or represented as applied state.
 if(Request.Value.IsValid()&&(Request.Value->Type==EJson::String||Request.Value->Type==EJson::Boolean||(Request.Value->Type==EJson::Number&&FMath::IsFinite(Request.Value->AsNumber()))))J->SetField(TEXT("requested"),Request.Value);
 else J->SetField(TEXT("requested"),MakeShared<FJsonValueNull>());
 J->SetField(TEXT("actual"),ActualValid&&Actual.IsValid()?Actual:TSharedPtr<FJsonValue>(MakeShared<FJsonValueNull>()));
 J->SetNumberField(TEXT("frame"),(double)S->Frame);J->SetNumberField(TEXT("ms"),S->SimTime*1000);J->SetNumberField(TEXT("world_id"),(double)S->ReportWorldToken(World));if(World)J->SetStringField(TEXT("map"),World->GetMapName());
 S->WriteLine(ToJson(J));
}

void UGameObserveSubsystem::ReportScenarioAppliedNumber(const UObject* Context,FName Key,double Actual)
{
 const bool Valid=FMath::IsFinite(Actual);RecordScenarioApplication(Context,Key,TEXT("number"),Valid?TSharedPtr<FJsonValue>(MakeShared<FJsonValueNumber>(Actual)):TSharedPtr<FJsonValue>(MakeShared<FJsonValueNull>()),Valid);
}

void UGameObserveSubsystem::ReportScenarioAppliedString(const UObject* Context,FName Key,const FString& Actual)
{
 RecordScenarioApplication(Context,Key,TEXT("string"),MakeShared<FJsonValueString>(Actual),true);
}

void UGameObserveSubsystem::ReportScenarioAppliedBool(const UObject* Context,FName Key,bool Actual)
{
 RecordScenarioApplication(Context,Key,TEXT("bool"),MakeShared<FJsonValueBoolean>(Actual),true);
}
