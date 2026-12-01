
lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {2, 0, 0, lc}; Point(3) = {2, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Translate {3, 0, 0} { Duplicata { Surface{1}; } }
Translate {6, 0, 0} { Duplicata { Surface{1}; } }
Translate {9, 0, 0} { Duplicata { Surface{1}; } }
Transfinite Curve {1, 3} = 10 Using Progression 1.2;
Transfinite Curve {2, 4} = 5 Using Bump 0.3;
Transfinite Curve {-3} = 10 Using Progression 1.2;
Transfinite Curve {6, 8} = 8 Using Beta 1.1;
Transfinite Curve {7, 9} = 4;
Transfinite Curve {:} = 6 Using Bump 2;
Transfinite Curve {1} = 10 Using Foo 1;
Transfinite Surface {1} = {1, 2, 3, 4} Left;
Transfinite Surface {5} Right;
Transfinite Surface {10} Alternate;
Transfinite Surface {15} AlternateLeft;
Transfinite Surface {15} AlternateRight;
Transfinite Surface {1} Weird;
Transfinite Surface {1} = {1, 2};
Transfinite Surface {99};
