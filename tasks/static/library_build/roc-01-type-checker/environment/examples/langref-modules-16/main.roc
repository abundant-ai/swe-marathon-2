FooBar :: [].{
	Foo := [BarVal(Bar), Nothing]

	Bar := [FooVal(Foo), Nothing]
}

main! = |_args| {
    Ok({})
}
