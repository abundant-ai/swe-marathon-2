Booking : { room : Str, start_hour : U64, end_hour : U64, organiser : Str }

overlaps : Booking, Booking -> Bool
overlaps = |a, b| a.room == b.room and a.start_hour < b.end_hour and b.start_hour < a.end_hour

conflicts : List(Booking) -> List((Str, Str))
conflicts = |bookings| {
    var $found = []
    for a in bookings {
        for b in bookings {
            if a.organiser != b.organiser and overlaps(a, b) {
                $found = $found.append((a.organiser, b.organiser))
            }
        }
    }
    $found
}

describe : (Str, Str) -> Str
describe = |(first, second)| "${first} clashes with ${second}"

main! = |_args| {
    bookings = [
        { room: "Fjord", start_hour: 9, end_hour: 11, organiser: "Sami" },
        { room: "Fjord", start_hour: 10, end_hour: 12, organiser: "Lea" },
        { room: "Delta", start_hour: 9, end_hour: 10, organiser: "Ivo" },
    ]
    for clash in conflicts(bookings) {
        echo!(describe(clash))
    }
    Ok({})
}
