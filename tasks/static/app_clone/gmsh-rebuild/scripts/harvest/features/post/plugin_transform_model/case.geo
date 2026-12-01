SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Physical Volume(1) = {1};
Mesh.MeshSizeMax = 0.45;
Mesh.ElementOrder = 1;
Mesh 3;
Plugin(NewView).NumComp = 3;
Plugin(NewView).Type = "NodeData";
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "(y - 0.5)*1.0";
Plugin(ModifyComponents).Expression1 = "(0.5 - x)*1.0";
Plugin(ModifyComponents).Expression2 = "(0.2*z + 0.1*x*y)*1.0";
Plugin(ModifyComponents).View = 0;
Plugin(ModifyComponents).Run;
Plugin(Transform).View = 0;
Plugin(Transform).A11 = 2;
Plugin(Transform).A22 = 0.5;
Plugin(Transform).Tz = 1;
Plugin(Transform).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
