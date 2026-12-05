SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Mesh 3;
RenumberMeshNodes;
RenumberMeshElements;
Save "ren.msh";
ReverseMesh Surface{1};
ReverseMesh Curve{1, 2};
Save "rev.msh";
ReorientMesh Volume{1};
Save "reo.msh";
