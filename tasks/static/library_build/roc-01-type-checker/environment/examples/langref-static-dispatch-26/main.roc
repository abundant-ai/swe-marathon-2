make_default : {} -> thing where [thing.default : () -> thing]
make_default = |_| {
    Thing : thing

    Thing.default()
}

main! = |_args| {
    Ok({})
}
