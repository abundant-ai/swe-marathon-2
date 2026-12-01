
View "a" { SP(0,0,0){1}; SP(1,0,0){2}; };
View "b" { SP(0,0,0){3}; SP(1,0,0){4}; };
View[0].NbIso = 4;
Alias View[0];
AliasWithOptions View[0];
CopyOptions View[0, 1];
Alias View[9];
Printf("views %g, nbiso1 %g", PostProcessing.NbViews, View[1].NbIso);
Combine ElementsByViewName;
Printf("after combine %g", PostProcessing.NbViews);
Combine TimeStepsFromAllViews;
Combine Views;
Combine TimeSteps;
Combine Elements;
Combine Nonsense;
Printf("final %g", PostProcessing.NbViews);
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("v%g.pos", i);
EndFor
