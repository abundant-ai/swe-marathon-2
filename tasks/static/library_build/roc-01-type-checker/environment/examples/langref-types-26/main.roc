Expr := [Num(I64), Add(Expr, Expr), Block(List(Stmt))]

Stmt := [Let(Str, Expr), Print(Expr)]

main! = |_args| {
    Ok({})
}
