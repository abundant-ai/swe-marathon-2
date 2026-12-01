SetFactory("OpenCASCADE");
General.Terminal = 1;

Box(1) = {0,0,0,1,1,1};
Sphere(2) = {2,0,0,0.5};
Cylinder(3) = {4,0,0,0,0,1,0.3};
Color Red{ Volume{1}; }
Color Blue{ Surface{7}; }
Color {10,200,30}{ Volume{3}; }
Rectangle(100) = {0,3,0,1,1};
Point(1000) = {5,5,5};
