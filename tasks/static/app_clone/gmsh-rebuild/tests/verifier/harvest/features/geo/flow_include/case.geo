
Printf("main start");
a = 1;
Include "inc1.geo";
Printf("main a=%g b=%g c=%g", a, b, c);
For i In {1:2}
  Include "inc_loop.geo";
EndFor
Printf("counter %g", counter);
Include "sub/inc2.geo";
Include "nonexistent.geo";
Printf("main end");
