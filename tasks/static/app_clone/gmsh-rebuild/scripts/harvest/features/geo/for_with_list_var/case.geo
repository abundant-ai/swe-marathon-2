
l[] = {3, 1, 4, 1, 5};
s = 0;
For i In {0:#l[]-1}
  s += l[i];
EndFor
Printf("sum %g", s);
For (1:2)
  For j In {1:2}
    If(j == 2)
      Printf("break-like %g", j);
    EndIf
  EndFor
EndFor
For k In {1:3:0}
  Printf("zero step %g", k);
EndFor
