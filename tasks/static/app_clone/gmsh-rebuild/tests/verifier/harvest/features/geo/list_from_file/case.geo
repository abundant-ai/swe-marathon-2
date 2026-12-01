
l[] = ListFromFile("data.txt");
Printf("n = %g", #l[]);
For i In {0:#l[]-1}
  Printf("%g", l[i]);
EndFor
m[] = ListFromFile("missing.txt");
Printf("m = %g", #m[]);
