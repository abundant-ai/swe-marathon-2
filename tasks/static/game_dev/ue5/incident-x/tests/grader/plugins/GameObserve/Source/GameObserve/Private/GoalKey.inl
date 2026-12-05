// New goal/dev candidate keys only. Preserve legacy raw `key` step semantics.
static FString TO_CanonicalGoalKey(const FString& Raw)
{
 if(Raw.Len()==1&&Raw[0]>=TEXT('0')&&Raw[0]<=TEXT('9')){
  static const TCHAR* Digits[]={TEXT("Zero"),TEXT("One"),TEXT("Two"),TEXT("Three"),TEXT("Four"),TEXT("Five"),TEXT("Six"),TEXT("Seven"),TEXT("Eight"),TEXT("Nine")};
  return FString(Digits[Raw[0]-TEXT('0')]);
 }
 return Raw;
}
