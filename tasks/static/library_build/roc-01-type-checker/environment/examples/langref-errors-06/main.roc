or_empty : Try(U64, [BadNumStr]), Bool -> Try(U64, [BadNumStr, Empty])
or_empty = |result, empty| if empty Err(Empty) else Ok(result?)

main! = |_args| {
    Ok({})
}
