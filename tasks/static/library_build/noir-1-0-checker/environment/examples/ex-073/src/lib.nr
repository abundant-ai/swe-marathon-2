fn example<T>()
    where T: Foo + Foo2
{
    <T as Foo>::bar();
    <T as Foo2>::bar();
}
