factorial : U64 -> U64
factorial = |n| factorial_help(n, 1)

factorial_help : U64, U64 -> U64
factorial_help = |n, acc| if (n <= 1) acc else factorial_help(n - 1, n * acc)

main! = |_args| {
    Ok({})
}
