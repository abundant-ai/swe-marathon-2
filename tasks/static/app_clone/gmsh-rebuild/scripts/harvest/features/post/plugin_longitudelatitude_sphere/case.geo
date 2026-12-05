SetFactory("OpenCASCADE");
Sphere(1) = {0, 0, 0, 1};
Mesh.MeshSizeMax = 0.5;
Mesh 2;
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "x*y+z";
Plugin(ModifyComponents).Run;
Plugin(LongitudeLatitude).View = 0;
Plugin(LongitudeLatitude).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
