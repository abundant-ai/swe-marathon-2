
x = 0.7; y = -2.25;
Printf("%.12g %.12g %.12g %.12g", Exp(x), Log(x), Log10(x), Sqrt(x));
Printf("%.12g %.12g %.12g %.12g", Sin(x), Asin(x), ArcSin(x), Cos(x));
Printf("%.12g %.12g %.12g %.12g", Acos(x), ArcCos(x), Tan(x), Atan(x));
Printf("%.12g %.12g %.12g %.12g", ArcTan(x), Atan2(x, y), ArcTan2(y, x), Sinh(x));
Printf("%.12g %.12g %.12g %.12g", Cosh(x), Tanh(x), Fabs(y), Abs(y));
Printf("%g %g %g %g %g", Floor(y), Ceil(y), Round(y), Round(2.5), Round(-2.5));
Printf("%g %g %g %g", Fmod(7.5, 2), Modulo(-7.5, 2), Hypot(3, 4), Step(-1));
Printf("%g %g %g %g", Step(0), Step(2), Max(3, 9), Min(3, 9));
Printf("%.16g %g %g %g", Pi, GMSH_MAJOR_VERSION, GMSH_MINOR_VERSION, GMSH_PATCH_VERSION);
Printf("%g %g", MPI_Rank, MPI_Size);
Printf("%g", Sqrt(-1));
Printf("%g", Log(0));
