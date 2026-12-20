// A 2D nameplate for laser cutting: outline, engraved text, mounting holes.
name = "OPENSCAD"; // 16
subtitle = "Workshop 7"; // 24
width = 120; // [60:5:200]
height = 40; // [20:5:80]
hole_d = 4; // [2:0.5:8]
border = 3;

module plate() offset(r = 4, $fn = 32) offset(delta = -4) square([width, height], center = true);
module holes() for (x = [-1, 1]) translate([x * (width / 2 - 8), 0]) circle(d = hole_d, $fn = 24);
difference() {
  plate();
  holes();
  difference() {
    offset(delta = -border) plate();
    offset(delta = -border - 1) plate();
  }
  translate([0, 4]) text(name, size = 11, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
  translate([0, -11]) text(subtitle, size = 5, halign = "center", valign = "center", font = "Liberation Serif:style=Italic");
}
