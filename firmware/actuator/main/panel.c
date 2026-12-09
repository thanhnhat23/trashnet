#include "panel.h"
#include <stdio.h>
#include <string.h>
#include "actuator.h"
#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lcd1602.h"
#include "panel_logic.h"

static const char *TAG = "panel";
#define PANEL_PERIOD_MS 200
#define BLINK_MS 500

static volatile bool g_prov;
static char g_ap_line[17];
static volatile int64_t g_test_until_ms;

void panel_set_provisioning(const char *ap_line) {
    snprintf(g_ap_line, sizeof g_ap_line, "%s", ap_line ? ap_line : "");
    g_prov = true;
}

void panel_test(void) {
    printf("    LCD: %s | LED xanh G%d, LED do G%d\n", lcd_present() ? "co" : "KHONG tim thay (kiem tra SDA G23 / SCL G22 / 5V)", PIN_LED_OK, PIN_LED_FULL);
    g_test_until_ms = esp_timer_get_time() / 1000 + 4000;
}

static bool led_level(tn_led_t m, int64_t now_ms) { return m == LED_ON || (m == LED_BLINK && (now_ms / BLINK_MS) % 2 == 0); }

static void panel_task(void *arg) {
    gpio_config_t led = {.pin_bit_mask = (1ULL << PIN_LED_OK) | (1ULL << PIN_LED_FULL), .mode = GPIO_MODE_OUTPUT};
    gpio_config(&led);
    gpio_set_level(PIN_LED_OK, 0); gpio_set_level(PIN_LED_FULL, 0);
    lcd_init(PIN_LCD_SDA, PIN_LCD_SCL);
    char shown[2][PANEL_COLS + 1] = {"", ""};   /* what the LCD holds now: write only what changed (I2C is slow, rewriting flickers) */
    for (;;) {
        int64_t now = esp_timer_get_time() / 1000;
        panel_out_t out;
        if (now < g_test_until_ms) {
            memcpy(out.line[0], "LCD 16x2  OK    ", PANEL_COLS + 1);
            memcpy(out.line[1], "0123456789ABCDEF", PANEL_COLS + 1);
            out.green = (now / BLINK_MS) % 2 == 0 ? LED_ON : LED_OFF;
            out.red = (now / BLINK_MS) % 2 == 0 ? LED_OFF : LED_ON;
        } else {
            panel_in_t in = {.now_ms = now, .provisioning = g_prov, .booted = act_is_ready()};
            snprintf(in.ap_line, sizeof in.ap_line, "%s", g_ap_line);
            if (in.booted && !in.provisioning) {
                tn_snapshot_t s;
                act_snapshot(&s);
                in.cb1_valid = s.cb1_valid; in.cb1_fault = s.cb1_fault;
                in.tray_error = s.tray_lost || s.needs_home;
                memcpy(in.full, s.full, sizeof in.full);
                in.lid_bin = act_calib()->lid_bin;
                in.scale_ok = s.scale_ok;
                in.weight_g10 = s.weight_g10;
                in.msg = s.panel;
            }
            panel_compose(&in, &out);
        }
        for (int r = 0; r < 2; r++)
            if (strcmp(shown[r], out.line[r]) != 0) {
                lcd_write_line(r, out.line[r]);
                memcpy(shown[r], out.line[r], PANEL_COLS + 1);
            }
        gpio_set_level(PIN_LED_OK, led_level(out.green, now));
        gpio_set_level(PIN_LED_FULL, led_level(out.red, now));
        vTaskDelay(pdMS_TO_TICKS(PANEL_PERIOD_MS));
    }
}

void panel_start(void) {
    xTaskCreate(panel_task, "panel", 3072, NULL, 1, NULL);
    ESP_LOGI(TAG, "panel task started");
}
