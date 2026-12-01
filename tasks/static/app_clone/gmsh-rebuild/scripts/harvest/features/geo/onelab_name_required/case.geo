
DefineConstant[ a = {1, Min 0, Max 2} ];
DefineConstant[ s = {"x", Choices {"x", "y"}} ];
Printf("a=%g", a); Printf(s);
DefineConstant[ l = {{1, 2, 3}, Name "P/l"} ];
Printf("%g", #l[]);
