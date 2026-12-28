/* Trusted loopback-only policy with an explicit monotonic cancellation source. */
#define C100_PROGRAM_GRANTS (C100_NET_IPV4 | C100_NET_IPV6 | C100_NET_CLIENT | \
                             C100_NET_SERVER | C100_NET_UDP | C100_NET_DEADLINE)
#include "../../runtime/network_adapter.c"
