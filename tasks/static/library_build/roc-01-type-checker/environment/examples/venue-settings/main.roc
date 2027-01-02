Lighting : { brightness : U8, scene ?: Str }

Booking := { seats : U64 ?? 40, title : Str }

scene_name : Lighting -> Str
scene_name = |lights| lights.?scene ?? "plain"

make_booking : Str -> Booking
make_booking = |title| Booking.{ title }

seats_of : Booking -> U64
seats_of = |Booking.{ seats, title: _ }| seats

Ticket := { row : U8, seat : U8 }.{
    label : Ticket -> Str
    label = |t| "${t.row.to_str()}-${t.seat.to_str()}"
}

front_row : U8 -> Ticket
front_row = |seat| { row: 1, seat }

main! = |args| {
    n = args.len()
    echo!(scene_name({ brightness: 7 }))
    echo!(seats_of(make_booking("gala")).to_str())
    echo!(front_row(if n > 2 3 else 4).label())
    Ok({})
}
