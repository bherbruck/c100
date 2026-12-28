#ifndef C100_HOST_API_H
#define C100_HOST_API_H

/* Single source for the bootstrap host profile. The signed i32 parameters
 * and results are copied by value. Only the host sees process arguments. */
typedef char c100_host_requires_32_bit_int[sizeof(int) == 4 ? 1 : -1];
void c100_host_init(int argc, char **argv);

#define C100_HOST_SERVICES(X)               \
    X(io_mode,   0, (void))                 \
    X(io_host,   0, (void))                 \
    X(io_read,   1, (int))                  \
    X(io_get,    2, (int, int))             \
    X(io_set,    3, (int, int, int))        \
    X(io_write,  1, (int))                  \
    X(io_number, 1, (int))                  \
    X(io_error,  3, (int, int, int))        \
    X(io_finish, 0, (void))

#define C100_HOST_DECL(name, arity, args) int name args;
C100_HOST_SERVICES(C100_HOST_DECL)
#undef C100_HOST_DECL

#endif
