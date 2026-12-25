keep : Try(U64, [BadNumStr]) -> Try(U64, [BadNumStr])
keep = |result| result

or_empty = |result, empty| if empty Err(Empty) else keep(result) # ERROR! Same as before.

main! = |_args| {
    Ok({})
}
