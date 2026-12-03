render_all : List(a) -> Str
render_all = |items| Str.join_with(items.map(|item| item.to_str()), "\n")

Money := { cents : I64 }.{
    to_str : Money -> Str
    to_str = |m| "${(m.cents // 100).to_str()}.${(m.cents % 100).to_str()}"

    add : Money, Money -> Money
    add = |a, b| { cents: a.cents + b.cents }
}

total : List(Money) -> Money
total = |amounts| amounts.fold({ cents: 0 }, |acc, m| acc.add(m, m))

main! = |_args| {
    amounts = [{ cents: 1250 }, { cents: 399 }]
    echo!(render_all(amounts))
    echo!(total(amounts).to_str())
    Ok({})
}
