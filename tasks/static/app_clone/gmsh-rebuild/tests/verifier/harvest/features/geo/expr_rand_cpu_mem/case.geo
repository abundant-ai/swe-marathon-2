
r = Rand(0);
Printf("rand0 %g", r);
Printf("rand1 %.6f %.6f", Rand(1), Rand(10));
t = Cpu; m = Memory; tm = TotalMemory;
Printf("cpu ok %g mem ok %g tot ok %g", t >= 0, m >= 0, tm >= 0);
Printf("level %g", TestLevel);
If(1)
  Printf("level in if %g", TestLevel);
  If(1)
    Printf("nested level %g", TestLevel);
  EndIf
EndIf
