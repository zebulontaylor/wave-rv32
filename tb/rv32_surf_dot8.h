#ifndef RV32_SURF_DOT8_H
#define RV32_SURF_DOT8_H

// Read whole words because this core supports LW. The low nibble of
// lanes[i] occupies bits 4*i through 4*i+3.
static inline unsigned rv32_pack_u4(const volatile unsigned lanes[8]) {
    unsigned word = 0;
    for (unsigned i = 0; i < 8; i++)
        word |= (lanes[i] & 15u) << (4 * i);
    return word;
}

// Requires rv32_surf_dot8. The unsigned sum of eight products is at most 1800.
static inline unsigned rv32_dot8u(unsigned a, unsigned b) {
    unsigned sum;
    __asm__(".insn r 0x0b, 0, 0, %0, %1, %2" : "=r"(sum) : "r"(a), "r"(b));
    return sum;
}

#endif
