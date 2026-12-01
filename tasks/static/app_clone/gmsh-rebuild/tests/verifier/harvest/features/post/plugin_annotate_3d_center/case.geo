View "s2" {
ST(0,0,0,1,0,0,0,1,0){0,0.963558,0.5,1.19867,1.99749,1.69867};
ST(0,1.6,0,1,1.6,0,0.15,2.6,0){1.28,2.72356,3.69077,2.47867,3.75749,4.88181};
ST(0,3.2,0,1,3.2,0,0.3,4.2,0){5.12,7.04356,9.57819,6.31867,8.07749,10.7544};
SQ(1.6,0,0,2.6,0,0,2.6,1,0,1.6,1,0){0.873133,-0.236155,1.04384,1.85313,1.75888,0.575502,1.8555,2.73888};
SQ(1.6,1.6,0,2.6,1.6,0,2.75,2.6,0,1.75,2.6,0){2.92113,2.29184,5.10503,5.50713,3.80688,3.1035,5.93311,6.36331};
SQ(1.6,3.2,0,2.6,3.2,0,2.9,4.2,0,1.9,4.2,0){7.52913,7.37984,11.8861,11.8362,8.41488,8.1915,12.7371,12.6683};
};
Plugin(Annotate).ThreeD = 1;
Plugin(Annotate).X = 0.5;
Plugin(Annotate).Y = 0.5;
Plugin(Annotate).Z = 0.5;
Plugin(Annotate).Text = "3D note";
Plugin(Annotate).Align = "Center";
Plugin(Annotate).Font = "Courier-Bold";
Plugin(Annotate).FontSize = 20;
Plugin(Annotate).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
