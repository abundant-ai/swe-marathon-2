SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Physical Surface(1) = {1};
Mesh.MeshSizeMax = 0.45;
Mesh.ElementOrder = 1;
Mesh 2;
Plugin(NewView).NumComp = 3;
Plugin(NewView).Type = "NodeData";
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "(y - 0.5)*1.0";
Plugin(ModifyComponents).Expression1 = "(0.5 - x)*1.0";
Plugin(ModifyComponents).Expression2 = "(0.2*z + 0.1*x*y)*1.0";
Plugin(ModifyComponents).View = 0;
Plugin(ModifyComponents).Run;
Plugin(Warp).View = 0;
Plugin(Warp).Factor = 0.1;
Plugin(Warp).SmoothingAngle = 30;
Plugin(Warp).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
