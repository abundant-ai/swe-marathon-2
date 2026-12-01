
s = "Hello World";
Printf(StrCat(s, " - ", "again"));
Printf(Str(s, "x", "y"));
Printf(UpperCase(s));
Printf(LowerCase(s));
Printf(LowerCaseIn(s));
Printf(StrSub(s, 0, 5));
Printf(StrSub(s, 6));
Printf(StrReplace(s, "o", "0"));
Printf(StrPrefix("dir/file.ext"));
Printf(StrRelative("dir/sub/file.ext"));
Printf(StrChoice(1, "yes", "no"));
Printf(StrChoice(0, "yes", "no"));
Printf("len %g find %g %g cmp %g %g %g", StrLen(s), StrFind(s, "World"), StrFind(s, "zz"),
       StrCmp("a", "b"), StrCmp("b", "a"), StrCmp(s, s));
Printf(DirName("a/b/c.geo"));
Printf(FixRelativePath("sub/x.geo"));
Printf(GetEnv("OMP_NUM_THREADS"));
Printf(StrCat("[", GetEnv("SURELY_UNDEFINED_VAR_XYZ"), "]"));
Printf("today len ok %g", StrLen(Today) > 5);
Printf(StrCat("[", OnelabAction, "]"));
Printf(Sprintf("%g-%g-%03g", 1, 2, 3));
Printf(Sprintf("no args"));
Printf(Sprintf("%e|%f|%5.2f|%-6g|", 12345.678, 1.5, 3.14159, 2));
Printf(N2S[3]);
