Setting : [Flag(Bool), Number(I64), Text(Str)]

defaults : List((Str, Setting))
defaults = [("verbose", Flag(Bool.False)), ("retries", Number(3)), ("region", Text("eu-west"))]

describe : Setting -> Str
describe = |setting|
    match setting {
        Flag(on) => if on "on" else "off"
        Number(n) => n.to_str()
        Text(t) => t
    }

lookup : List((Str, Setting)), Str -> Try(Setting, [Missing])
lookup = |settings, key|
    match settings.keep_if(|(k, _)| k == key).first() {
        Ok((_, value)) => Ok(value)
        Err(ListWasEmpty) => Err(Missing)
    }

banner = {
    echo!("loading configuration")
    "config v2"
}

main! = |_args| {
    echo!(banner)
    match lookup(defaults, "retries") {
        Ok(s) => echo!(describe(s))
        Err(Missing) => echo!("no retries setting")
    }
    Ok({})
}
