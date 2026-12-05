
s() = Str("a", "bb", "ccc");
Printf("%g", #s());
s() += Str("dddd");
Printf("%g", #s());
For i In {0:#s()-1}
  Printf(StrCat(Sprintf("%g: ", i), s(i)));
EndFor
t() = Str();
Printf("%g", #t());
u() = Str({"x", "y"});
Printf(Str(u()));
Printf(StrCat(u()));
v = s(1);
Printf(v);
w = StrCat(s(0), s(2));
Printf(w);
