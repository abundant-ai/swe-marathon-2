Celsius := { degrees : I64 }.{
    from_numeral : Numeral -> Try(Celsius, [InvalidNumeral(Str)])
    from_numeral = |n| match I64.from_numeral(n) {
        Ok(degrees) => Ok(Celsius.{ degrees })
        Err(err) => Err(err)
    }
}

temp : Celsius
temp = 21 # calls Celsius.from_numeral

main! = |_args| {
    Ok({})
}
