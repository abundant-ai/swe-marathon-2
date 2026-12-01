SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Physical Volume(1) = {1};
Mesh.MeshSizeMax = 0.45;
Mesh.ElementOrder = 1;
Mesh 3;
Plugin(NewView).NumComp = 9;
Plugin(NewView).Type = "NodeData";
Plugin(NewView).Run;
Plugin(ModifyComponents).Expression0 = "(1+x)*1.0";
Plugin(ModifyComponents).Expression1 = "(0.2*x*y)*1.0";
Plugin(ModifyComponents).Expression2 = "(0.1)*1.0";
Plugin(ModifyComponents).Expression3 = "(0.2*x*y)*1.0";
Plugin(ModifyComponents).Expression4 = "(0.3*y)*1.0";
Plugin(ModifyComponents).Expression5 = "(-0.3*x)*1.0";
Plugin(ModifyComponents).Expression6 = "(0.1)*1.0";
Plugin(ModifyComponents).Expression7 = "(-0.3*x)*1.0";
Plugin(ModifyComponents).Expression8 = "(0.5+z*z)*1.0";
Plugin(ModifyComponents).View = 0;
Plugin(ModifyComponents).Run;
Plugin(Eigenvalues).View = 0;
Plugin(Eigenvalues).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
