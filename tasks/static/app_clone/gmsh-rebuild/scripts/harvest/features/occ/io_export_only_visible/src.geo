SetFactory("OpenCASCADE");
General.Terminal = 1;

Box(1) = {0,0,0,1,1,1};
Sphere(2) = {2,0,0,0.5};
Cylinder(3) = {4,0,0,0,0,1,0.3};
Color Red{ Volume{1}; }
Color Blue{ Surface{7}; }
Color {10,200,30}{ Volume{3}; }
Geometry.OCCExportOnlyVisible = 1;
Hide{ Volume{2}; }
Recursive Hide{ Volume{3}; }
