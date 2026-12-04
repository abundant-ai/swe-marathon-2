#include "BRProjectile.h"
#include "../Domain/Flight.h"
#include "BRFighter.h"
#include "BRGameMode.h"
#include "BRGeometry.h"
#include "BRSedan.h"
#include "Components/StaticMeshComponent.h"
#include "Camera/PlayerCameraManager.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Kismet/GameplayStatics.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/GameStateBase.h"
#include "Net/UnrealNetwork.h"

ABRProjectile::ABRProjectile()
{
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Flight"));
    bReplicates = true;
    bAlwaysRelevant = true;
    PrimaryActorTick.bCanEverTick = true;
    InitialLifeSpan = 8.f;
}

double ABRProjectile::MatchTime() const
{
    auto *State = GetWorld()->GetGameState();
    return State ? State->GetServerWorldTimeSeconds() : GetWorld()->GetTimeSeconds();
}

FVector ABRProjectile::Position(double Age) const
{
    return Dinner::FlightPosition(FVector(Flight.Origin), FVector(Flight.Velocity), FVector(0, 0, Flight.Gravity), Age);
}

void ABRProjectile::BeginPlay()
{
    Super::BeginPlay();
    ShowFlight();
    if (Contact.bHit) ShowContact();
}

void ABRProjectile::Launch(ABRFighter *From, FVector Aim, int32 Kind, const FHitResult* Obstruction)
{
    Shooter = From;
    Flight.Origin = GetActorLocation();
    Flight.Velocity = Aim.GetSafeNormal() * (Kind == 3 ? 3200. : 10500.);
    Flight.Gravity = GetWorld()->GetGravityZ();
    Flight.Epoch = MatchTime();
    Flight.Kind = Kind;
    if (Obstruction) Arrive(*Obstruction);
    ShowFlight();
    ForceNetUpdate();
}

void ABRProjectile::ShowFlight()
{
    if (Flight.Kind < 0 || Tracer || GetNetMode()==NM_DedicatedServer) return;
    if (auto* Pawn = GetInstigator()) AddTickPrerequisiteActor(Pawn);
    const bool Rocket = Flight.Kind == 3;
    Tracer = BRGeometry::Part(this, RootComponent, TEXT("Flight streak"), TEXT("Sphere"), FVector::ZeroVector,
                              Rocket ? FVector(60,16,16) : FVector(85,2.8,2.8),
                              Rocket ? FLinearColor(.48f,.27f,.12f) : FLinearColor(5.f,2.3f,.32f));
    Tracer->SetVisibility(false);
    Tracer->SetCastShadow(false);
    Tracer->SetAbsolute(true, true, true);
}

FVector ABRProjectile::DisplayPosition(double Seconds) const
{
    if (Contact.bHit && Seconds >= Contact.FlightSeconds) return Contact.Point;
    const double JoinTime = Contact.bHit ? FMath::Min(.035, double(Contact.FlightSeconds)) : .035;
    if (!bHasDisplayMuzzle || Seconds >= JoinTime) return Position(Seconds);

    const FVector Start = DisplayMuzzle.GetLocation();
    const FVector End = Contact.bHit && JoinTime == Contact.FlightSeconds ? FVector(Contact.Point) : Position(JoinTime);
    const double Span = FVector::Dist(Start, End);
    const FVector EndDirection = (FVector(Flight.Velocity) + FVector(0., 0., Flight.Gravity * JoinTime)).GetSafeNormal();
    return FMath::CubicInterp(Start, DisplayMuzzle.GetUnitAxis(EAxis::X) * Span,
                              End, EndDirection * Span, Seconds / JoinTime);
}

