// A deliberately heavy model (about 22 s to render on 16 cores; the holes dominate): a perforated sphere shell and rounded
// star-shaped fins (Minkowski sums of non-convex shapes are slow).
N = 1000; // [20:20:1200]
module star(n, r1, r2) polygon([for (i = [0:2 * n - 1]) let (a = i * 180 / n, r = i % 2 ? r2 : r1) [r * cos(a), r * sin(a)]]);
difference() {
  sphere(r = 50, $fn = 200);
  sphere(r = 46, $fn = 200);
  for (i = [0:N - 1]) let (a = i * 137.508, z = 1 - 2 * (i + 0.5) / N)
    rotate([0, acos(z), a]) cylinder(h = 120, r = 1.8, center = true, $fn = 32);
}
for (i = [0:11]) rotate([0, 0, i * 30]) translate([62, 0, -10])
  minkowski() { linear_extrude(20) star(9, 6, 3); sphere(1, $fn = 16); }
