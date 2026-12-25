Point := { x : U64, y : U64 }

sum : Point -> U64
sum = |Point.{ x, y }| x + y

main! = |_args| {
    Ok({})
}
