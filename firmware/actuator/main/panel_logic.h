#pragma once
/* Pure logic of the front panel (16x2 LCD + green/red LED): no ESP-IDF, unit-tested on the PC. */
#include <stdbool.h>
#include <stdint.h>

#define PANEL_COLS 16
#define PANEL_HOLD_DONE_MS 5000   /* "Xong!" stays this long after a sort job */

typedef enum { PM_NONE, PM_SORT, PM_LID, PM_MANUAL } tn_panel_mode_t;
typedef enum { LED_OFF, LED_ON, LED_BLINK } tn_led_t;

/* What the job worker last did, written under g_lock and shown on the panel. */
typedef struct {
    int mode;            /* tn_panel_mode_t */
    int bin;             /* PM_SORT: target bin 1..4 */
    bool weighed;        /* PM_SORT: weight_g10 is the item that was just weighed */
    int weight_g10;
    char text[17];       /* PM_MANUAL: line 2 */
    int64_t done_ms;     /* 0 while running, else uptime (ms) when the job ended */
} tn_panel_msg_t;

typedef struct {
    bool booted;                 /* act_start() finished: the fields below are real */
    bool provisioning;           /* no Wi-Fi credentials: only the setup network runs */
    char ap_line[17];            /* provisioning: line 2 (how to find the setup network) */
    int64_t now_ms;
    bool cb1_valid, cb1_fault;   /* CB1 has measured at least once / has had no echo for a long time */
    bool tray_error;             /* tray_lost or needs_home */
    bool full[5];                /* index 1..4 */
    int lid_bin;
    bool scale_ok;               /* live HX711 weight is valid */
    int weight_g10;              /* live load cell reading in 0.1 g */
    tn_panel_msg_t msg;
} panel_in_t;

typedef struct {
    char line[2][PANEL_COLS + 1];   /* exactly 16 characters each (space padded) */
    tn_led_t green, red;
} panel_out_t;

void panel_compose(const panel_in_t *in, panel_out_t *out);
