// The four modifiers and a background object, for the preview and thrown-together views.
difference() {
  cube(30, center = true);
  #cylinder(h = 40, r = 8, center = true, $fn = 48);
  %translate([0, 0, 20]) sphere(10, $fn = 32);
}
translate([45, 0, 0]) {
  *sphere(12);
  rotate([90, 0, 0]) cylinder(h = 20, r = 6, center = true, $fn = 32);
}
translate([-45, 0, 0]) color("Orchid", 0.5) cube(15, center = true);
