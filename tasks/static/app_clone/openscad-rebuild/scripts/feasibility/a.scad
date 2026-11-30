function f(n) = n <= 1 ? 1 : n * f(n-1);
v = [for (i=[0:5]) if (i%2==0) [i, f(i), sin(i*30)]];
echo(v=v, s=str("x", 1/3), l=len(v), m=max([3,7,1]), n=norm([3,4]), pi=PI);
echo(search("a","banana"), lookup(2.5,[[1,10],[3,30]]), concat([1],[2,3]), chr(65), ord("A"), is_undef(q));
echo(1/0, -1/0, 0/0, [1,2]+[3,4], [[1,2],[3,4]]*[1,1], undefvar);
assert(true);
difference(){ cube(10, center=true); sphere(r=6.5, $fn=48); }
translate([20,0,0]) linear_extrude(height=5, twist=45, slices=8) square(4, center=true);
translate([0,20,0]) rotate_extrude($fn=32) translate([5,0]) circle(1.5, $fn=16);
translate([20,20,0]) hull(){ cube(2); translate([4,4,4]) sphere(1, $fn=12);}
translate([-20,0,0]) minkowski(){ cube(3); sphere(0.5,$fn=8);}
translate([-20,20,0]) linear_extrude(1) text("Hi", size=5);
