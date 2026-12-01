
Merge "a.msh";
CreateTopology;
cnt_Curve[] = Curve{:}; cnt_Surface[] = Surface{:};
Printf("c=%g s=%g", #cnt_Curve[], #cnt_Surface[]);
CreateTopology{1, 0};
CreateGeometry;
cnt_Curve[] = Curve{:};
Printf("after geometry c=%g", #cnt_Curve[]);
