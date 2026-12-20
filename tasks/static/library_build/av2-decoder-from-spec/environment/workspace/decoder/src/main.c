#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
  if (argc == 3 && strcmp(argv[1], "--headers") == 0) {
    fprintf(stderr, "av2dec: header report not implemented yet\n");
    return 1;
  }
  if (argc == 3) {
    fprintf(stderr, "av2dec: decoding not implemented yet\n");
    return 1;
  }
  fprintf(stderr, "usage: av2dec IN OUT | av2dec --headers IN\n");
  return 2;
}
