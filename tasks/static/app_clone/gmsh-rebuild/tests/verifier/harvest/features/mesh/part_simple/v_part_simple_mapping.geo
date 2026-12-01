SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Physical Volume("v") = {1};
Physical Surface("s") = {1,2,3};
Mesh 3;
Plugin(SimplePartition).NumSlicesX = 3;
Plugin(SimplePartition).MappingX = "t^2";
Plugin(SimplePartition).NumSlicesY = 2;
Plugin(SimplePartition).MappingY = "Sqrt(t)";
Plugin(SimplePartition).Run;
Save "v_part_simple_mapping.msh";
