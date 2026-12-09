Contact : { name : Str, phone : Str, city : Str }

format_contact : Contact -> Str
format_contact = |c| "${c.name} (${c.city}): ${c.phone}"

by_city : List(Contact), Str -> List(Contact)
by_city = |contacts, city| contacts.keep_if(|c| c.city == city)

normalise_phone : Str -> Str
normalise_phone = |phone| Str.strip_spaces(phone)

new_contact : Str, Str -> Contact
new_contact = |name, phone| { name, phone: normalise_phone(phone) }

main! = |_args| {
    contacts = [new_contact("Oskar", " 555 0101 ")]
    for c in by_city(contacts, "Bergen") {
        echo!(format_contact(c))
    }
    echo!(Str.inspect(contacts.len()))
    Ok({})
}
