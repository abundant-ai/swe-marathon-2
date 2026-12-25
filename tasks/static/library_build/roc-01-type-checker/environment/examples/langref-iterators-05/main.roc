countdown : U64 -> Iter(U64)
countdown = |start| Iter.custom(start, Ok(start), |n| {
    if n == 0 {
        Err(NoMore)
    } else {
        Ok((n, n - 1))
    }
})

main! = |_args| {
    Ok({})
}
