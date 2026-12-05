View "bad" {
  ST(0,0,0,1,0,0,0,1,0){1,2};
  SQ(0,0,0,1,0,0,1,1,0,0,1,0){1,2,3,4,5,6,7};
};
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
