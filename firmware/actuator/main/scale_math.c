#include "scale_math.h"
#include <stdlib.h>

int32_t tn_hx_sign24(uint32_t v) {
    v &= 0xFFFFFFu;
    return (v & 0x800000u) ? (int32_t)(v | 0xFF000000u) : (int32_t)v;
}

bool tn_hx_valid(int32_t raw) { return raw < TN_HX_MAX_RAW && raw > -TN_HX_MAX_RAW - 1; }

static int cmp_i32(const void *a, const void *b) {
    int32_t x = *(const int32_t *)a, y = *(const int32_t *)b;
    return (x > y) - (x < y);
}

int32_t tn_median_i32(const int32_t *v, int n) {
    int32_t t[32];
    if (n < 1) return 0;
    if (n > 32) n = 32;
    for (int i = 0; i < n; i++) t[i] = v[i];
    qsort(t, (size_t)n, sizeof t[0], cmp_i32);
    return (n & 1) ? t[n / 2] : (int32_t)(((int64_t)t[n / 2 - 1] + t[n / 2]) / 2);
}

float tn_scale_grams(int32_t raw, int32_t offset, float factor) {
    return factor != 0.f ? (float)((int64_t)raw - offset) / factor : 0.f;   /* negative factor = A+/A- wired the other way round */
}

bool tn_scale_stable(const int32_t *raw, int n, float factor, float tol_g) {
    if (n < 5 || factor == 0.f) return false;
    int32_t lo = raw[0], hi = raw[0];
    for (int i = 1; i < n; i++) { if (raw[i] < lo) lo = raw[i]; if (raw[i] > hi) hi = raw[i]; }
    return (float)((int64_t)hi - lo) / (factor < 0.f ? -factor : factor) <= tol_g;
}

float tn_scale_factor(int32_t raw_loaded, int32_t offset, float grams) {
    if (grams < 10.f || grams > 5000.f) return 0.f;
    int64_t d = (int64_t)raw_loaded - offset;
    if (d < 0) d = -d;
    if (d < 1000) return 0.f;        /* under 1000 counts there is no real signal (sensor not loaded or not connected) */
    return (float)((int64_t)raw_loaded - offset) / grams;   /* negative when A+/A- are swapped: grams still come out positive */
}

float tn_item_grams(float before_g, float after_g, float min_g) {
    float d = after_g - before_g;
    return d < min_g ? 0.f : d;
}
