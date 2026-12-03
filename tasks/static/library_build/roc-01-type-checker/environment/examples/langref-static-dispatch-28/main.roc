show_one : a -> Str where [a.Showable]
show_one = |value| value.to_str()

main! = |_args| {
    Ok({})
}
