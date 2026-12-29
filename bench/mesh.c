/* C17 and C++20 serial control. Linux x86-64, little-endian binary64. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void face(const double *a, const double *b, const double *c, double *dst) {
    double ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
    double vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
    double x = uy * vz - uz * vy;
    double y = uz * vx - ux * vz;
    double z = ux * vy - uy * vx;
    double scale = fabs(x);
    if (fabs(y) > scale) scale = fabs(y);
    if (fabs(z) > scale) scale = fabs(z);
    if (scale == 0.0) {
        dst[0] = dst[1] = dst[2] = dst[3] = 0.0;
        return;
    }
    x /= scale;
    y /= scale;
    z /= scale;
    double squared = (x * x + y * y) + z * z;
    double r = 1.0;
    for (int i = 0; i < 7; ++i) r = 0.5 * (r + squared / r);
    dst[0] = x / r;
    dst[1] = y / r;
    dst[2] = z / r;
    dst[3] = (0.5 * scale) * r;
}

static int solve(const double *xyz, size_t vertices, const uint32_t *idx,
                 size_t count, double *faces, double *summary) {
    if (!vertices) return 5;
    for (size_t i = 0; i < 3 * count; ++i)
        if (idx[i] >= vertices) return 4;
    for (size_t i = 0; i < 3 * vertices; ++i)
        if (!isfinite(xyz[i]) || fabs(xyz[i]) > 1e100) return 6;

    for (size_t i = 0; i < count; ++i) {
        const uint32_t *t = idx + i * 3;
        face(xyz + 3 * t[0], xyz + 3 * t[1], xyz + 3 * t[2], faces + 4 * i);
    }
    double total = 0.0;
    for (size_t i = 0; i < count; ++i) total += faces[4 * i + 3];
    summary[0] = total;
    for (size_t i = 0; i < 3 * vertices; ++i) {
        size_t j = i % 3;
        if (i < 3 || xyz[i] < summary[1 + j]) summary[1 + j] = xyz[i];
        if (i < 3 || xyz[i] > summary[4 + j]) summary[4 + j] = xyz[i];
    }
    return 0;
}

#ifdef MESH_VIEWS
/* Same scalar counts and result slot as the C100 export. The host
   supplies initialized, aligned, non-overlapping storage. */
#ifdef __cplusplus
extern "C"
#endif
int mesh_views(const double *xyz, size_t nx, const uint32_t *idx, size_t ni,
               double *faces, size_t nf, double *summary, size_t ns, int32_t *result) {
    if (nx % 3 || ni % 3 || nf % 4 || nf / 4 != ni / 3 || ns != 7) *result = 5;
    else *result = solve(xyz, nx / 3, idx, ni / 3, faces, summary);
    return 0;
}
#else
static int same(FILE *f, const double *values, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        uint64_t word;
        if (fread(&word, sizeof word, 1, f) != 1 ||
            memcmp(values + i, &word, sizeof word)) return 0;
    }
    return 1;
}

static int check(FILE *f) {
    uint32_t header[2];
    if (fread(header, 4, 2, f) != 2) return 1;
    size_t vertices = header[0], count = header[1];
    if (vertices > 65536 || count > 65536) return 3;
    double *xyz = (double *)malloc((3 * vertices + 1) * sizeof(double));
    uint32_t *idx = (uint32_t *)malloc((3 * count + 1) * sizeof(uint32_t));
    size_t n = 4 * count;
    double *output = (double *)malloc((n + 7) * sizeof(double));
    int rc = 1;
    if (xyz && idx && output &&
        fread(xyz, 8, 3 * vertices, f) == 3 * vertices &&
        fread(idx, 4, 3 * count, f) == 3 * count) {
        const uint64_t poison = UINT64_C(0x7ff8000000000001);
        for (size_t i = 0; i < n + 7; ++i) memcpy(output + i, &poison, 8);
        rc = solve(xyz, vertices, idx, count, output, output + n);
        if (rc != 0) {
            for (size_t i = 0; i < n + 7; ++i)
                if (memcmp(output + i, &poison, 8)) rc = 9;
        } else if (!same(f, output, n)) rc = 7;
        else if (!same(f, output + n, 7)) rc = 8;
        else if (fgetc(f) != EOF || ferror(f)) rc = 1;
    }
    free(output);
    free(idx);
    free(xyz);
    return rc;
}

int main(int argc, char **argv) {
    if (argc != 3 || strcmp(argv[1], "--input-file")) return 1;
    FILE *f = fopen(argv[2], "rb");
    if (!f) return 1;
    int rc = check(f);
    return fclose(f) ? 1 : rc;
}
#endif
