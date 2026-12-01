Merge "in.msh";
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("view%g.pos", i);
  Save View[i] Sprintf("view%g.msh", i);
EndFor
Print.PostElementary = 0;
