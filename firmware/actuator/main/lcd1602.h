#pragma once
#include <stdbool.h>

/* HD44780 16x2 behind a PCF8574 I2C backpack (address 0x27, then 0x3F). Returns false when no LCD answers:
   every other call is then a harmless no-op, so a board without the screen runs exactly as before. */
bool lcd_init(int sda, int scl);
bool lcd_present(void);
void lcd_write_line(int row, const char *text16);   /* exactly 16 characters */
void lcd_backlight(bool on);
