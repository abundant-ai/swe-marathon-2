full_name = |person| {
    { first, last } = person
    "${first} ${last}"
}

main! = |_args| {
    Ok({})
}
