#include "lcd1602.h"
#include "driver/i2c_master.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "lcd";
/* PCF8574 pins: P0 RS, P1 RW, P2 EN, P3 backlight, P4..P7 = D4..D7. */
#define LCD_RS 0x01
#define LCD_EN 0x04
#define LCD_BL 0x08
#define I2C_TIMEOUT_MS 50

static i2c_master_bus_handle_t g_bus;
static i2c_master_dev_handle_t g_dev;
static bool g_present;
static uint8_t g_bl = LCD_BL;

/* One byte = two nibbles; each nibble is latched by an EN pulse. All bytes go out in one I2C transaction. */
static esp_err_t send_byte(uint8_t v, uint8_t rs) {
    uint8_t hi = (uint8_t)((v & 0xF0) | g_bl | rs), lo = (uint8_t)(((v << 4) & 0xF0) | g_bl | rs);
    uint8_t buf[6] = {hi, (uint8_t)(hi | LCD_EN), hi, lo, (uint8_t)(lo | LCD_EN), lo};
    esp_err_t err = i2c_master_transmit(g_dev, buf, sizeof buf, I2C_TIMEOUT_MS);
    esp_rom_delay_us(50);
    return err;
}

static void send_nibble(uint8_t nib) {   /* only used by the init sequence (8-bit mode: the low nibble is not sent yet) */
    uint8_t d = (uint8_t)((nib << 4) | g_bl);
    uint8_t buf[3] = {d, (uint8_t)(d | LCD_EN), d};
    i2c_master_transmit(g_dev, buf, sizeof buf, I2C_TIMEOUT_MS);
}

static esp_err_t cmd(uint8_t c) { return send_byte(c, 0); }

static void lcd_sync_4bit(void) {
    vTaskDelay(pdMS_TO_TICKS(100));   /* HD44780 power-up, then the "switch to 4 bit" dance from the datasheet */
    send_nibble(0x3); vTaskDelay(pdMS_TO_TICKS(5));
    send_nibble(0x3); vTaskDelay(pdMS_TO_TICKS(2));
    send_nibble(0x3); vTaskDelay(pdMS_TO_TICKS(2));
    send_nibble(0x2); vTaskDelay(pdMS_TO_TICKS(2));
    cmd(0x28);                        /* 4 bit, 2 lines, 5x8 font */
    cmd(0x08);                        /* display off */
    cmd(0x01); vTaskDelay(pdMS_TO_TICKS(3));   /* clear */
    cmd(0x06);                        /* entry mode: move right */
    cmd(0x0C);                        /* display on, no cursor */
}

bool lcd_present(void) { return g_present; }

bool lcd_init(int sda, int scl) {
    i2c_master_bus_config_t bc = {
        .i2c_port = I2C_NUM_0, .sda_io_num = sda, .scl_io_num = scl, .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7, .flags.enable_internal_pullup = true,
    };
    if (i2c_new_master_bus(&bc, &g_bus) != ESP_OK) return false;
    uint16_t addr = 0;
    if (i2c_master_probe(g_bus, 0x27, I2C_TIMEOUT_MS) == ESP_OK) addr = 0x27;
    else if (i2c_master_probe(g_bus, 0x3F, I2C_TIMEOUT_MS) == ESP_OK) addr = 0x3F;
    i2c_device_config_t dc = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = addr, .scl_speed_hz = 50000};
    if (!addr || i2c_master_bus_add_device(g_bus, &dc, &g_dev) != ESP_OK) {
        i2c_del_master_bus(g_bus);   /* no LCD: give the pins back */
        g_bus = NULL;
        ESP_LOGW(TAG, "no LCD on I2C (SDA %d, SCL %d): panel runs without it", sda, scl);
        return false;
    }
    lcd_sync_4bit();
    g_present = true;
    ESP_LOGI(TAG, "LCD 16x2 at 0x%02X (SDA %d, SCL %d)", addr, sda, scl);
    return true;
}

void lcd_write_line(int row, const char *t) {
    if (!g_present) return;
    if (cmd((uint8_t)(0x80 | (row ? 0x40 : 0x00))) != ESP_OK) {
        lcd_sync_4bit();
        cmd((uint8_t)(0x80 | (row ? 0x40 : 0x00)));
    }
    for (int i = 0; i < 16; i++) {
        uint8_t ch = (uint8_t)(t[i] ? t[i] : ' ');
        if (ch < 0x20 || ch > 0x7E) ch = ' ';
        send_byte(ch, LCD_RS);
    }
}

void lcd_backlight(bool on) {
    if (!g_present) return;
    g_bl = on ? LCD_BL : 0;
    uint8_t b = g_bl;
    i2c_master_transmit(g_dev, &b, 1, I2C_TIMEOUT_MS);
}
