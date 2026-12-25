Format := [Default].{
    parse_u8 : Format, {} -> Try({ value : U8, rest : {} }, [Bad])
    parse_u8 = |_, _| Err(OtherErr)
}

parsed = (U8.parser_for(Format.Default))({})
fine = 1 + 2

main! = |_args| {
    Ok({})
}
