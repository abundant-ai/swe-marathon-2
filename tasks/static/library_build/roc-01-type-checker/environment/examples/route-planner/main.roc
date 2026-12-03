Leg : { from : Str, to : Str, minutes : U64 }

total_minutes : List(Leg) -> U64
total_minutes = |legs| legs.fold(0, |acc, leg| acc + leg.minutes)

describe_leg : Leg -> Str
describe_leg = |leg| "${leg.from} -> ${leg.to} (${leg.minutes.to_str()} min)"

connects : Leg, Leg -> Bool
connects = |a, b| a.to == b.from

itinerary : List(Leg) -> Str
itinerary = |legs| Str.join_with(legs.map(describe_leg), "\n")

apply_twice = |f, x| f(f)(x)

main! = |_args| {
    legs = [
        { from: "Depot", to: "Market St", minutes: 12 },
        { from: "Market St", to: "Harbor", minutes: 9 },
    ]
    echo!(itinerary(legs))
    echo!("Total: ${total_minutes(legs).to_str()} min")
    Ok({})
}
