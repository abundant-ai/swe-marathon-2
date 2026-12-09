fare_total : List(Try(U64, [Void])) -> U64
fare_total = |fares| fares.fold(0, |sum, fare| match fare {
    Ok(amount) as paid => sum + amount
    Err(Void) => sum
})

main! = |args| {
    echo!(fare_total([Ok(args.len()), Err(Void)]).to_str())
    Ok({})
}
