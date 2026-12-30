#include "rv32_surf_dot8.h"

#ifdef SCALAR
// RV32I has no multiply instruction. Accumulate the four shifted partials.
static unsigned scalar_dot(unsigned a, unsigned b) {
    unsigned result = 0;
    for (unsigned i = 0; i < 8; i++) {
        unsigned x = a & 15u;
        result += (0u - (b & 1u)) & x;
        result += (0u - ((b >> 1) & 1u)) & (x << 1);
        result += (0u - ((b >> 2) & 1u)) & (x << 2);
        result += (0u - ((b >> 3) & 1u)) & (x << 3);
        a >>= 4;
        b >>= 4;
    }
    return result;
}
#endif

void dot_kernel(void) {
    const volatile unsigned *a = (const volatile unsigned *)64;
    const volatile unsigned *b = (const volatile unsigned *)512;
    unsigned total = 0;
    for (unsigned i = 0; i < 96; i++) {
        unsigned x = a[i];
        unsigned y = b[i];
#ifdef SCALAR
        total += scalar_dot(x, y);
#else
        total += rv32_dot8u(x, y);
#endif
    }
    *(volatile unsigned *)4 = total;
}
