limit : U64
limit = 10

Config := [].{
    limit : U64
    limit = limit * 2 # Warning: limit shadows the limit above. This is 10 * 2.
}

main! = |_args| {
    Ok({})
}
