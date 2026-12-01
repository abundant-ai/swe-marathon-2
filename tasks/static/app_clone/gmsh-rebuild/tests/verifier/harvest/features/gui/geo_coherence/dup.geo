// duplicate points and curves that Coherence merges
lc = 0.2;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 0, 0, lc}; Point(4) = {1, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {3, 4}; Line(3) = {4, 1};
