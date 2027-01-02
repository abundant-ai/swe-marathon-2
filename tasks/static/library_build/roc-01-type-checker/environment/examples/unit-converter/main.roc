Unit : [Meters, Feet, Inches]

to_meters : Dec, Unit -> Dec
to_meters = |value, unit|
    match unit {
        Meters => value
        Feet => value * 0.3048
        Inches => value * 0.0254
    }

convert : Dec, Unit, Unit -> Dec
convert = |value, from, to| {
    meters = to_meters(value, from)
    match to {
        Meters => meters
        Feet => meters / 0.3048
        Inches => meters / 0.0254
    }
}

parse_unit : Str -> Try(Unit, [UnknownUnit(Str)])
parse_unit = |text|
    match text {
        "m" => Ok(Meters)
        "ft" => Ok(Feet)
        "in" => Ok(Inches)
        other => Err(UnknownUnit(other))
    }

main! = |_args| {
    feet = convert(100, Meters, Feet)
    echo!("100 m is ${feet.to_str()} ft")
    Ok(unit) = parse_unit("yd")
    echo!(Str.inspect(unit))
    Ok({})
}
