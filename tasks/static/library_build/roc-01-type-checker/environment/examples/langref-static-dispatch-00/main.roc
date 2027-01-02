Counter := { value : I64 }.{
    new : () -> Counter
    new = || { value: 0 }

    increment : Counter -> Counter
    increment = |{ value }| { value: value + 1 }
}

main! = |_args| {
    Ok({})
}
