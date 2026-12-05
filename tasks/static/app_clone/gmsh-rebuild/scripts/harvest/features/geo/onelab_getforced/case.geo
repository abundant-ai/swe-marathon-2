
val = 12;
lst() = {11, 22, 33};
Struct ns::st [ Dim 2, Lst {1, 2, 3}, Name "nm", SL Str[{"a", "b"}] ];
Printf("%g %g %g", GetForced(val, 1), GetForced(nope, 1), GetForced(nope));
Printf("%g %g %g", GetForced(lst(1), -1), GetForced(lst(9), -1), GetForced(nolst(0), -2));
Printf("%g %g", GetForced(ns::st.Dim, -1), GetForced(ns::st.Nope, -1));
Printf("%g %g", GetForced(ns::st.Lst(2), -1), GetForced(ns::st.Lst(7), -1));
str = "abc";
Printf(GetForcedStr(str, "dflt"));
Printf(GetForcedStr(nostr, "dflt"));
Printf(StrCat("[", GetForcedStr(nostr), "]"));
Printf(GetForcedStr(ns::st.Name, "dflt"));
Printf(GetForcedStr(ns::st.NoName, "dflt"));
Printf("%g %g %g %g", Exists(val), Exists(nope), Exists(lst), Exists(str));
Printf("%g %g %g", Exists(ns::st), Exists(ns::st.Dim), Exists(ns::st.Zzz));
Printf("%g %g", FileExists("case.geo"), FileExists("nofile.geo"));
