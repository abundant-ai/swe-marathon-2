// Involute spur gear pair, generated with functions and list comprehensions.
teeth = 24; // [8:1:80]
teeth2 = 12; // [8:1:80]
module_size = 2; // [0.5:0.25:5]
pressure_angle = 20; // [14.5, 20, 25]
thickness = 6;
bore = 5;
key_width = 2;

function involute(rb, t) = rb * [cos(t * 180 / PI) + t * sin(t * 180 / PI), sin(t * 180 / PI) - t * cos(t * 180 / PI)];
function rot2(p, a) = [p[0] * cos(a) - p[1] * sin(a), p[0] * sin(a) + p[1] * cos(a)];
function tooth_profile(z, m, pa, steps = 8) =
  let (rp = z * m / 2, rb = rp * cos(pa), ra = rp + m, tmax = sqrt(pow(ra / rb, 2) - 1),
       half = 90 / z + (tan(pa) - pa * PI / 180) * 180 / PI,
       flank = [for (i = [0:steps]) involute(rb, tmax * i / steps)])
  concat([for (p = flank) rot2(p, -half)], [for (i = [steps:-1:0]) rot2([flank[i][0], -flank[i][1]], half)]);
function gear_points(z, m, pa) = [for (k = [0:z - 1]) each [for (p = tooth_profile(z, m, pa)) rot2(p, k * 360 / z)]];

module gear(z) {
  difference() {
    linear_extrude(thickness) union() {
      circle(r = z * module_size / 2 - 1.25 * module_size, $fn = z * 4);
      polygon(gear_points(z, module_size, pressure_angle));
    }
    translate([0, 0, -1]) cylinder(h = thickness + 2, r = bore / 2, $fn = 32);
    translate([bore / 2 - 0.5, -key_width / 2, -1]) cube([1.5, key_width, thickness + 2]);
  }
}

centre = (teeth + teeth2) * module_size / 2;
echo(pitch_diameters = [teeth * module_size, teeth2 * module_size], centre_distance = centre, ratio = teeth / teeth2);
color("Goldenrod") gear(teeth);
color("Peru") translate([centre, 0, 0]) rotate(180 / teeth2) gear(teeth2);
