a.Comparable : where [a.is_lt : a, a -> Bool]

a.Sortable : where [a.Showable, a.Comparable]

main! = |_args| {
    Ok({})
}