void ABRProjectile::DrawTracer(double Age)
{
    if (!Tracer || bTracerFinished || Age <= 0.) return;
    const double Now = GetWorld()->GetTimeSeconds();
    if (!FirstDrawTime.IsSet())
    {
        // A late spectator sees the existing flight. Only a fresh shot starts at the current pose.
        const bool RecentLaunch = Age <= .18;
        FirstDrawTime = RecentLaunch ? Now : Now - Age;
        if (RecentLaunch)
            if (const auto* Pawn = Cast<ABRFighter>(GetInstigator()))
                bHasDisplayMuzzle = Pawn->GetMuzzleFrame(Flight.Kind, true, DisplayMuzzle);
    }
    const bool Rocket = Flight.Kind == 3;
    const double TrailSeconds = (Rocket ? 60. : 85.) / FMath::Max(1., FVector(Flight.Velocity).Size());
    const auto Times = Dinner::SampleStreak(Age, Now - FirstDrawTime.GetValue(), TrailSeconds);
    bReachedContact = Contact.bHit && Times.Head >= Contact.FlightSeconds;
    if (Contact.bHit && Times.Tail >= Contact.FlightSeconds)
    {
        Tracer->SetVisibility(false);
        bTracerFinished = true;
        return;
    }
    const FVector Tail = DisplayPosition(Times.Tail);
    const FVector Head = DisplayPosition(Times.Head);
    const FVector Span = Head - Tail;
    const double Width = Rocket ? 16. : 2.8;
    Tracer->SetWorldLocationAndRotation((Tail + Head) * .5, Span.Rotation());
    Tracer->SetWorldScale3D(FVector(Span.Size(), Width, Width) / 100.);
    Tracer->SetVisibility(!Span.IsNearlyZero());
}

void ABRProjectile::Tick(float Delta)
{
    Super::Tick(Delta);
    if (Contact.bHit)
    {
        if (Flight.Kind >= 0) DrawTracer(FMath::Max(0., MatchTime() - Flight.Epoch));
        ShowContact();
        if (EffectStart < 0.) return;
        const double Age = GetWorld()->GetTimeSeconds()-EffectStart;
        if (Spray && SprayMaterial)
        {
            const double Fraction = FMath::Clamp(Age / .36, 0., 1.);
            Spray->SetRelativeScale3D(FVector(.26 + .36 * Fraction));
            SprayMaterial->SetScalarParameterValue(TEXT("Opacity"), 1.0 - Fraction);
            if (auto *View = UGameplayStatics::GetPlayerCameraManager(this, 0))
                Spray->SetWorldRotation(FRotationMatrix::MakeFromZ(View->GetCameraLocation() - Spray->GetComponentLocation()).Rotator());
        }
        for (int32 I=0; I<Flecks.Num(); ++I)
        {
            auto *Part=Flecks[I].Get();
            Part->SetRelativeLocation(Scatter[I]*Age + FVector(0,0,-170.*Age*Age));
            Part->SetWorldScale3D(FVector((Contact.bPlayer ? .036 : .052)*FMath::Max(0.,1.-Age/.47)));
        }
        return;
    }
    if (Flight.Kind < 0) return;
    const double Age=FMath::Clamp(MatchTime()-Flight.Epoch,0.,8.);
    if (HasAuthority())
    {
        FCollisionQueryParams Query;
        Query.AddIgnoredActor(this);
        if (IsValid(Shooter)) Query.AddIgnoredActor(Shooter);
        // A long rendering frame cannot turn a curved path into one straight collision chord.
        while (SimulatedTime < Age)
        {
            const double Previous = SimulatedTime;
            const double Next=FMath::Min(Age,SimulatedTime+1./90.);
            FHitResult Hit;
            const FVector Start=Position(SimulatedTime), End=Position(Next);
            SimulatedTime=Next;
            if (GetWorld()->SweepSingleByChannel(Hit,Start,End,FQuat::Identity,ECC_Visibility,
                    FCollisionShape::MakeSphere(Flight.Kind==3 ? 6.f : 1.f),Query))
            {
                Contact.FlightSeconds = FMath::Lerp(Previous, Next, double(Hit.Time));
                Arrive(Hit);
                break;
            }
        }
    }
    if (!Contact.bHit) SetActorLocation(Position(Age));
    DrawTracer(Age);
}

