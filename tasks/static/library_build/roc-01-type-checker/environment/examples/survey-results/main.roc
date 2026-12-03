Answer : { question : Str, rating : U64 }

answers : List(Answer)
answers = [
    { question: "Was the staff helpful?", rating: 5 },
    { question: "Was the room clean?" },
    { question: "Would you come back?", rating: 4 },
]

average_rating : List(Answer) -> U64
average_rating = |list|
    if list.is_empty() 0 else list.fold(0, |acc, a| acc + a.rating) // list.len()

low_ratings : List(Answer) -> List(Str)
low_ratings = |list| list.keep_if(|a| a.rating < 3).map(|a| a.question)

main! = |_args| {
    echo!("Average: ${average_rating(answers).to_str()}")
    echo!(Str.join_with(low_ratings(answers), "; "))
    Ok({})
}
