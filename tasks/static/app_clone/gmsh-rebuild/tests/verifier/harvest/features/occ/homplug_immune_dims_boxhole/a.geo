SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.35;
Box(1) = {0,0,0,2,2,1};
Cylinder(2) = {1,1,-1,0,0,3,0.3};
BooleanDifference{Volume{1};Delete;}{Volume{2};Delete;}
Physical Volume(1) = {1};
b[] = Boundary{Volume{1};};
Physical Surface(2) = b[];
Physical Surface(3) = {b[0]};
Mesh 3;
Plugin(HomologyComputation).ReductionImmunePhysicalGroups="3";Plugin(HomologyComputation).DimensionOfChainsToSave="1";Plugin(HomologyComputation).HomologyPhysicalGroupsBegin=100;Plugin(HomologyComputation).CohomologyPhysicalGroupsBegin=200;Plugin(HomologyComputation).ComputeCohomology=1;
Plugin(HomologyComputation).Run;
Save "out.msh";
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("view_%g.pos", i);
EndFor
