read_label : Attributes -> Try(Str, [MissingField])
read_label = |attributes| attributes.?label

main! = |_args| {
    Ok({})
}
