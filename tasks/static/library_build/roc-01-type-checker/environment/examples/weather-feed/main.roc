Observation : [Clear, Cloudy(U64), Rain(Dec), Snow(Dec)]

parse_line : Str -> Observation
parse_line = |line|
    if line == "clear" Clear else if line == "rain" Rain(2.5) else Cloudy("most")

summary : Observation -> Str
summary = |obs|
    match obs {
        Clear => "clear skies"
        Cloudy(pct) if pct > 50 => "mostly cloudy"
        Rain(mm) => "rain, ${mm.to_str()} mm"
        Snow(cm) => "snow, ${cm.to_str()} cm"
    }

codes : List(U64)
codes = [3, 7, "11"]

main! = |_args| {
    echo!(summary(parse_line("rain")))
    echo!(Str.inspect(codes))
    Ok({})
}
