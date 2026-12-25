same_account : { id : U64, ..others }, { id : U64, ..others } -> Bool
same_account = |a, b| a.id == b.id and a == b # ERROR! the annotation doesn't say others has is_eq

main! = |_args| {
    Ok({})
}
