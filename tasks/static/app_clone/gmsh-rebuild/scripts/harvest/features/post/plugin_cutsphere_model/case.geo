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
Plugin(CutSphere).Xc = 0.5;
Plugin(CutSphere).Yc = 0.5;
Plugin(CutSphere).Zc = 0.5;
Plugin(CutSphere).R = 0.4;
Plugin(CutSphere).View = 0;
Plugin(CutSphere).ExtractVolume = 1;
Plugin(CutSphere).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
