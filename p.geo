SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0,0,0,1,1, Pi/2};
s[] = Surface{:};
For i In {0:#s[]-1}
c[] = CenterOfMass Surface{s[i]};
Printf("S%g %g %g %g", s[i], c[0], c[1], c[2]);
EndFor
