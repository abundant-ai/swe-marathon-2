depth : U64, a -> U64
depth = |n, x| if n == 0 0 else 1 + depth(n - 1, [x]) # ERROR! Passes List(a) where depth takes a.

main! = |_args| {
    Ok({})
}
