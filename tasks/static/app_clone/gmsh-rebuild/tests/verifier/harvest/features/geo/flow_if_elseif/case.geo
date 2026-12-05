
For i In {0:4}
  If(i == 0)
    Printf("zero");
  ElseIf(i == 1)
    Printf("one");
  ElseIf(i < 3)
    Printf("two");
  Else
    If(i == 3)
      Printf("three");
    Else
      Printf("four");
    EndIf
  EndIf
EndFor
If(0)
  If(1)
    Printf("not here");
  EndIf
  For i In {1:3}
    Printf("not here");
  EndFor
ElseIf(0)
  Printf("nope");
EndIf
If(1) Printf("inline"); EndIf
