View "manual quad" {
SQ(0,0,0,1,0,0,1,1,0,0,1,0){1,2,3,4};
INTERPOLATION_SCHEME
{{1/4,-1/4, 1/4,-1/4},{1/4, 1/4,-1/4,-1/4},{1/4, 1/4, 1/4, 1/4},{1/4,-1/4,-1/4, 1/4}}
{{0, 0, 0},{1, 0, 0},{0, 1, 0},{1, 1, 0}};
};
View[0].MaxRecursionLevel = 3;
View[0].TargetError = -1;
View[0].AdaptVisualizationGrid = 1;
Printf("level 3 tol -1: min %g max %g", View[0].Min, View[0].Max);
Plugin(MathEval).View = 0;
Plugin(MathEval).Expression0 = "v0";
Plugin(MathEval).Run;
Printf("adapted: %g elements min %g max %g", View[1].NbTimeStep, View[1].Min, View[1].Max);
Save View[1] "adapted_q.pos";
Delete View[1];
Save View[0] "q.msh";
