Point := { x : F64, y : F64 }.{
    origin : Point
    origin = Point.{ x: 0, y: 0 }

    translate : Point, F64, F64 -> Point
    translate = |point, dx, dy| {
        ..point,
        x: point.x + dx,
        y: point.y + dy,
    }
}

main! = |_args| {
    Ok({})
}
