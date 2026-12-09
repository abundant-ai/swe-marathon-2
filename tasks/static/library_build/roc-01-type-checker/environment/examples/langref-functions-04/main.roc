make_adder : U64 -> (U64 -> U64)
make_adder = |amount| |n| n + amount

add_five = make_adder(5)

answer = add_five(1) # 6

main! = |_args| {
    Ok({})
}
