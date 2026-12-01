Merge "in.ply";
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("view%g.pos", i);
EndFor
