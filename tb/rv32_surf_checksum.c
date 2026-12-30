// Sum 192 words starting at byte 64 and publish the result at byte 4.
void checksum(void) {
    const volatile unsigned *p = (const volatile unsigned *)64;
    unsigned sum = 0;
#ifdef UNROLL
    unsigned b = 0, c = 0, d = 0;
    for (unsigned i = 0; i < 192; i += 4) {
        sum += p[i];
        b += p[i + 1];
        c += p[i + 2];
        d += p[i + 3];
    }
    sum += b + c + d;
#else
    for (unsigned i = 0; i < 192; ++i)
        sum += p[i];
#endif
    *(volatile unsigned *)4 = sum;
}