void ABRProjectile::Arrive(const FHitResult &Hit)
{
    Contact.bHit=true;
    Contact.Point=Hit.ImpactPoint;
    Contact.Normal=Hit.ImpactNormal;
    SetActorLocation(Contact.Point);
    auto *Mode=GetWorld()->GetAuthGameMode<ABRGameMode>();
    auto *Car=Cast<ABRSedan>(Hit.GetActor());
    auto *Recipient=Car ? Car->Driver.Get() : Cast<ABRFighter>(Hit.GetActor());
    if (Mode && IsValid(Shooter))
    {
        if (Recipient && Recipient->Squad!=Shooter->Squad && Recipient->Health>0)
        {
            Contact.bPlayer=!Car;
            const int32 Damage = Flight.Kind==3 ? 100 : (Flight.Kind==1 ? 25 : 32);
            Mode->Impact(Recipient,Damage,Shooter,Car ? nullptr : &Hit);
        }
        if (Flight.Kind==3)
            for (TActorIterator<ABRFighter> It(GetWorld()); It; ++It)
            {
                if (*It==Recipient || FVector::DistSquared(It->GetActorLocation(),Hit.ImpactPoint)>FMath::Square(300.)) continue;
                FCollisionQueryParams Ray;
                Ray.AddIgnoredActor(this); Ray.AddIgnoredActor(*It); Ray.AddIgnoredActor(Shooter);
                FHitResult Block;
                if (!GetWorld()->LineTraceSingleByChannel(Block,Hit.ImpactPoint+Hit.ImpactNormal*3,It->GetActorLocation(),ECC_Visibility,Ray))
                    Mode->Impact(*It,100,Shooter);
            }
    }
    ShowContact();
    ForceNetUpdate();
    SetLifeSpan(1.1f);
}

void ABRProjectile::ShowContact()
{
    if (!Contact.bHit || EffectStart>=0) return;
    if (GetNetMode() != NM_DedicatedServer && (Flight.Kind < 0 || (Contact.FlightSeconds > 0. && !bReachedContact)))
        return;
    EffectStart=GetWorld()->GetTimeSeconds();
    SetActorLocation(Contact.Point);
    if (GetNetMode()==NM_DedicatedServer) return;
    FRandomStream Noise(FMath::RoundToInt(Contact.Point.X+Contact.Point.Y));
    if (Contact.bPlayer)
    {
        auto *Material = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/BRMaterials/M_GreenSpray.M_GreenSpray"));
        Spray = BRGeometry::Part(this, RootComponent, TEXT("Green spray"), TEXT("Plane"),
                                 FVector(Contact.Normal) * 4., FVector(26), FLinearColor::White);
        if (Spray && Material)
        {
            Spray->SetCastShadow(false);
            SprayMaterial = Spray->CreateDynamicMaterialInstance(0, Material);
        }
    }
    for (int32 I=0; I<9; ++I)
    {
        const float Light=Noise.FRandRange(.50f,1.15f);
        const FLinearColor Colour=Contact.bPlayer ? FLinearColor(.045f,.81f,.16f)*Light :
            FLinearColor(.53f,.42f,.29f)*Light;
        auto *Fleck=BRGeometry::Part(this,RootComponent,TEXT("Impact fleck"),TEXT("Sphere"),
                                     FVector::ZeroVector,FVector(3.6),Colour);
        Fleck->SetCastShadow(false);
        Flecks.Add(Fleck);
        Scatter.Add(FVector(Contact.Normal)*Noise.FRandRange(45.f,140.f)+Noise.VRand()*95.f+FVector(0,0,46));
    }
}

void ABRProjectile::GetLifetimeReplicatedProps(TArray<FLifetimeProperty> &OutLifetimeProps) const
{
    Super::GetLifetimeReplicatedProps(OutLifetimeProps);
    DOREPLIFETIME(ABRProjectile,Flight);
    DOREPLIFETIME(ABRProjectile,Contact);
}
