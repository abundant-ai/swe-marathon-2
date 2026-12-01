SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Physical Volume(1) = {1};
Mesh.MeshSizeMax = 0.45;
Mesh.ElementOrder = 1;
Mesh 3;
Plugin(NewView).NumComp = 1;
Plugin(NewView).Type = "NodeData";
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "(Sin(3*x) + y*z + 0.5*y)*1.0";
Plugin(ModifyComponents).View = 0;
Plugin(ModifyComponents).Run;
Plugin(NewView).NumComp = 3;
Plugin(NewView).Value = 2.5;
Plugin(NewView).Type = "ElementData";
Plugin(NewView).PhysicalGroup = 1;
Plugin(NewView).Run;
Plugin(NewView).Type = "ElementNodeData";
Plugin(NewView).NumComp = 9;
Plugin(NewView).Run;
Plugin(NewView).Type = "Bogus";
Plugin(NewView).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
