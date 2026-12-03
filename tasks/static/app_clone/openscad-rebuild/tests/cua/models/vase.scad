// A twisted vase: a profile from functions, revolved, and a twisted extruded variant.
height = 120; // [40:5:250]
base_r = 30;
waist = 0.6; // [0.3:0.05:1]
lip = 1.15;
wall = 2;
twist = 90; // [0:15:360]
lobes = 7; // [3:12]
$fa = 4; $fs = 0.8;

function r_at(z) = base_r * (1 - (1 - waist) * sin(180 * z / height)) * (z > 0.9 * height ? lip : 1);
profile = concat([[0, 0]], [for (z = [0:height / 40:height]) [r_at(z), z]],
                 [for (z = [height:-height / 40:wall]) [r_at(z) - wall, z]], [[0, wall]]);

module revolved() rotate_extrude() polygon(profile);
module twisted() linear_extrude(height = height * 0.8, twist = twist, slices = 60, scale = 0.7)
  offset(r = 2) polygon([for (i = [0:lobes * 8 - 1]) let (a = i * 360 / (lobes * 8), r = base_r * (0.85 + 0.15 * cos(lobes * a))) [r * cos(a), r * sin(a)]]);

color("CadetBlue", 0.8) revolved();
translate([2.6 * base_r, 0, 0]) color("Coral") difference() {
  twisted();
  translate([0, 0, wall]) scale([0.9, 0.9, 1.01]) twisted();
}
echo(profile_points = len(profile), top_radius = r_at(height));
