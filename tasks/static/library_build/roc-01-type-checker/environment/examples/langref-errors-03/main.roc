parse_and_double : Str -> Try(U64, [BadNumStr, Overflow])
parse_and_double = |str| {
    n = U64.from_str(str)?      # can fail with BadNumStr
    doubled = n.times_try(2)?   # can fail with Overflow

    Ok(doubled)
}

main! = |_args| {
    Ok({})
}
