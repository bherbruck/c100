/* The checked application sees only bytes. This optional bridge requires
 * a freestanding C100 object exporting c100_transform. */
#include "core.h"
#include "network.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>

int c100_net_filter(const uint8_t *input, size_t size, uint8_t *reply,
                    size_t capacity, size_t *length, int *trap) {
    if ((!input && size) || !capacity || !reply || !length || !trap) return EINVAL;
    if (capacity>C100_NET_BYTES || size>C100_NET_BYTES) return E2BIG;
    /* One cell per byte of each slice plus bounded frame storage.
     * Stage output separately until both trap and application result pass. */
    size_t cells=size+capacity+65536;
    uint64_t *scratch=malloc(cells*sizeof *scratch);
    uint8_t *buffer=calloc(capacity,1);
    if (!scratch || !buffer) { free(scratch); free(buffer); return ENOMEM; }
    int32_t n=0;
    *trap=c100_transform(scratch,cells,input,size,buffer,capacity,&n);
    int err=*trap ? EFAULT : n<0 ? EBADMSG : (size_t)n>capacity ? EOVERFLOW : 0;
    if (!err) {
        memcpy(reply,buffer,(size_t)n);
        *length=(size_t)n;
    }
    free(buffer);
    free(scratch);
    return err;
}
