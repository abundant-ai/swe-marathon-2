boxed : Box(U64)
boxed = Box.box(42)

answer = Box.unbox(boxed) # 42

main! = |_args| {
    Ok({})
}
