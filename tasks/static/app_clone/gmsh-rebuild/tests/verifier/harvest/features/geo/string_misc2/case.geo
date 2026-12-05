
Printf(StrCat("[", CodeName, "]"));
Printf(StrRelative("a/b"));
Printf(StrPrefix("noext"));
Printf(StrPrefix(".hidden"));
Printf(StrSub("abcdef", 2, 10));
Printf(StrReplace("aaa", "a", "bb"));
Printf(UpperCase(""));
Printf(DirName("nodir"));
Printf("%g %g", StrFind("", "a"), StrLen(""));
x() = Str("p", "q");
x() += Str(x());
Printf("%g", #x());
y() = Str[x()];
Printf(StrCat(y(0), y(3)));
z = "abc";
z() = Str("d");
Printf("%g", #z());
