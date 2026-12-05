
Printf(General.Version);
Printf(StrCat("[", Mesh.Format, "]"));
s = General.DefaultFileName;
Printf(s);
Printf(StrCat("prefix ", Geometry.OCCTargetUnit));
Printf("%g %g", Mesh.Algorithm, Geometry.Tolerance);
Printf("%g", View.Format);
Printf(StrCat("pf ", PostProcessing.Format));
Printf(Print.Parameter);
