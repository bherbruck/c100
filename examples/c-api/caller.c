#include "c100.h"
#include <inttypes.h>
#include <stdio.h>

int main(void) {
    int32_t sum;
    int status = c100_numbers_add(40, 2, &sum);
    if (status) return 1;
    printf("sum = %" PRId32 "\n", sum);

    uint64_t quotient = 99;
    status = c100_numbers_divide(84, 0, &quotient);
    if (status != 4 || quotient != 99) return 1;
    printf("caught T%04d\n", status);

    status = c100_numbers_divide(84, 2, &quotient);
    if (status) return 1;
    printf("quotient = %" PRIu64 "\n", quotient);
    return 0;
}
