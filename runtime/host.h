#ifndef C100_HOST_API_H
#define C100_HOST_API_H

/* Single source for the bootstrap host profile. The signed i32 parameters
 * and results are copied by value. Only the host sees process arguments. */
typedef char c100_host_requires_32_bit_int[sizeof(int) == 4 ? 1 : -1];
void c100_host_init(int argc, char **argv);

#define C100_HOST_SERVICES(X)               \
    X(io_mode,   0, (void))                 \
    X(io_host,   0, (void))                 \
    X(io_load,   2, (int, int))             \
    X(io_lock,   3, (int, int, int))        \
    X(io_export, 2, (int, int))             \
    X(io_async,  2, (int, int))             \
    X(io_read,   1, (int))                  \
    X(io_get,    2, (int, int))             \
    X(io_set,    3, (int, int, int))        \
    X(io_write,  1, (int))                  \
    X(io_number, 1, (int))                  \
    X(io_error,  3, (int, int, int))        \
    X(io_finish, 0, (void))

/* Separate, explicit adapter for the build coordinator. */
#define C100_BUILD_SERVICES(X)                 \
    X(io_build_stage,    2, (int, int))         \
    X(io_compare_stages, 2, (int, int))         \
    X(io_verify_all,     0, (void))             \
    X(io_verify_stage,   2, (int, int))         \
    X(io_publish_stage,  1, (int))

/* Only bounded byte and scratch storage for tools/gzip.c100. */
#define C100_GZIP_SERVICES(X)                  \
    X(io_mode,   0, (void))                 \
    X(io_read,   1, (int))                  \
    X(io_get,    2, (int, int))             \
    X(io_set,    3, (int, int, int))        \
    X(io_write,  1, (int))                  \
    X(io_finish, 0, (void))

#define C100_HOST_DECL(name, arity, args) int name args;
C100_HOST_SERVICES(C100_HOST_DECL)
C100_BUILD_SERVICES(C100_HOST_DECL)
/* Gzip services are a strict subset of the declared host signatures. */
#undef C100_HOST_DECL

#endif
