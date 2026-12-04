trait Foo {
    fn foo(self) -> Self;
}

trait Bar<T> {
    fn bar(self) -> T;
}

// Equivalent to:
// trait Baz<T>: Foo + Bar<T> {}
//
// impl<T, U> Baz<T> for U where U: Foo + Bar<T> {}
trait Baz<T> = Foo + Bar<T>;
