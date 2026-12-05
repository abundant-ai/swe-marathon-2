
names() = Str("alpha", "beta", "gamma");
vals() = {10, 20, 30};
DefineConstant[ p = {20, Choices{vals() = names()}, Name "E/p"} ];
Printf("p=%g", p);
bad() = Str("a", "b");
DefineConstant[ q = {1, Choices{vals() = bad()}, Name "E/q"} ];
DefineConstant[ r = {1, Choices{vals() = nostr()}, Name "E/r"} ];
DefineConstant[ s = {"a", Choices {"a", "b"}, Name "E/s", Help "x", Label "y", Kind "dir"} ];
Printf(s);
