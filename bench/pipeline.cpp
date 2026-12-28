// Compile the exact same source as C++17. Keep the public symbol names
// unchanged so the C and C++ builds use the same unmodified drivers.
#ifdef ORIGINAL
extern "C" {
#include "kernels.c"
}
#else
#include "combined.c"
#endif
