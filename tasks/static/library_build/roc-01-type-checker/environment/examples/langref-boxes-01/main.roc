Event : [
    KeyPress(U8),
    Click(U16, U16),
    Snapshot(Box({ width : U64, height : U64, title : Str, pixels : List(U8) })),
]

main! = |_args| {
    Ok({})
}
