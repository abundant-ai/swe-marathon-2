make_inferred = |x| { x, y: 0 }

make : F64 -> { x : F64, y : F64 }
make = |x| { x, y: 0 }

a : Point
a = make_inferred(1) # This is fine.

b : Point
b = make(1) # ERROR! make returns { x : F64, y : F64 }, which is not a Point.

main! = |_args| {
    Ok({})
}
