// Gold Gmsh API server. Runs the gold library in its own (setgid, non-dumpable) process and
// executes C API calls sent by gmsh_gold_rpc.py, so the agent can use the stock gmsh.py
// against the gold without the gold library ever being loaded into the agent's process.
//
//   gmsh-api-server REQ_FD RESP_FD
//
// Linked with the gold's own object files (no libgmsh.so to read). Gmsh's terminal output goes
// to the inherited stdout/stderr; the protocol uses the two pipe descriptors only.
//
// Request : u32 function id (0xffffffff = chdir), then the input arguments in C order.
// Reply   : u8 0, i32 ierr, [return value], outputs in C order.
// Callback: u8 1, i32 dim, i32 tag, f64 x, y, z, lc; the client answers with one f64.
// Scalars are native little-endian; strings and vectors are u64 count + raw data.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>
#include <unistd.h>
extern "C" {
#include "gmshc.h"
}

static FILE *in_, *out_;

static void die(int code) { fflush(stdout); fflush(stderr); _exit(code); }
static void rd_raw(void *p, size_t n)
{
  if(n && fread(p, 1, n, in_) != n) die(0);  // client gone: stop quietly
}
static void wr_raw(const void *p, size_t n)
{
  if(n && fwrite(p, 1, n, out_) != n) die(0);
}
template <class T> static T rd() { T v; rd_raw(&v, sizeof v); return v; }
template <class T> static void wr(T v) { wr_raw(&v, sizeof v); }
static std::string rd_str()
{
  uint64_t n = rd<uint64_t>(); std::string s(n, '\0'); rd_raw(&s[0], n); return s;
}
static void wr_str(const char *s)
{
  uint64_t n = s ? strlen(s) : 0; wr(n); wr_raw(s, n);
}
template <class T> static std::vector<T> rd_vec()
{
  uint64_t n = rd<uint64_t>(); std::vector<T> v(n); rd_raw(v.data(), n * sizeof(T)); return v;
}
template <class T> static std::vector<std::vector<T>> rd_vv()
{
  uint64_t n = rd<uint64_t>(); std::vector<std::vector<T>> v(n);
  for(auto &x : v) x = rd_vec<T>();
  return v;
}
static std::vector<std::string> rd_vstr()
{
  uint64_t n = rd<uint64_t>(); std::vector<std::string> v(n);
  for(auto &x : v) x = rd_str();
  return v;
}
static std::vector<const char *> cstrs(const std::vector<std::string> &v)
{
  std::vector<const char *> p;
  for(auto &x : v) p.push_back(x.c_str());
  return p;
}
template <class T> static void wr_arr(const T *p, size_t n)
{
  wr<uint64_t>(n); wr_raw(p, n * sizeof(T));
}
static void begin_reply() { wr<uint8_t>(0); }
static void end_reply()
{
  fflush(stdout); fflush(stderr);  // keep Gmsh's messages ahead of the reply
  if(fflush(out_)) die(0);
}

static double size_callback(int dim, int tag, double x, double y, double z, double lc, void *)
{
  static std::mutex m;  // meshing threads may call back concurrently; the client is serial
  std::lock_guard<std::mutex> lock(m);
  wr<uint8_t>(1); wr<int>(dim); wr<int>(tag); wr(x); wr(y); wr(z); wr(lc);
  if(fflush(out_)) die(0);
  return rd<double>();
}

int main(int argc, char **argv)
{
  if(argc != 3) {
    fprintf(stderr, "usage: gmsh-api-server REQ_FD RESP_FD (started by gmsh_gold_rpc.py)\n");
    return 2;
  }
  in_ = fdopen(atoi(argv[1]), "rb");
  out_ = fdopen(atoi(argv[2]), "wb");
  if(!in_ || !out_) return 2;
  while(true) {
    uint32_t id;
    if(fread(&id, 1, 4, in_) != 4) break;
    if(id == 0xffffffffu) {
      std::string d = rd_str();
      int r = chdir(d.c_str());
      begin_reply(); wr<int>(r); end_reply();
      continue;
    }
    switch(id) {
#include "dispatch.inc"
    default:
      fprintf(stderr, "gmsh-api-server: unknown function id %u\n", id);
      die(3);
    }
  }
  die(0);
}
