// A small project over three files: the error and the warnings come from the included ones.
include <params.scad>
use <parts.scad>

echo(str("Building ", count, " brackets"));
for (i = [0:count - 1]) translate([i * (bracket_len + 5), 0, 0]) bracket(bracket_len, hole_count);
spacer(h = spacer_h);
