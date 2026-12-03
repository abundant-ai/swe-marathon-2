module bracket(len, holes) {
  difference() {
    hull() {
      cube([len, 10, 3]);
      translate([0, 0, 0]) cube([3, 10, 15]);
    }
    for (i = [1:holes]) translate([i * len / (holes + 1), 5, -1]) cylinder(h = 5, r = 1.6, $fn = 20);
  }
  echo(bracket = len, holes = holes, mass_estimate = len * 10 * 3 * 0.0012);
}

module spacer(h, d = 8) {
  translate([0, -20, 0]) difference() {
    cylinder(h = h, d = d, $fn = 32);
    cylinder(h = h * 3, d = d / 2, center = true, $fn = 32);
  }
  echo(undefined_in_spacer = spacer_width);
}
