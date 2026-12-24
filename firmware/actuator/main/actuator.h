#pragma once
#include <stdbool.h>
#include <stddef.h>
#include "motion_math.h"
#include "panel_logic.h"

/* Pins. The two ECHO lines moved to G35/G34 (input-only pins are fine for an echo) to free G23/G22 for the LCD's I2C. */
#define PIN_SERVO_DUMP 25   /* MG995, 0..180 deg */
#define PIN_SERVO_TRAY 26   /* MG996R, 360 deg continuous */
#define PIN_SERVO_LID  27
#define PIN_TRIG_FULL 19
#define PIN_ECHO_FULL 35
#define PIN_TRIG_LID  21
#define PIN_ECHO_LID  34
#define PIN_LED_OK    13    /* green LED (via 220..330 ohm): lid bin not full */
#define PIN_LED_FULL  12    /* red LED (via 220..330 ohm, cathode to GND): lid bin full / error */
#define PIN_LCD_SDA   23    /* LCD 16x2 + PCF8574 backpack */
#define PIN_LCD_SCL   22
#define PIN_HX_DT     32   /* HX711 DOUT (input) */
#define PIN_HX_SCK    33   /* HX711 PD_SCK (output) */

typedef struct {
    tn_tray_cal_t tray;
    int dump_rest, dump_target, dump_fwd_ms, dump_hold_ms, dump_rev_ms;
    int lid_rest, lid_open;
    int full_cm10, lid_cm10;   /* thresholds in 0.1 cm */
    int lid_settle_ms;         /* pause after the lid opens, before dumping */
    int lid_hold_ms;           /* automatic lid (hand over CB2): stays open at least this long, default 2500 */
    int lid_quiet_ms;          /* idle time after a job before the hand sensor may open the lid, default 800 */
    int lid_bin;               /* the bin that has the lid (1..4), default 3 */
    int scale_bin;             /* the bin with the load cell under it (1..4, 0 = none), default 2 */
    int scale_full_g;          /* bin counts as full by weight from here (g) */
    int scale_min_item_g;      /* a weight step below this is noise, not an item */
    bool lid_auto;
    int version;
} tn_calib_t;

typedef enum { ST_IDLE, ST_MOVING, ST_DUMPING, ST_LID, ST_ERROR } tn_state_t;

typedef struct {
    tn_state_t state;
    char job_id[9];
    bool job_done;
    const char *step;
    int position, cycles_since_home;
    int last_from, last_to, last_deg, last_ms;   /* last tray move: what the firmware planned and how long it ran */
    int dist_full_cm10, dist_lid_cm10;
    int fill_cm10[5];          /* last CB1 reading (index = lid_bin only), 0 = unknown */
    bool full[5];              /* bin full flags (index 1..4): only lid_bin (CB1 distance) and scale_bin (load cell) can be full */
    int weight_g10;            /* load cell reading of the scale bin, 0.1 g (valid when scale_ok) */
    int scale_raw;
    bool scale_ok, scale_stable, scale_cal;   /* scale_cal: tare/factor were stored by the user */
    bool last_item_ok;         /* last_item_g10 is valid (otherwise the item could not be weighed) */
    int last_item_g10;
    char last_item_job[9];     /* job that weighed it; empty when the last job did not weigh */
    bool lid_open;  /* commanded position, no feedback switch */
    bool bin1_full, lid_detected, needs_home, tray_lost;   /* tray_lost: position unknown, sorting blocked until Home is set */
    bool cb1_valid;            /* CB1 has produced at least one echo since boot */
    bool cb1_fault;            /* CB1 has had no echo for CB1_FAULT_MISSES readings in a row */
    tn_panel_msg_t panel;      /* what the job worker is doing, for the LCD */
} tn_snapshot_t;

/* Set from the serial console (key d): print both HC-SR04 readings every cycle. */
extern volatile bool g_log_sr04;

/* servo_drv */
void servo_init(void);
void servo_write_pulse(int ch, int us);
void servo_off(int ch);
enum { CH_DUMP = 0, CH_TRAY = 1, CH_LID = 2 };

/* actuator */
void act_start(void);
bool act_is_ready(void);   /* act_start() finished: act_snapshot() / act_calib() are safe to call */
void act_snapshot(tn_snapshot_t *out);
const tn_calib_t *act_calib(void);
void act_calib_set(const tn_calib_t *c);      /* validates + persists */
int act_calib_to_json(char *buf, size_t n);
bool act_calib_from_json(const char *json);
/* -3 = tray position unknown (needs Home). All motions run in the job worker. Return 0 and fill job_id when accepted; -1 when busy (job_id = running job); -2 bad args. */
int act_submit_sort(int bin, char job_id[9]);    /* rotate -> lid open -> dump -> lid close -> measure -> back to bin 1 */
int act_submit_rotate(int bin, char job_id[9]);
int act_submit_dump(char job_id[9]);
int act_submit_lid(bool open, char job_id[9]);
int act_submit_jog(int dir, int ms, char job_id[9]);
int act_submit_angle(int ch, int angle, char job_id[9]);
/* Scale (HX711). 0 ok, -1 a job is running, -2 sensor missing / bad value, -3 reading not stable. */
int act_scale_tare(void);
bool act_calib_saved(void);
bool act_scale_saved(void);
int act_scale_rev(void);
int act_scale_get_json(char *b, size_t n);
int act_scale_set(int32_t offset, float factor, bool cal);
int act_scale_cal(int grams);
void hx711_init(void);
bool hx711_read(int32_t *raw);   /* false when not ready or saturated */
void act_set_home(void);
void act_set_neutral(int us);
