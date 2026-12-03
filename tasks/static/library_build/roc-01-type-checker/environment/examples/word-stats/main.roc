word_lengths : List(Str) -> List(U64)
word_lengths = |words| words.map(|w| w.to_utf8().len())

longest : List(Str) -> Str
longest = |words| words.fold("", |best, w| if w.to_utf8().len() > best.to_utf8().len() w else best)

join_words = |words, sep| Str.join_with(words, sep, "")

count_vowels : Str -> U64
count_vowels = |w| w.to_utf8().count_if(|b| b == 97 or b == 101 or b == 105 or b == 111 or b == 117)

main! = |_args| {
    words = ["harbor", "lighthouse", "fog", "gull"]
    echo!(longest(words))
    echo!(Str.inspect(word_lengths(words)))
    echo!(count_vowels("lighthouse").to_str())
    echo!(join_words(words, " "))
    Ok({})
}
