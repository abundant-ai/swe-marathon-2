View "few" {
SP(0,0,0){0};
SP(1,0,0){0.963558};
};
Plugin(Tetrahedralize).View = 0;
Plugin(Tetrahedralize).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
