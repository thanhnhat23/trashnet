#pragma once
/* Pure maths for the HX711 load cell (no ESP-IDF): host-testable. */
#include <stdbool.h>
#include <stdint.h>

#define TN_HX_MAX_RAW 0x7FFFFF   /* +/- full scale of the 24-bit ADC: a reading here means the input is saturated or the chip is not there */

int32_t tn_hx_sign24(uint32_t v);                                    /* 24-bit two's complement -> int32 */
bool tn_hx_valid(int32_t raw);                                       /* false when saturated */
int32_t tn_median_i32(const int32_t *v, int n);                      /* n >= 1, v is not modified */
float tn_scale_grams(int32_t raw, int32_t offset, float factor);     /* (raw - offset) / counts-per-gram; 0 when factor == 0 */
/* True when the n newest raw samples spread by at most tol_g grams (needs n >= 5 and factor != 0). */
bool tn_scale_stable(const int32_t *raw, int n, float factor, float tol_g);
/* Counts per gram from a known mass; 0 when the input is not usable (mass out of 10..5000 g, or too small a signal). */
float tn_scale_factor(int32_t raw_loaded, int32_t offset, float grams);
/* Weight difference of one item; negative or below min_g counts as 0. */
float tn_item_grams(float before_g, float after_g, float min_g);
