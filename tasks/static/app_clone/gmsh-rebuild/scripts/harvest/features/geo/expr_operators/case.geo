
a = 7; b = 3;
Printf("%g %g %g %g %g", a + b, a - b, a * b, a / b, a ^ b);
Printf("%g %g %g", a % b, -a % b, a % -b);
Printf("%g %g %g %g", a | b, a & b, a >> 1, a << 2);
Printf("%g %g %g %g %g %g", a < b, a > b, a <= 7, a >= 8, a == 7, a != 7);
Printf("%g %g %g %g", a && 0, a || 0, !a, !0);
Printf("%g %g", a > b ? 100 : 200, (a < b) ? 1 : (a == 7) ? 2 : 3);
Printf("%g %g %g", -(a), +a, --a);
Printf("%g %g", 2^3^2, -2^2);
Printf("%g", 1e3 + 2.5E-1 + .5 + 3.);
c = a++; d = b--;
Printf("%g %g %g %g", a, b, c, d);
e = 1/0;
Printf("%g", e);
