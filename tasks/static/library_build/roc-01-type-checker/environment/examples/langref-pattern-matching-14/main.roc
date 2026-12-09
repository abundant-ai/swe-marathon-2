describe = |items|
    match items {
        [] => Empty
        [only] => One(only)
        [first, second] => Two(first, second)
        [_, _, ..] => Many
    }

main! = |_args| {
    Ok({})
}
