#include "BRState.h"
#include "BRFeast.h"
#include "Net/UnrealNetwork.h"

void ABRState::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRState, Roster);
    DOREPLIFETIME(ABRState, Phase);
    DOREPLIFETIME(ABRState, Winner);
    DOREPLIFETIME(ABRState, Round);
    DOREPLIFETIME(ABRState, StartSeconds);
    DOREPLIFETIME(ABRState, CountdownEnd);
    DOREPLIFETIME(ABRState, ResultSeconds);
    DOREPLIFETIME(ABRState, Feast);
    DOREPLIFETIME(ABRState, bRoom);
}

const FBRSeat *ABRState::Seat(const FString &Id) const
{
    return Roster.FindByPredicate([&Id](const FBRSeat &S) -> bool { return S.Identity == Id; });
}
