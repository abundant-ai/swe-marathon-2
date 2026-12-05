SetFactory("OpenCASCADE");
Disk(1) = {0, 0, 0, 1};
Disk(2) = {0, 0, 0, 0.4};
BooleanDifference(3) = {Surface{1}; Delete;}{Surface{2}; Delete;};
Physical Surface(1) = {3};
Physical Curve(2) = {2};
Physical Curve(3) = {3};
Mesh.MeshSizeMax = 0.3;
Mesh 2;
Plugin(HomologyComputation).DomainPhysicalGroups = "1";
Plugin(HomologyComputation).ComputeCohomology = 1;
Plugin(HomologyComputation).HomologyPhysicalGroupsBegin = 100;
Plugin(HomologyComputation).CohomologyPhysicalGroupsBegin = 200;
Plugin(HomologyComputation).Run;
Plugin(HomologyPostProcessing).PhysicalGroupsOfOperatedChains = "100";
Plugin(HomologyPostProcessing).PhysicalGroupsOfOperatedChains2 = "200";
Plugin(HomologyPostProcessing).PhysicalGroupsToTraceResults = "1";
Plugin(HomologyPostProcessing).ApplyBoundaryOperatorToResults = 1;
Plugin(HomologyPostProcessing).Run;
Save "homology.msh";
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
