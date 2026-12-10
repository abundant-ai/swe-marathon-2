// GPU state digest (see digest.h). Build: nvcc -O3 -shared -Xcompiler -fPIC digest.cu -o libdigest.so
#include <cuda_runtime.h>
#include "digest.h"

__global__ void dg_chunks_kernel(const uint8_t* p, size_t nbytes, size_t nchunks, uint8_t* out) {
    size_t i = (size_t)blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= nchunks) return;
    size_t off = i * DG_CHUNK;
    size_t n = nbytes - off < DG_CHUNK ? nbytes - off : DG_CHUNK;
    dg_sha256(p + off, nbytes == 0 ? 0 : n, out + 32 * i);
}

// Digest of nbytes of device memory at p, on `stream` (0 = legacy default); out is host memory.
// Synchronises the stream. Returns 0 on success, else a cudaError_t.
extern "C" int rl_digest_device(const void* p, size_t nbytes, unsigned char* out, cudaStream_t stream) {
    size_t nc = dg_num_chunks(nbytes);
    uint8_t* d = NULL;
    cudaError_t e = cudaMallocAsync((void**)&d, nc * 32, stream);
    if (e != cudaSuccess) return (int)e;
    dg_chunks_kernel<<<(unsigned)((nc + 127) / 128), 128, 0, stream>>>((const uint8_t*)p, nbytes, nc, d);
    uint8_t* h = (uint8_t*)malloc(nc * 32);
    e = cudaMemcpyAsync(h, d, nc * 32, cudaMemcpyDeviceToHost, stream);
    if (e == cudaSuccess) e = cudaStreamSynchronize(stream);
    cudaFreeAsync(d, stream);
    if (e == cudaSuccess) dg_finish(h, nc, nbytes, out);
    free(h);
    return (int)e;
}

// The same digest of host memory.
extern "C" void rl_digest_host(const void* p, size_t nbytes, unsigned char* out) {
    size_t nc = dg_num_chunks(nbytes);
    uint8_t* h = (uint8_t*)malloc(nc * 32);
    for (size_t i = 0; i < nc; i++) {
        size_t off = i * DG_CHUNK;
        size_t n = nbytes - off < DG_CHUNK ? nbytes - off : DG_CHUNK;
        dg_sha256((const uint8_t*)p + off, nbytes == 0 ? 0 : n, h + 32 * i);
    }
    dg_finish(h, nc, nbytes, out);
    free(h);
}
