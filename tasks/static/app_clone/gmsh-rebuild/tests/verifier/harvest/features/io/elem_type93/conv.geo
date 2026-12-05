// write the hand-written mesh to every mesh format that supports its element type
Merge "in.msh";
Print.PostElementary = 1; Print.PostElement = 1; Print.PostGamma = 1; Print.PostEta = 1;
Print.PostSICN = 1; Print.PostSIGE = 1; Print.PostDisto = 1;
Save "o.pos";
Mesh.MshFileVersion = 1; Save "o1.msh";
Mesh.MshFileVersion = 2.2; Save "o22.msh";
Mesh.MshFileVersion = 3; Save "o3.msh";
Mesh.MshFileVersion = 4.0; Save "o40.msh";
Mesh.MshFileVersion = 4.1;
Save "o.vtk"; Save "o.unv"; Save "o.inp"; Save "o.mesh"; Save "o.su2";
 Save "o.dat"; Save "o.celum"; Save "o.ir3";
Save "o.mail"; Save "o.m"; Save "o.x3d"; Save "o.stl"; Save "o.wrl";
Save "o.off"; Save "o.obj"; Save "o.ply2"; Save "o.p3d"; Save "o.med"; Save "o.cgns";
Save "o.pvtu";
Mesh.Binary = 1;
Save "ob.msh"; Save "ob.unv"; Save "ob.stl"; Save "ob.su2"; Save "ob.x3d";
Mesh.MshFileVersion = 2.2; Save "ob22.msh";
