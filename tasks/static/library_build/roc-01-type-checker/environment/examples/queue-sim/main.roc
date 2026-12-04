Queue := { items : List(Str) }.{
    empty : Queue
    empty = { items: [] }

    push : Queue, Str -> Queue
    push = |q, item| { items: q.items.append(item) }

    size : Queue -> U64
    size = |q| q.items.len()
}

no_one : List(a)
no_one = []

served_first : Queue -> Str
served_first = |q|
    match q.items {
        [first, ..] => first
    }

main! = |_args| {
    q = Queue.empty.push("Noor").push("Kai").push("Ola")
    echo!("${q.size().to_str()} waiting; first is ${served_first(q)}")
    echo!(no_one.len().to_str())
    Ok({})
}
