is_red : [Red, ..others] -> Bool where [others.is_eq : others, others -> Bool]
is_red = |color| color == Red

main! = |_args| {
    Ok({})
}
