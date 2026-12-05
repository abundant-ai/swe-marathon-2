View "strings" {

T2(10,15,0){"top-left text"};
T2(-10,-15,0){"bottom-right", "second line"};
T2(100000,40,458770){"centered 18pt"};
T3(1,1,1,0){"3D label"};
T3(2,0,0.5,131342){"3D right aligned", "step 2"};
};
Save View[0] "s.pos";
PostProcessing.Format = 0;
Save View[0] "s_ascii.pos";
PostProcessing.Binary = 1;
Save View[0] "s_bin.pos";
Delete View[0];
Merge "s_ascii.pos";
Merge "s_bin.pos";
PostProcessing.Binary = 0; PostProcessing.Format = 10;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
