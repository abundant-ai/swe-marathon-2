
Struct S [ a 1, l {1, 2, 3}, s "str" ];
Printf("%g", S.a);
y = S.l(1)++;
Printf("%g", S.l(1));
Printf("%g", S.l[2]);
Struct N::T [ v 3 ];
Printf("%g", N::T.v);
Printf(N::T.v == 3 ? "yes" : "no");
Printf(StrCat(S.s, "!"));
Printf("%g", #S.nolist());
