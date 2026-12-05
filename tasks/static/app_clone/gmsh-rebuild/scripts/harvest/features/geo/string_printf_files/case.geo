
Printf("first line") > "out.txt";
Printf("second %g", 2) >> "out.txt";
Printf("third %g %g", 3, 4) >> "out.txt";
Printf("fresh") > "out2.txt";
Printf("again") > "out2.txt";
CreateDir "subdir";
Printf("in sub") > "subdir/f.txt";
