
For (1:3)
  Printf("A");
EndFor
For (0:10:4)
  Printf("B");
EndFor
For i In {1:4}
  Printf("i=%g", i);
EndFor
For j In {10:1:-3}
  Printf("j=%g", j);
EndFor
For k In {0:1:0.25}
  Printf("k=%g", k);
EndFor
For m In {5:1}
  Printf("never");
EndFor
Printf("after j=%g k=%g", j, k);
For i In {1:2}
  For j In {1:2}
    Printf("%g %g", i, j);
  EndFor
EndFor
