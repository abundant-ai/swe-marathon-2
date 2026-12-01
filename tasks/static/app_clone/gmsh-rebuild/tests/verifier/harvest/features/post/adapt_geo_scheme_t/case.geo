View "geoT" {
ST(0,0,0,1,0,0,0,1,0){1,-0.0644222,-0.483399,0.125993,0.289799,-0.200671};
ST(1.5,0,0,2.5,0,0,1.6,1,0){0.540302,-0.452036,-0.153666,0.327756,0.0179851,-0.332391};
INTERPOLATION_SCHEME {{1,0,0,0,0,0},{0,1,0,0,0,0},{0,0,1,0,0,0},{0,0,0,1,0,0},{0,0,0,0,1,0},{0,0,0,0,0,1}} {{0,0,0},{1,0,0},{0,1,0},{2,0,0},{1,1,0},{0,2,0}} {{1,-1,-1},{0,1,0},{0,0,1}} {{0,0,0},{1,0,0},{0,1,0}};
};
View[0].MaxRecursionLevel = 2;
View[0].TargetError = -1;
View[0].AdaptVisualizationGrid = 1;
Printf("level 2 tol -1: min %g max %g", View[0].Min, View[0].Max);
Plugin(MathEval).View = 0;
Plugin(MathEval).Expression0 = "v0";
Plugin(MathEval).Run;
Printf("adapted: %g elements min %g max %g", View[1].NbTimeStep, View[1].Min, View[1].Max);
Save View[1] "adapted_g.pos";
Delete View[1];
Save View[0] "scheme.msh";
