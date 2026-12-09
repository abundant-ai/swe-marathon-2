describe : a -> Str where [a.parse : a -> [BadNum, Fine, ..]]
describe = |x|
    match x.parse() {
        Fine => "ok"
        BadNum => "bad number"
        _ => "something else"
    }

main! = |_args| {
    Ok({})
}
