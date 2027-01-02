from_json : Str -> Try(a, [InvalidJson(Str)]) where [a.Json.Parseable([InvalidJson(Str)])]
from_json = |src| Json.parse(src)

to_json : a -> Str where [a.Json.Encodable([])]
to_json = |value| Json.to_str(value)

main! = |_args| {
    Ok({})
}
