join : List(a) -> Str where [a.to_str : a -> Str]
join = |items| Str.join_with(items.map(|item| item.to_str()), ", ")

main! = |_args| {
    Ok({})
}
