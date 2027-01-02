badge_width : U64 -> Str
badge_width = |chars| (chars * 8 + 16)

padded : List(U64) -> List(U64)
padded = |widths| (widths) + [4]

caption : U64 -> Str
caption = |n| "Badge ${(n + 1)}"

main! = |args| {
    n = args.len()
    echo!(badge_width(n))
    echo!(Str.inspect(padded([n])))
    echo!(caption(n))
    Ok({})
}
