parse_age : Str -> Try(U8, [InvalidAge])
parse_age = |str| match U8.from_str(str) {
    Ok(age) if age < 150 => Ok(age)
    _ => Err(InvalidAge)
}

main! = |_args| {
    Ok({})
}
