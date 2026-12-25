$fn = 24;
echo(version = "solid", n = 3);
color("tomato") difference() {
  cube([20, 14, 8], center = true);
  cylinder(h = 10, r = 4, center = true);
}
color([0.2, 0.5, 0.9, 0.7]) translate([0, 0, 6]) sphere(r = 3);
