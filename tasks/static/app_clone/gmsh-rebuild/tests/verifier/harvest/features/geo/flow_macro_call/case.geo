
Macro Square
  r = x * x;
  Printf("square of %g = %g", x, r);
Return

Macro "Quoted"
  Printf("quoted macro");
Return

Macro StrCat("Built", "Name")
  Printf("built name macro");
Return

Macro Rec
  depth = depth - 1;
  Printf("depth %g", depth);
  If(depth > 0)
    Call Rec;
  EndIf
Return

For x In {1:3}
  Call Square;
EndFor
Call Quoted;
Call "Quoted";
nm = "BuiltName";
Call nm;
Call StrCat("Built", "Name");
depth = 3;
Call Rec;
Call Missing;
