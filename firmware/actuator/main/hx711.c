/* HX711 24-bit ADC, channel A, gain 128. Bit-banged: no external library. */
#include "actuator.h"
#include "driver/gpio.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "scale_math.h"

static portMUX_TYPE g_mux = portMUX_INITIALIZER_UNLOCKED;

void hx711_init(void) {
    gpio_config_t out = {.pin_bit_mask = 1ULL << PIN_HX_SCK, .mode = GPIO_MODE_OUTPUT};
    gpio_config_t in = {.pin_bit_mask = 1ULL << PIN_HX_DT, .mode = GPIO_MODE_INPUT};
    gpio_config(&out); gpio_config(&in);
    gpio_set_level(PIN_HX_SCK, 0);   /* SCK high for > 60 us powers the chip down: keep it low */
}

/* One conversion. false = not ready within 200 ms (chip missing / wires off) or the input is saturated. */
bool hx711_read(int32_t *out) {
    int64_t t0 = esp_timer_get_time();
    while (gpio_get_level(PIN_HX_DT)) {          /* DT goes low when a result is ready */
        if (esp_timer_get_time() - t0 > 200000) return false;
        vTaskDelay(1);
    }
    uint32_t v = 0;
    portENTER_CRITICAL(&g_mux);                  /* the 25 clocks take ~100 us: never let an interrupt stretch SCK past 60 us */
    for (int i = 0; i < 24; i++) {
        gpio_set_level(PIN_HX_SCK, 1); esp_rom_delay_us(1);
        v = (v << 1) | (uint32_t)gpio_get_level(PIN_HX_DT);
        gpio_set_level(PIN_HX_SCK, 0); esp_rom_delay_us(1);
    }
    gpio_set_level(PIN_HX_SCK, 1); esp_rom_delay_us(1);   /* 25th pulse selects channel A, gain 128 for the next conversion */
    gpio_set_level(PIN_HX_SCK, 0);
    portEXIT_CRITICAL(&g_mux);
    int32_t raw = tn_hx_sign24(v);
    if (!tn_hx_valid(raw)) return false;
    *out = raw;
    return true;
}
