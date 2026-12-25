Light := [Red, Green]

pick_inferred = |n| if n > 0 Red else Green

pick : U64 -> [Red, Green]
pick = |n| if n > 0 Red else Green

a : Light
a = pick_inferred(1) # This is fine.

b : Light
b = pick(1) # ERROR! pick returns [Red, Green], which is not a Light.

main! = |_args| {
    Ok({})
}
