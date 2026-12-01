View "uneven" {
ST(0,0,0,1,0,0,0,1,0){0,0.963558,0.5,1.19867,1.99749,1.69867,2.38942,2.99166,2.88942};
ST(2,0,0,3,0,0,2,1,0){0.515501,-0.687766,1.6155,1.33499,0.181723,2.43499};
SQ(4,0,0,5,0,0,5,1,0,4,1,0){-0.883455,0.21512,2.21512,0.816545,0.227236,1.40485,3.40485,1.92724,1.36873,2.57844,4.57844,3.06873};
TIME{0,0.1,0.7};
};
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
For s In {0:View[0].NbTimeStep-1}
  View[0].TimeStep = s;
  Printf("step %g min %g max %g", s, View[0].Min, View[0].Max);
EndFor
