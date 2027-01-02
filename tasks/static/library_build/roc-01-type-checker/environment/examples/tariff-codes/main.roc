Code : [Band(Try(U8, [Unknown, Retired])), Exempt, Pending(Str)]

describe : Code -> Str
describe = |c| match c {
    Band(Ok(n)) => "band ${n.to_str()}"
    Band(Err(Unknown)) => "unknown band"
    Exempt => "exempt"
}

main! = |args| {
    n = if args.len() > 2 3 else 4
    echo!(describe(Band(Ok(n))))
    Ok({})
}
