n = 5

as_u8 : U8
as_u8 = n

as_u64 : U64
as_u64 = n # ERROR! n is a U8 now, because of how as_u8 used it.

main! = |_args| {
    Ok({})
}
