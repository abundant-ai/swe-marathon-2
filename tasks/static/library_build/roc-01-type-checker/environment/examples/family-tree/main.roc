Person : { name : Str, born : U64, children : List(Person) }

count_people : Person -> U64
count_people = |p| 1 + p.children.fold(0, |acc, child| acc + count_people(child))

eldest_child : Person -> Try(Str, [NoChildren])
eldest_child = |p|
    match p.children.first() {
        Ok(child) => Ok(child.name)
        Err(ListWasEmpty) => Err(NoChildren)
    }

main! = |_args| {
    tree = { name: "Rosa", born: 1931, children: [{ name: "Ana", born: 1958, children: [] }] }
    echo!(count_people(tree).to_str())
    Ok({})
}
