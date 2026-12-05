Plugin(VoroMetal).ComputeBestSeeds = 1;
Plugin(VoroMetal).ComputeMicrostructure = 0;
Plugin(VoroMetal).SeedsFile = "seeds.txt";
Plugin(VoroMetal).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
