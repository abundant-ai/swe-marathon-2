Merge "data.msh";
Printf("views %g", PostProcessing.NbViews);
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g steps %g min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.msh", i);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
