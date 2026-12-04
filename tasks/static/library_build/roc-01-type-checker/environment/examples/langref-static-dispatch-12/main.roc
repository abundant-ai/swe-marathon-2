Duration := { millis : I64 }.{
    times : Duration, I64 -> Duration
    times = |duration, scale| { millis: duration.millis * scale }
}

longer = Duration.{ millis: 10 }.times(3)

# ERROR! Both operands of * must have the same type.
also_longer = Duration.{ millis: 10 } * 3

main! = |_args| {
    Ok({})
}
