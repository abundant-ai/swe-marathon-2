Point := { x : I64, y : I64 }.{
    is_eq : Point, Point -> Bool
    is_eq = |a, b| a.x == b.x and a.y == b.y
}

expect Point.{ x: 1, y: 2 } == Point.{ x: 1, y: 2 } # calls Point.is_eq

main! = |_args| {
    Ok({})
}
