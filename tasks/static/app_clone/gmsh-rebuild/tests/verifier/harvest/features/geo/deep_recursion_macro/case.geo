
n = 0;
Macro Deep
  n++;
  If(n < 150)
    Call Deep;
  EndIf
Return
Call Deep;
Printf("n=%g", n);
