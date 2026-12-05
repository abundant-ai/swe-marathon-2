View "o2S" {
SS2(0,0,0,1,0,0,0,1,0,0,0,1,0.5,0,0,0.5,0.5,0,0,0.5,0,0,0,0.5,0,0.5,0.5,0.5,0,0.5){0,0.963558,0.5,-0.7,0.605186,0.805186,0.125,-0.35,-0.225,0.255186};
SS2(0,1.6,0,1,1.6,0,0.15,2.6,0,0,1.6,1,0.5,1.6,0,0.575,2.1,0,0.075,2.1,0,0,1.6,0.5,0.075,2.1,0.5,0.5,1.6,0.5){1.28,2.72356,3.69077,0.58,2.12519,3.24706,2.3496,0.93,1.9996,1.77519};
TIME{0};
};
View[0].MaxRecursionLevel = 3;
View[0].TargetError = 0.001;
View[0].AdaptVisualizationGrid = 1;
Printf("level 3 tol 0.001: min %g max %g", View[0].Min, View[0].Max);
Plugin(MathEval).View = 0;
Plugin(MathEval).Expression0 = "v0";
Plugin(MathEval).Run;
Printf("adapted: %g elements min %g max %g", View[1].NbTimeStep, View[1].Min, View[1].Max);
Save View[1] "adapted_o2.pos";
Delete View[1];
