#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "../main/scale_math.h"

int main(void) {
    assert(tn_hx_sign24(0x000001) == 1);
    assert(tn_hx_sign24(0xFFFFFF) == -1);
    assert(tn_hx_sign24(0x800000) == -8388608);
    assert(tn_hx_sign24(0x7FFFFF) == 8388607);
    assert(tn_hx_sign24(0x1FFFFFF) == -1);                     /* only 24 bits count */
    assert(tn_hx_valid(1000) && tn_hx_valid(-1000));
    assert(!tn_hx_valid(0x7FFFFF) && !tn_hx_valid(-0x800000));

    int32_t a[5] = {5, 1, 9, 3, 7};
    assert(tn_median_i32(a, 5) == 5 && a[0] == 5);             /* input untouched */
    int32_t b[4] = {10, 2, 8, 4};
    assert(tn_median_i32(b, 4) == 6);

    assert(fabsf(tn_scale_grams(430500, 500, 430.f) - 1000.f) < 0.01f);
    assert(fabsf(tn_scale_grams(500, 500, 430.f)) < 1e-6f);
    assert(tn_scale_grams(123456, 0, 0.f) == 0.f);              /* uncalibrated */
    assert(tn_scale_grams(0, 430500, 430.f) < -999.f);          /* below tare is negative, not clamped here */

    int32_t s_ok[5] = {1000, 1100, 900, 1050, 950}, s_bad[5] = {1000, 1100, 900, 5000, 950};
    assert(tn_scale_stable(s_ok, 5, 430.f, 3.f));               /* 200 counts = 0.47 g */
    assert(!tn_scale_stable(s_bad, 5, 430.f, 3.f));             /* 4100 counts = 9.5 g */
    assert(!tn_scale_stable(s_ok, 4, 430.f, 3.f));              /* too few samples */
    assert(!tn_scale_stable(s_ok, 5, 0.f, 3.f));

    assert(fabsf(tn_scale_factor(215500, 500, 500.f) - 430.f) < 1e-3f);
    assert(tn_scale_factor(215500, 500, 5.f) == 0.f);           /* mass too small */
    assert(tn_scale_factor(215500, 500, 6000.f) == 0.f);        /* mass beyond the 5 kg cell */
    assert(tn_scale_factor(900, 500, 500.f) == 0.f);            /* no signal */
    assert(tn_scale_factor(-214500, 500, 500.f) < 0.f);         /* reversed wires keep the sign, so grams still come out positive */
    assert(fabsf(tn_scale_grams(-214500, 500, tn_scale_factor(-214500, 500, 500.f)) - 500.f) < 0.01f);

    assert(fabsf(tn_item_grams(100.f, 342.f, 2.f) - 242.f) < 1e-4f);
    assert(tn_item_grams(100.f, 101.f, 2.f) == 0.f);            /* noise */
    assert(tn_item_grams(100.f, 90.f, 2.f) == 0.f);             /* weight went down: not an item */

    printf("scale_math OK\n");
    return 0;
}
