Status : [Placed, Packed, Shipped, Delivered]

Order : { id : U64, status : Status, lines : U64 }

next_status : Status -> Status
next_status = |status|
    match status {
        Placed => Packed
        Packed => Shipped
        Shipped => Delivered
        Delivered => Delivered
    }

status_for : U64 -> Status
status_for = |days| if days < 1 Placed else if days < 2 Packed else Returned

line_count_label : Order -> Str
line_count_label = |order| order.lines * 1

show_all : List(a) -> Str where [a.to_str : a -> Str]
show_all = |items| Str.join_with(items.map(|item| item.to_str()), ", ")

order_ids : List(Order) -> Str
order_ids = |orders| show_all(orders)

main! = |_args| {
    order = { id: 7, status: Placed, lines: 3 }
    echo!(Str.inspect(next_status(order.status)))
    echo!(Str.inspect(status_for(3)))
    echo!(line_count_label(order))
    echo!(order_ids([order]))
    Ok({})
}
