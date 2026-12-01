View "v" {
SP(0,0,0){1}; SP(1,0,0){2}; ST(0,0,0,1,0,0,0,1,0){1,2,3};
};
View "w" {
SP(0,0,0){1}; SP(1,0,0){2}; ST(0,0,0,1,0,0,0,1,0){1,2,3};
};

View[0].ColorTable = {Red, Green, Blue};
View[1].ColorTable = View[0].ColorTable;
View[1].ColorTable = View[7].ColorTable;
