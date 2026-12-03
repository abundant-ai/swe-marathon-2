Zone : [Central, Residential, Waterfront]

rate_per_hour : Zone -> U64
rate_per_hour = |zone|
    match zone {
        Central => 400
        Residential => 150
        Waterfront => 250
    }

fee : Zone, U64 -> U64
fee = |zone, minutes| (rate_per_hour(zone) * minutes + 59) // 60

receipt : Zone, U64 -> Str
receipt = |zone, minutes| "Parked ${minutes.to_str()} min: ${fee(zone, minutes, 0).to_str()} cents"

max_minutes : U8
max_minutes = 480

main! = |_args| {
    echo!(receipt(Waterfront, 95))
    echo!(max_minutes.to_str())
    Ok({})
}
