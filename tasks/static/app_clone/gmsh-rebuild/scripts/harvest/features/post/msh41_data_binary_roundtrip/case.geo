Merge "mesh.msh";
Plugin(NewView).NumComp = 3;
Plugin(NewView).Run;
Plugin(NewView).NumComp = 1;
Plugin(NewView).Type = "ElementData";
Plugin(NewView).Run;
Mesh.Binary = 1;
PostProcessing.SaveMesh = 0;
Save View[0] "v0.msh";
Save View[1] "v1.msh";
Delete View[1]; Delete View[0];
Merge "v0.msh";
Merge "v1.msh";
Mesh.Binary = 0;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
