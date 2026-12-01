Merge "mesh.msh";
Merge "d1.msh";
Merge "d2.msh";
Merge "d1.msh";
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
