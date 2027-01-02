contains : List(Str), Str -> Bool
contains = |list, item| match list {
    [] => False
    [first, .. as rest] => {
        if first == item {
            True
        } else {
            contains(rest, item) # recursion
        }
    }
}

main! = |_args| {
    Ok({})
}
