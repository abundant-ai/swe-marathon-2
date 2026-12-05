// Parametric electronics enclosure: a box with screw bosses and vents, and its lid.
/* [Box] */
// Inner width (mm)
inner_width = 60; // [30:1:150]
// Inner depth (mm)
inner_depth = 40; // [20:1:120]
// Inner height (mm)
inner_height = 25; // [10:0.5:80]
// Wall thickness
wall = 2; // [1:0.5:5]
// Corner radius
corner_r = 3; // [0:0.5:10]
/* [Lid] */
// Show the lid beside the box
show_lid = true;
// Lid style
lid_style = "snap"; // [flat:Flat, snap:Snap fit, screw:Screwed]
lid_gap = 0.3; // 0.05
/* [Vents] */
vent_count = 6; // [0:12]
vent_width = 2; // [1, 1.5, 2, 3]
/* [Label] */
label = "SENSOR-01"; // 12
label_size = 6; // [3:0.5:12]
/* [Hidden] */
$fn = 40;
boss_r = 3.5;
screw_r = 1.3;

function outer() = [inner_width + 2 * wall, inner_depth + 2 * wall];
function boss_positions() = [for (x = [0, 1], y = [0, 1])
  [x ? inner_width - boss_r : boss_r, y ? inner_depth - boss_r : boss_r]];

module rounded_rect(size, r) {
  if (r <= 0) square(size);
  else offset(r = r) offset(delta = -r) square(size);
}

module shell() {
  difference() {
    linear_extrude(inner_height + wall) rounded_rect(outer(), corner_r);
    translate([wall, wall, wall]) linear_extrude(inner_height + 1) rounded_rect([inner_width, inner_depth], max(corner_r - wall, 0));
    for (i = [0:vent_count - 1]) if (vent_count > 0)
      translate([wall + inner_width * (i + 1) / (vent_count + 1) - vent_width / 2, -1, wall + inner_height * 0.4])
        cube([vent_width, wall + 2, inner_height * 0.4]);
  }
  for (p = boss_positions()) translate([wall + p[0], wall + p[1], wall])
    difference() {
      cylinder(h = inner_height - 2, r = boss_r);
      cylinder(h = inner_height, r = screw_r);
    }
}

module lid() {
  linear_extrude(wall) rounded_rect(outer(), corner_r);
  if (lid_style == "snap")
    translate([wall + lid_gap, wall + lid_gap, wall]) linear_extrude(2)
      difference() {
        rounded_rect([inner_width - 2 * lid_gap, inner_depth - 2 * lid_gap], max(corner_r - wall, 0));
        offset(delta = -1.2) rounded_rect([inner_width - 2 * lid_gap, inner_depth - 2 * lid_gap], max(corner_r - wall, 0));
      }
  translate([outer()[0] / 2, outer()[1] / 2, wall - 0.01]) color("white")
    linear_extrude(0.6) text(label, size = label_size, halign = "center", valign = "center", font = "Liberation Sans:style=Bold");
}

echo(str("Enclosure ", outer()[0], " x ", outer()[1], " x ", inner_height + wall, " mm, style ", lid_style));
assert(inner_width > 2 * boss_r * 2, "inner_width too small for the screw bosses");
color("SteelBlue") shell();
if (show_lid) translate([outer()[0] + 10, 0, 0]) color("LightSteelBlue") lid();
