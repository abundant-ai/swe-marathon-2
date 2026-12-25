Address : { name : Str, street : Str, city : Str, postcode : Str }

Parcel : { to : Address, weight_grams : U64, express : Bool }

label : Parcel -> Str
label = |parcel| {
    a = parcel.to
    service = if parcel.express "EXPRESS" else "STANDARD"
    "${service}\n${a.name}\n${a.street}\n${a.postcode} ${a.city}\n${parcel.weight_grams} g"
}

with_new_city : Parcel, Str -> Parcel
with_new_city = |parcel, city| { ..parcel, city: city }

mark_express : Parcel -> Parcel
mark_express = |parcel| { ..parcel, express: Bool.True }

main! = |_args| {
    parcel = {
        to: { name: "Mina Ross", street: "4 Quay Lane", city: "Leith", postcode: "EH6 6LX" },
        weight_grams: 1250,
        express: Bool.False,
    }
    echo!(label(mark_express(parcel)))
    echo!(label(with_new_city(parcel, "Perth")))
    Ok({})
}
