// Same scalar algorithm and unaliased caller buffers for C17 and C++20.
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#ifdef __cplusplus
extern "C"
#endif
int geometry(const double *src, size_t length, double *dst, size_t count) {
    if (length < 15 || length % 3 || count != length - 6) return 1;
    size_t n = length - 12;
    for (size_t i = 0; i < n; i += 3) {
        double x = src[i+12], y = src[i+13], z = src[i+14];
        for (size_t axis = 0; axis < 3; ++axis) {
            size_t j = 4 * axis;
            double v = ((src[j]*x + src[j+1]*y) + src[j+2]*z) + src[j+3];
            if (v != v) {
                uint64_t canonical = UINT64_C(0x7ff8000000000000);
                memcpy(&v, &canonical, sizeof v);
            }
            dst[i+axis] = v;
            if (!i || v != v || v < dst[n+axis]) dst[n+axis] = v;
            if (!i || v != v || v > dst[n+3+axis]) dst[n+3+axis] = v;
        }
    }
    return 0;
}
