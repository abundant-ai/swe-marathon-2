or_empty : Try(U64, [BadNumStr]), Bool -> Try(U64, [BadNumStr, Empty])
or_empty = |result, empty| if empty Err(Empty) else result # ERROR! result is a Try(U64, [BadNumStr])

main! = |_args| {
    Ok({})
}
