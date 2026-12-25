evens_times_ten : List(U64)
evens_times_ten = [1, 2, 3, 4, 5, 6]
    .iter()
    .keep_if(|n| n % 2 == 0)
    .map(|n| n * 10)
    .collect() # [20, 40, 60]

main! = |_args| {
    Ok({})
}
