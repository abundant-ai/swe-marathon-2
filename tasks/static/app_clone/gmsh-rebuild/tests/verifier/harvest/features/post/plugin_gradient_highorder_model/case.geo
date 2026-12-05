SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Physical Surface(1) = {1};
Mesh.MeshSizeMax = 0.45;
Mesh.ElementOrder = 2;
Mesh 2;
Plugin(NewView).NumComp = 1;
Plugin(NewView).Type = "NodeData";
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "(Sin(3*x) + y*z + 0.5*y)*1.0";
Plugin(ModifyComponents).View = 0;
Plugin(ModifyComponents).Run;
Plugin(Gradient).View = 0;
Plugin(Gradient).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
