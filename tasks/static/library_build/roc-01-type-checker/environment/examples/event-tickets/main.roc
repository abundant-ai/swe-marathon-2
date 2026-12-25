Seat : { row : Str, number : U64 }

Ticket : { event : Str, seat : Seat, price : U64 }

same_event : Ticket, Ticket -> Bool
same_event = |a, b| a.event == b.event

seat_label : Seat -> Str
seat_label = |seat| "${seat.row}${seat.number.to_str()}"

price_with_fee : Ticket -> U64
price_with_fee = |ticket| ticket.price + ticket.price / 10

discount : Ticket -> (U64 -> U64)
discount = |ticket| if ticket.price > 5000 |p| p - 500 else |p| p

same_discount : Ticket, Ticket -> Bool
same_discount = |a, b| discount(a) == discount(b)

main! = |_args| {
    t1 = { event: "Quartet at the Mill", seat: { row: "C", number: 14 }, price: 4200 }
    t2 = { event: "Quartet at the Mill", seat: { row: "C", number: 15 }, price: 4200 }
    echo!("${seat_label(t1.seat)} and ${seat_label(t2.seat)}: ${Str.inspect(same_event(t1, t2))}")
    echo!(price_with_fee(t1).to_str())
    echo!(Str.inspect(same_discount(t1, t2)))
    Ok({})
}
