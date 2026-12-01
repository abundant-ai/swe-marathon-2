
For i In {1:3}
  Include "body.geo";
EndFor
Call FromInclude;
Printf("total %g", total);
