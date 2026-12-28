/* The no-argument path times process startup and exit without invoking a
 * transform. The other path verifies that an edited object really changed. */
#include <stddef.h>
#include <stdint.h>
#ifdef ORIGINAL
# define TAG 0
# define CALL reference
# define CELLS 262144
#else
# define TAG 1
# define CALL run
# define CELLS 1000000
#endif
#ifdef C100
static uint64_t scratch[CELLS];
extern int c100_transform(uint64_t *, size_t, const uint8_t *, size_t,
                          uint8_t *, size_t, int32_t *);
#else
extern int CALL(const uint8_t *, size_t, uint8_t *, size_t);
#endif

int main(int argc, char **argv) {
    if (argc == 1) return 0;
    uint8_t input[] = {TAG, 28}, guard = 127;
    int32_t result = -1;
#ifdef C100
    if (c100_transform(scratch, CELLS, input, 2, &guard, 0, &result)) return 2;
#else
    result = CALL(input, 2, &guard, 0);
#endif
    int expected = argv[1][0] == '3' ? 514229 : 317811;
    return result != expected || input[0] != TAG || input[1] != 28 || guard != 127;
}
