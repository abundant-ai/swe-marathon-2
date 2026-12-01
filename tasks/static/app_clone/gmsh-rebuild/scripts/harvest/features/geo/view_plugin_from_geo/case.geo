
View "a" { ST(0,0,0, 1,0,0, 0,1,0){1, 2, 3}; };
Plugin(Scal2Vec).ViewX = 0;
Plugin(Scal2Vec).ViewY = 0;
Plugin(Scal2Vec).Run;
Plugin(NoSuchPlugin).Run;
Plugin(Scal2Vec).NoSuchOption = 1;
Plugin(Annotate).Text = "hello";
Plugin(Annotate).Run;
Plugin(Scal2Vec).Frob;
Printf("%g", PostProcessing.NbViews);
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("v%g.pos", i);
EndFor
