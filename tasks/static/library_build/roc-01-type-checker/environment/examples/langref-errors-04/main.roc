parse : Str -> Try(U64, [BadNumStr])
parse = |str| U64.from_str(str)

parse_nonempty : Str -> Try(U64, [BadNumStr, Empty])
parse_nonempty = |str| if str == "" Err(Empty) else parse(str)

main! = |_args| {
    Ok({})
}
