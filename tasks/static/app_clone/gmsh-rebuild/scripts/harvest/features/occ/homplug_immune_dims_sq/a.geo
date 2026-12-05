SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.3;
Rectangle(1) = {0,0,0,2,2};
Disk(2) = {0.6,1,0,0.3};
Disk(3) = {1.4,1,0,0.3};
BooleanDifference{Surface{1};Delete;}{Surface{2,3};Delete;}
Physical Surface(1) = {1};
c[] = Boundary{Surface{1};};
Physical Curve(2) = c[];
Physical Curve(3) = {c[0]};
Mesh 2;
Plugin(HomologyComputation).ReductionImmunePhysicalGroups="3";Plugin(HomologyComputation).DimensionOfChainsToSave="1";Plugin(HomologyComputation).HomologyPhysicalGroupsBegin=100;Plugin(HomologyComputation).CohomologyPhysicalGroupsBegin=200;Plugin(HomologyComputation).ComputeCohomology=1;
Plugin(HomologyComputation).Run;
Save "out.msh";
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("view_%g.pos", i);
EndFor
