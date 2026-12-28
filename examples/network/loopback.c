/* Trusted host policy for program.c100. No external addresses, DNS or TLS. */
#define C100_PROGRAM_GRANTS (C100_NET_IPV4 | C100_NET_IPV6 | C100_NET_CLIENT | \
                             C100_NET_SERVER | C100_NET_UDP)
#include "../../runtime/network_adapter.c"
