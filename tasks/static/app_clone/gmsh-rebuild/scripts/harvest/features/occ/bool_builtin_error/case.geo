SetFactory("OpenCASCADE");
General.Terminal = 1;
SetFactory("Built-in");
Point(1) = {0,0,0};
BooleanUnion{ Point{1}; }{ Point{1}; }
