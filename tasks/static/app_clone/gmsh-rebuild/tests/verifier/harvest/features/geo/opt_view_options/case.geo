View "v" {
SP(0,0,0){1}; SP(1,0,0){2}; ST(0,0,0,1,0,0,0,1,0){1,2,3};
};

View[0].IntervalsType = 2; Printf("%g", View[0].IntervalsType);
View[0].NbIso += 5; Printf("%g", View[0].NbIso);
View[0].RangeType++; Printf("%g", View[0].RangeType);
View[0].Name = "renamed"; Printf(View[0].Name);
View.NbIso = 7;
View[0].Format = "%.2f"; Printf(View[0].Format);
Printf("%g %g", View[0].Max, View[0].Min);
View[3].NbIso = 1;
View[0].Nope = 1;
View[0].Color.Points = Red;
View[0].Color.Triangles = {0, 128, 255};
View[0].ColorTable = {Red, Green, {0, 0, 255}, {10, 20, 30, 40}};
View.ColorTable = {Black, White};
View[0].Color.Nope = Red;
Save View[0] "v.pos";
Save View[5] "x.pos";
Frob View[0] "x.pos";
Printf("%g", PostProcessing.NbViews);
