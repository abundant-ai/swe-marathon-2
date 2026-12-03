Reading : { station : Str, celsius : Dec }

to_fahrenheit : Dec -> Dec
to_fahrenheit = |c| c * 9 / 5 + 32

warmest : List(Reading) -> Try(Reading, [NoReadings])
warmest = |readings|
    match readings.first() {
        Err(ListWasEmpty) => Err(NoReadings)
        Ok(first) => Ok(readings.fold(first, |best, r| if r.celsius > best.celsius r else best))
    }

report : List(Reading) -> Str
report = |readings|
    match warmest(readings) {
        Ok(r) => "Warmest: ${r.station} at ${to_fahrenheit(r.celsius).to_str()} F"
    }

main! = |_args| {
    readings = [
        { station: "Pier 4", celsius: 18.5 },
        { station: "Ridge", celsius: 11.0 },
        { station: "Airfield", celsius: 21.25 },
    ]
    echo!(report(readings))
    Ok({})
}
