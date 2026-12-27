#include "actuator.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "cJSON.h"
#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "scale_math.h"
#include "tn_common.h"

static const char *TAG = "act";
#define HOME_EVERY_CYCLES 20
#define HYST_RELEASE_CM10 15   /* CB2 (hand): release 1.5 cm above the trigger distance */
#define SENSE_SETTLE_MS 300    /* after a job: the lid servo and the rubbish need this long before an echo can be trusted */
#define CB2_GAP_MS 20          /* pause between two CB2 rounds (a round of 3 echoes already takes ~90 ms) */
enum { K_SORT, K_ROTATE, K_DUMP, K_LID, K_JOG, K_ANGLE, K_AUTO_LID };

static tn_calib_t g_cal = {
    .tray = {.neutral_us = 1500, .delta_us = 200, .t90_fwd_ms = 1100, .t90_rev_ms = 1100, .t180_fwd_ms = 2200, .t180_rev_ms = 2150,
             .ramp_ms = 0, .brake_ms = 0, .brake_us = 0, .bin4_dir = 1, .trim_ms = {0, 0, 0, 0}},
    .dump_rest = 0, .dump_target = 50, .dump_fwd_ms = 600, .dump_hold_ms = 1500, .dump_rev_ms = 600,
    .lid_rest = 0, .lid_open = 90, .full_cm10 = 30, .lid_cm10 = 30, .lid_settle_ms = 400, .lid_auto = true, .version = 1,
    .lid_bin = 3, .scale_bin = 2, .scale_full_g = 4000, .scale_min_item_g = 2,
    .lid_hold_ms = 2500, .lid_quiet_ms = 800,
};
static SemaphoreHandle_t g_lock;
static tn_snapshot_t g_snap = {.step = "idle", .job_done = true};
static QueueHandle_t g_q;
typedef struct { int kind, bin, a, b; char id[9]; } job_t;
static int64_t g_last_end_ms;
static void refresh_full_flags(void);

/* ---------- calibration persistence ---------- */
int act_calib_to_json(char *b, size_t n) {
    const tn_calib_t *c = &g_cal;
    return snprintf(b, n,
        "{\"neutral_us\":%d,\"delta_us\":%d,\"t90_fwd_ms\":%d,\"t90_rev_ms\":%d,\"t180_fwd_ms\":%d,\"t180_rev_ms\":%d,"
        "\"ramp_ms\":%d,\"brake_ms\":%d,\"brake_us\":%d,\"bin4_dir\":%d,\"trim_ms\":[%d,%d,%d,%d],\"dump_rest\":%d,\"dump_target\":%d,\"dump_fwd_ms\":%d,\"dump_hold_ms\":%d,"
        "\"dump_rev_ms\":%d,\"lid_rest\":%d,\"lid_open\":%d,\"full_cm\":%.1f,\"lid_cm\":%.1f,\"lid_settle_ms\":%d,\"lid_hold_ms\":%d,\"lid_quiet_ms\":%d,\"lid_auto\":%s,\"lid_bin\":%d,\"scale_bin\":%d,\"scale_full_g\":%d,\"scale_min_item_g\":%d}",
        c->tray.neutral_us, c->tray.delta_us, c->tray.t90_fwd_ms, c->tray.t90_rev_ms, c->tray.t180_fwd_ms, c->tray.t180_rev_ms,
        c->tray.ramp_ms, c->tray.brake_ms, c->tray.brake_us, c->tray.bin4_dir, c->tray.trim_ms[0], c->tray.trim_ms[1], c->tray.trim_ms[2], c->tray.trim_ms[3],
        c->dump_rest, c->dump_target, c->dump_fwd_ms, c->dump_hold_ms, c->dump_rev_ms, c->lid_rest, c->lid_open,
        c->full_cm10 / 10.0, c->lid_cm10 / 10.0, c->lid_settle_ms, c->lid_hold_ms, c->lid_quiet_ms, c->lid_auto ? "true" : "false",
        c->lid_bin, c->scale_bin, c->scale_full_g, c->scale_min_item_g);
}

static int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

static void geti(const cJSON *j, const char *k, int *dst, int lo, int hi) {
    const cJSON *v = cJSON_GetObjectItem(j, k);
    if (cJSON_IsNumber(v)) *dst = clampi((int)v->valuedouble, lo, hi);
}

bool act_calib_from_json(const char *json) {
    cJSON *j = cJSON_Parse(json);
    if (!j) return false;
    tn_calib_t c = g_cal;
    geti(j, "neutral_us", &c.tray.neutral_us, 1300, 1700);
    geti(j, "delta_us", &c.tray.delta_us, 50, 500);
    geti(j, "t90_fwd_ms", &c.tray.t90_fwd_ms, 100, 5000);
    geti(j, "t90_rev_ms", &c.tray.t90_rev_ms, 100, 5000);
    geti(j, "t180_fwd_ms", &c.tray.t180_fwd_ms, 200, 9000);
    geti(j, "t180_rev_ms", &c.tray.t180_rev_ms, 200, 9000);
    geti(j, "ramp_ms", &c.tray.ramp_ms, 0, 500);
    geti(j, "brake_ms", &c.tray.brake_ms, 0, 200);
    geti(j, "brake_us", &c.tray.brake_us, 0, 200);
    geti(j, "bin4_dir", &c.tray.bin4_dir, -1, 1);
    if (c.tray.bin4_dir == 0) c.tray.bin4_dir = 1;
    const cJSON *tr = cJSON_GetObjectItem(j, "trim_ms");
    for (int i = 0; cJSON_IsArray(tr) && i < 4 && i < cJSON_GetArraySize(tr); i++) c.tray.trim_ms[i] = clampi((int)cJSON_GetArrayItem(tr, i)->valuedouble, -400, 400);
    geti(j, "dump_rest", &c.dump_rest, TN_ANGLE_MIN, TN_ANGLE_MAX);
    geti(j, "dump_target", &c.dump_target, TN_ANGLE_MIN, TN_ANGLE_MAX);
    geti(j, "dump_fwd_ms", &c.dump_fwd_ms, 100, 3000);
    geti(j, "dump_hold_ms", &c.dump_hold_ms, 100, 8000);
    geti(j, "dump_rev_ms", &c.dump_rev_ms, 100, 3000);
    geti(j, "lid_settle_ms", &c.lid_settle_ms, 0, 2000);
    geti(j, "lid_hold_ms", &c.lid_hold_ms, 500, 10000);     /* lid stays open at least this long */
    geti(j, "lid_quiet_ms", &c.lid_quiet_ms, 0, 10000);     /* idle time after a job before the hand sensor may open the lid */
    geti(j, "lid_bin", &c.lid_bin, 1, 4);
    geti(j, "scale_bin", &c.scale_bin, 0, 4);
    geti(j, "scale_full_g", &c.scale_full_g, 500, 5000);
    geti(j, "scale_min_item_g", &c.scale_min_item_g, 0, 100);
    geti(j, "lid_rest", &c.lid_rest, TN_ANGLE_MIN, TN_ANGLE_MAX);
    geti(j, "lid_open", &c.lid_open, TN_ANGLE_MIN, TN_ANGLE_MAX);
    const cJSON *f = cJSON_GetObjectItem(j, "full_cm"), *l = cJSON_GetObjectItem(j, "lid_cm"), *a = cJSON_GetObjectItem(j, "lid_auto");
    if (cJSON_IsNumber(f)) c.full_cm10 = clampi((int)(f->valuedouble * 10), 25, 4000);   /* HC-SR04 blind zone ~2 cm */
    if (cJSON_IsNumber(l)) c.lid_cm10 = clampi((int)(l->valuedouble * 10), 25, 4000);
    if (cJSON_IsBool(a)) c.lid_auto = cJSON_IsTrue(a);
    cJSON_Delete(j);
    act_calib_set(&c);
    return true;
}

#define CALIB_JSON_MAX 1024
static bool g_calib_saved;   /* NVS holds a calibration (false on a freshly erased board: the server may restore its backup) */
void act_calib_set(const tn_calib_t *c) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_cal = *c;
    g_cal.version++;
    refresh_full_flags();   /* lid_bin / scale_bin may have changed */
    xSemaphoreGive(g_lock);
    char *b = malloc(CALIB_JSON_MAX);   /* heap: the caller may be the small main task or an httpd task */
    if (!b) return;
    act_calib_to_json(b, CALIB_JSON_MAX);
    if (tn_nvs_set_str("calib2", b) == ESP_OK) g_calib_saved = true;   /* v2 layout: old "calib" values are ignored */
    free(b);
}

const tn_calib_t *act_calib(void) { return &g_cal; }

static void load_calib(void) {
    char *b = malloc(CALIB_JSON_MAX);
    if (!b) return;
    if (tn_nvs_get_str("calib2", b, CALIB_JSON_MAX) == ESP_OK) { act_calib_from_json(b); g_calib_saved = true; }
    free(b);
}

/* ---------- state helpers ---------- */
static void set_state(tn_state_t s, const char *step) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_snap.state = s;
    g_snap.step = step;
    xSemaphoreGive(g_lock);
}

void act_snapshot(tn_snapshot_t *o) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    *o = g_snap;
    xSemaphoreGive(g_lock);
}

static void new_id(char id[9]) { snprintf(id, 9, "%08x", (unsigned)esp_random()); }

/* ---------- servo motions ---------- */
static void run_segment(const tn_segment_t *s) {
    const tn_tray_cal_t *c = &g_cal.tray;
    int total = tn_segment_total_ms(c, s);
    if (c->ramp_ms <= 0) {   /* constant speed: time it with the hardware timer, no tick rounding */
        servo_write_pulse(CH_TRAY, tn_segment_pulse_us(c, s, 0));
        int64_t start = esp_timer_get_time(), target = (int64_t)total * 1000;
        for (;;) {
            int64_t left = target - (esp_timer_get_time() - start);
            if (left <= 0) break;
            if (left > 25000) vTaskDelay(pdMS_TO_TICKS(15));
            else { esp_rom_delay_us((uint32_t)left); break; }
        }
    } else {
        for (int t = 0; t < total; t += 10) {
            servo_write_pulse(CH_TRAY, tn_segment_pulse_us(c, s, t));
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }
    servo_write_pulse(CH_TRAY, tn_brake_pulse_us(c, s));
    vTaskDelay(pdMS_TO_TICKS(c->brake_ms));
    servo_write_pulse(CH_TRAY, c->neutral_us);
    vTaskDelay(pdMS_TO_TICKS(60));  /* settle */
    servo_off(CH_TRAY);             /* no PWM at rest: a continuous servo that is slightly off-centre would creep forever */
}

/* Smooth move in pulse width (not whole degrees): ~1 us resolution, 20 ms = one PWM frame per step. */
static void move_pos(int a0, int a1, int ms, int ch) {
    int p0 = tn_angle_to_pulse_us(a0), p1 = tn_angle_to_pulse_us(a1);
    servo_write_pulse(ch, p0);
    vTaskDelay(pdMS_TO_TICKS(40));   /* PWM was off: let the servo lock on before moving */
    for (int t = 20; t < ms; t += 20) {
        servo_write_pulse(ch, p0 + (int)((p1 - p0) * tn_minjerk((float)t / (float)ms) + (p1 >= p0 ? 0.5f : -0.5f)));
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    servo_write_pulse(ch, p1);
}

static void dump_cycle(void) {
    const tn_calib_t *c = &g_cal;
    set_state(ST_DUMPING, "dump");
    move_pos(c->dump_rest, c->dump_target, c->dump_fwd_ms, CH_DUMP);
    vTaskDelay(pdMS_TO_TICKS(c->dump_hold_ms));
    move_pos(c->dump_target, c->dump_rest, c->dump_rev_ms, CH_DUMP);
    vTaskDelay(pdMS_TO_TICKS(150));
    servo_off(CH_DUMP);
}

static void lid_move(bool open) {
    const tn_calib_t *c = &g_cal;
    if (g_snap.lid_open == open) return;  /* repeated commands must not swing the lid */
    set_state(ST_LID, open ? "lid_open" : "lid_close");
    move_pos(open ? c->lid_rest : c->lid_open, open ? c->lid_open : c->lid_rest, 500, CH_LID);
    vTaskDelay(pdMS_TO_TICKS(150));
    if (!open) servo_off(CH_LID);  /* keep holding torque against gravity while open */
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_snap.lid_open = open;
    g_snap.dist_full_cm10 = 0;
    g_snap.fill_cm10[g_cal.lid_bin] = 0;
    xSemaphoreGive(g_lock);
}

static void goto_bin(int bin, bool final) {
    tn_segment_t seg[3];
    int from = g_snap.position;
    int n = tn_plan_rotation(&g_cal.tray, from, bin, seg);
    if (n <= 0) return;
    set_state(ST_MOVING, "rotate");
    /* submit persisted '?' before accepting the first turn. */
    int64_t t0 = esp_timer_get_time();
    for (int i = 0; i < n; i++) run_segment(&seg[i]);
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_snap.last_from = from; g_snap.last_to = bin; g_snap.last_deg = tn_rotation_deg(&g_cal.tray, from, bin);
    g_snap.last_ms = (int)((esp_timer_get_time() - t0) / 1000);
    g_snap.position = bin;
    xSemaphoreGive(g_lock);
    char p[2] = {(char)('0' + bin), 0};
    /* Keep the marker across a sort until the tray returns. */
    if (final && tn_nvs_set_str("tray_pos", p) != ESP_OK) {
        xSemaphoreTake(g_lock, portMAX_DELAY);
        g_snap.tray_lost = g_snap.needs_home = true;
        xSemaphoreGive(g_lock);
    }
}

/* ---------- scale (HX711 load cell) ---------- */
#define SC_WIN 10                 /* samples kept: 1 s at the HX711's 10 Hz */
#define SC_STABLE_TOL_G 3.0f      /* stable = the window spreads by less than this */
#define SC_FULL_RELEASE_G 200     /* full-by-weight releases this far below the limit */
static int32_t g_offset;                    /* raw counts at zero (tare) */
#ifdef WOKWI_SIM
static float g_factor = 0.42f;              /* Wokwi 5 kg HX711 outputs 420 counts/kg = 0.42 counts/g */
#else
static float g_factor = 430.0f;             /* counts per gram: a rough guess for a 5 kg cell at 3.3 V until calibrated */
#endif
static bool g_factor_cal;                   /* the user calibrated the factor with a known mass */
static int32_t g_win[SC_WIN];
static int g_win_n;
static unsigned g_scale_seq;                /* increments with every sample */
static bool g_scale_full;                   /* the scale bin is full by weight */
static bool g_cb1_full;                     /* the lid bin is full by distance (CB1) */
static tn_level_t g_cb1_h;
#define CB1_FAULT_MISSES 40                 /* readings without any echo in a row before CB1 counts as faulty */
static int g_cb1_miss;
static volatile bool g_ready;

/* CB1 health for the panel: any echo = alive, a long run of "no echo" = unplugged/broken. Caller holds g_lock. */
static void cb1_note(int d) {
    if (d > 0) { g_cb1_miss = 0; g_snap.cb1_fault = false; g_snap.cb1_valid = true; }
    else if (++g_cb1_miss >= CB1_FAULT_MISSES) g_snap.cb1_fault = true;
}

/* "Full" is decided per function, not per tray position. CB1 sits under the lid of lid_bin and always looks into that bin,
   the load cell belongs to scale_bin, the other bins have no sensor and are never full. Caller holds g_lock. */
static void refresh_full_flags(void) {
    for (int b = 1; b <= 4; b++)
        g_snap.full[b] = (b == g_cal.lid_bin && g_cb1_full) || (b == g_cal.scale_bin && g_scale_full);
    g_snap.bin1_full = g_snap.full[1];
}
static char g_cur_id[9];                    /* id of the job being run */
static bool g_scale_saved;                  /* NVS holds scale data */
static int g_scale_rev;                     /* +1 on every tare / calibration / restore: the server backs up when it changes */

static void scale_save(void) {
    int32_t off; float f; bool cal;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    off = g_offset; f = g_factor; cal = g_factor_cal;
    xSemaphoreGive(g_lock);
    char b[96];
    snprintf(b, sizeof b, "{\"offset\":%d,\"factor\":%.5f,\"cal\":%s}", (int)off, (double)f, cal ? "true" : "false");
    if (tn_nvs_set_str("scale", b) == ESP_OK) { g_scale_saved = true; g_scale_rev++; }
}

static void scale_load(void) {
    char b[96];
    if (tn_nvs_get_str("scale", b, sizeof b) != ESP_OK) return;
    g_scale_saved = true;
    cJSON *j = cJSON_Parse(b);
    if (!j) return;
    const cJSON *o = cJSON_GetObjectItem(j, "offset"), *f = cJSON_GetObjectItem(j, "factor"), *c = cJSON_GetObjectItem(j, "cal");
    if (cJSON_IsNumber(o)) g_offset = (int32_t)o->valuedouble;
    if (cJSON_IsNumber(f) && f->valuedouble != 0) g_factor = (float)f->valuedouble;
    g_factor_cal = cJSON_IsTrue(c);
    cJSON_Delete(j);
}

/* Reads the load cell ~10 times a second. Weight is the median of the last second; it is "stable" when that second
   moved by less than SC_STABLE_TOL_G. A bin that reaches scale_full_g is flagged full (like the ultrasonic CB1). */
static void scale_task(void *arg) {
    int fails = 0;
    for (;;) {
        int32_t raw;
        if (hx711_read(&raw)) {
            fails = 0;
            xSemaphoreTake(g_lock, portMAX_DELAY);
            if (g_win_n < SC_WIN) g_win[g_win_n++] = raw;
            else { memmove(g_win, g_win + 1, (SC_WIN - 1) * sizeof g_win[0]); g_win[SC_WIN - 1] = raw; }
            g_scale_seq++;
            int32_t med = tn_median_i32(g_win, g_win_n);
            float g = tn_scale_grams(med, g_offset, g_factor);
            g_snap.scale_ok = g_win_n >= 3;
            g_snap.scale_stable = g_win_n == SC_WIN && tn_scale_stable(g_win, g_win_n, g_factor, SC_STABLE_TOL_G);
            g_snap.scale_cal = g_factor_cal;
            g_snap.scale_raw = (int)med;
            g_snap.weight_g10 = (int)(g * 10.0f + (g >= 0 ? 0.5f : -0.5f));
            int b = g_cal.scale_bin;
            if (b >= 1 && b <= 4 && g_snap.scale_stable) {
                if (!g_scale_full && g >= g_cal.scale_full_g) g_scale_full = true;
                else if (g_scale_full && g < g_cal.scale_full_g - SC_FULL_RELEASE_G) g_scale_full = false;
                refresh_full_flags();
            }
            xSemaphoreGive(g_lock);
        } else if (++fails >= 3) {
            xSemaphoreTake(g_lock, portMAX_DELAY);
            g_snap.scale_ok = g_snap.scale_stable = false;   /* no sensor: never report a made-up weight */
            g_win_n = 0;
            xSemaphoreGive(g_lock);
            vTaskDelay(pdMS_TO_TICKS(500));
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

/* Wait for a stable weight. fresh: first collect a whole new window (nothing from before the call). */
static bool scale_wait_stable(int timeout_ms, bool fresh, float *g) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    unsigned seq0 = g_scale_seq;
    xSemaphoreGive(g_lock);
    for (int t = 0;; t += 50) {
        xSemaphoreTake(g_lock, portMAX_DELAY);
        bool ok = g_snap.scale_ok && g_snap.scale_stable && (!fresh || g_scale_seq - seq0 >= SC_WIN);
        int w = g_snap.weight_g10;
        xSemaphoreGive(g_lock);
        if (ok) { *g = w / 10.0f; return true; }
        if (t >= timeout_ms) return false;
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

/* Weigh what was just dumped into the scale bin: new weight minus the weight before the job. */
static void weigh_item(float w0, bool w0_ok) {
    set_state(ST_MOVING, "weigh");
    vTaskDelay(pdMS_TO_TICKS(600));   /* let the rubbish land and stop swinging */
    float w1 = 0;
    bool ok = scale_wait_stable(3000, true, &w1) && w0_ok;
    float item = ok ? tn_item_grams(w0, w1, (float)g_cal.scale_min_item_g) : 0.f;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    strcpy(g_snap.last_item_job, g_cur_id);
    g_snap.last_item_ok = ok;
    g_snap.last_item_g10 = (int)(item * 10.0f + 0.5f);
    g_snap.panel.weighed = ok;
    g_snap.panel.weight_g10 = g_snap.last_item_g10;
    xSemaphoreGive(g_lock);
}

/* Both need an idle actuator (servo current disturbs the cell) and a stable reading. */
static int scale_snapshot_raw(int32_t *med) {
    if (!g_snap.job_done || g_snap.state != ST_IDLE) return -1;
    if (!g_snap.scale_ok || g_win_n < SC_WIN) return -2;
    if (!tn_scale_stable(g_win, g_win_n, g_factor, SC_STABLE_TOL_G)) return -3;
    *med = tn_median_i32(g_win, g_win_n);
    return 0;
}

int act_scale_tare(void) {
    int32_t med = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    int rc = scale_snapshot_raw(&med);
    if (rc == 0) { g_offset = med; g_snap.weight_g10 = 0; }
    xSemaphoreGive(g_lock);
    if (rc == 0) scale_save();
    return rc;
}

int act_scale_cal(int grams) {
    int32_t med = 0;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    int rc = scale_snapshot_raw(&med);
    if (rc == 0) {
        float f = tn_scale_factor(med, g_offset, (float)grams);
        if (f == 0.f) rc = -2;
        else { g_factor = f; g_factor_cal = true; g_snap.weight_g10 = grams * 10; }
    }
    xSemaphoreGive(g_lock);
    if (rc == 0) scale_save();
    return rc;
}

bool act_calib_saved(void) { return g_calib_saved; }
bool act_scale_saved(void) { return g_scale_saved; }
int act_scale_rev(void) { return g_scale_rev; }

/* Full scale data for the server backup (offset/factor are not part of /calib). */
int act_scale_get_json(char *b, size_t n) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    int len = snprintf(b, n, "{\"offset\":%d,\"factor\":%.5f,\"cal\":%s,\"rev\":%d,\"saved\":%s}", (int)g_offset, (double)g_factor,
                       g_factor_cal ? "true" : "false", g_scale_rev, g_scale_saved ? "true" : "false");
    xSemaphoreGive(g_lock);
    return len;
}

/* Restore from the server backup. A factor outside what a 5 kg cell can give is refused. */
int act_scale_set(int32_t offset, float factor, bool cal) {
#ifdef WOKWI_SIM
    (void)offset; (void)factor; (void)cal;
    return 0;   /* keep Wokwi's 0.42 counts/g intact and avoid polluting device_config.json */
#endif
    float a = factor < 0 ? -factor : factor;
    if (a < 1.0f || a > 100000.0f) return -2;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_offset = offset; g_factor = factor; g_factor_cal = cal;
    xSemaphoreGive(g_lock);
    scale_save();
    return 0;
}

/* ---------- ultrasonic ---------- */
static int read_cm10(int trig, int echo) {
    gpio_set_level(trig, 0); esp_rom_delay_us(2);
    gpio_set_level(trig, 1); esp_rom_delay_us(10);
    gpio_set_level(trig, 0);
    int64_t t0 = esp_timer_get_time();
    while (gpio_get_level(echo) == 0) if (esp_timer_get_time() - t0 > 20000) return 0;
    int64_t s = esp_timer_get_time();
    while (gpio_get_level(echo) == 1) if (esp_timer_get_time() - s > 25000) return 0;
    return (int)((esp_timer_get_time() - s) * 10 / 58);
}

/* n echoes, 30 ms apart (the module needs the previous echo to die out), reduced to one distance: see tn_us_reduce(). */
static int sample_cm10(int trig, int echo, int n) {
    int s[15];
    if (n > 15) n = 15;
    for (int i = 0; i < n; i++) {
        s[i] = read_cm10(trig, echo);
        vTaskDelay(pdMS_TO_TICKS(30));
    }
    return tn_us_reduce(s, n);
}

volatile bool g_log_sr04 = false;
static tn_hyst_t g_lid_h;   /* CB2: a hand over the lid */
static int submit(int kind, int bin, int a, int b, char id[9]);

/* Idle-time sensing. Both sensors ride on the lid bin (default 3): CB1 (G19/G23) is under its lid and always looks into that bin,
   whatever the tray position; CB2 (G21/G22) sits beside it and asks for the lid. Bins 1 and 4 have no sensor, bin 2 has the load cell.
   Read both every round. CB1 requires two batches of three echoes. Ignore the tilted CB1
   while the lid is open and preserve the last confirmed full flag until it closes. */
static void sensor_task(void *arg) {
    gpio_config_t out = {.pin_bit_mask = (1ULL << PIN_TRIG_FULL) | (1ULL << PIN_TRIG_LID), .mode = GPIO_MODE_OUTPUT};
    gpio_config_t in = {.pin_bit_mask = (1ULL << PIN_ECHO_FULL) | (1ULL << PIN_ECHO_LID), .mode = GPIO_MODE_INPUT};
    gpio_config(&out); gpio_config(&in);
    int logc = 0;
    for (;;) {
        if (g_snap.state == ST_IDLE) {   /* servo PWM noise corrupts echoes while anything moves */
            int64_t since_job = esp_timer_get_time() / 1000 - g_last_end_ms;
            int dl = sample_cm10(PIN_TRIG_LID, PIN_ECHO_LID, 3);
            int l = 0;
            int df = -1;                 /* -1 = CB1 not read in this round */
            if (!g_snap.lid_open && since_job > SENSE_SETTLE_MS) {
                df = sample_cm10(PIN_TRIG_FULL, PIN_ECHO_FULL, 3);
            }
            xSemaphoreTake(g_lock, portMAX_DELAY);
            bool idle = g_snap.state == ST_IDLE;   /* a job may have started while we measured: those echoes are void */
            if (idle) {
                if (g_snap.lid_open || since_job <= g_cal.lid_quiet_ms || !dl)
                    g_lid_h = (tn_hyst_t){0};
                else
                    l = tn_hyst_update(&g_lid_h, dl, g_cal.lid_cm10, g_cal.lid_cm10 + HYST_RELEASE_CM10, 2);
                g_snap.dist_lid_cm10 = dl;
                g_snap.lid_detected = l;
                if (df >= 0) {
                    g_snap.dist_full_cm10 = df;
                    if (df > 0) g_snap.fill_cm10[g_cal.lid_bin] = df;
                    cb1_note(df);
                    g_cb1_full = tn_level_update(&g_cb1_h, df, g_cal.full_cm10, 2) != 0;
                    refresh_full_flags();
                }
            }
            xSemaphoreGive(g_lock);
            if (g_log_sr04 && ++logc >= 3) {
                logc = 0;
                printf("[HC-SR04] CB1 (day, ngan %d) %.1f cm %s | CB2 (nap) %.1f cm\n", g_cal.lid_bin, g_snap.dist_full_cm10 / 10.0f,
                       g_cb1_full ? "DAY" : "chua day", dl / 10.0f);
            }
            if (idle && l && g_cal.lid_auto && since_job > g_cal.lid_quiet_ms) {   /* CB2 sits on the fixed lid (bin lid_bin): the tray position does not matter */
                char id[9];
                submit(K_AUTO_LID, 1, 0, 0, id);
            }
        }
        vTaskDelay(pdMS_TO_TICKS(CB2_GAP_MS));
    }
}

/* ---------- job worker ---------- */
static void auto_lid(void) {
    lid_move(true);
    vTaskDelay(pdMS_TO_TICKS(g_cal.lid_hold_ms));
    int clear = 0;
    for (int i = 0; i < 50 && clear < 3; i++) {   /* wait until the hand is gone, max ~10 s */
        int d = sample_cm10(PIN_TRIG_LID, PIN_ECHO_LID, 3);
        clear = (d == 0 || d > g_cal.lid_cm10 + HYST_RELEASE_CM10) ? clear + 1 : 0;
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    lid_move(false);
}

/* After closing the lid, check for new rubbish before accepting another job
   (7 echoes, this one reading decides) instead of waiting for the idle loop, which then keeps it up to date. */
static void measure_here(void) {
    set_state(ST_MOVING, "measure");
    vTaskDelay(pdMS_TO_TICKS(SENSE_SETTLE_MS));   /* lid closed, rubbish settled */
    int d = sample_cm10(PIN_TRIG_FULL, PIN_ECHO_FULL, 7);
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_snap.dist_full_cm10 = d;
    if (d > 0) g_snap.fill_cm10[g_cal.lid_bin] = d;
    cb1_note(d);
    g_cb1_full = tn_level_update(&g_cb1_h, d, g_cal.full_cm10, 1) != 0;
    refresh_full_flags();
    xSemaphoreGive(g_lock);
}

/* Every bin: turn to it, (lid bin: open the lid,) dump, (lid bin: close it,) (scale bin: weigh,) measure, turn back the opposite
   way so the cable never winds. Bin 1 is in front: no turn. Defaults: lid on bin 3, load cell under bin 2. */
static void run_sort(int bin) {
    const int lid_bin = g_cal.lid_bin, scale_bin = g_cal.scale_bin;
    float w0 = 0;
    bool w0_ok = false;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    g_snap.last_item_job[0] = 0;   /* this job has not weighed anything (yet) */
    g_snap.last_item_ok = false;
    xSemaphoreGive(g_lock);
    if (bin == scale_bin) {
        set_state(ST_MOVING, "preweigh");
        w0_ok = scale_wait_stable(1500, false, &w0);
    }
    goto_bin(bin, bin == 1);
    if (bin == lid_bin) lid_move(true);
    vTaskDelay(pdMS_TO_TICKS(g_cal.lid_settle_ms));
    dump_cycle();
    if (bin == lid_bin) lid_move(false);
    if (bin == scale_bin) weigh_item(w0, w0_ok);
    if (bin == lid_bin) measure_here();   /* the other bins have no distance sensor (bin 2 is weighed above) */
    goto_bin(1, true);   /* no-op when already at bin 1 */
    xSemaphoreTake(g_lock, portMAX_DELAY);
    if (++g_snap.cycles_since_home >= HOME_EVERY_CYCLES) g_snap.needs_home = true;   /* open-loop drift: ask for a re-home */
    xSemaphoreGive(g_lock);
}

static void worker(void *arg) {
    job_t j;
    for (;;) {
        if (xQueueReceive(g_q, &j, portMAX_DELAY) != pdTRUE) continue;
        strcpy(g_cur_id, j.id);
        switch (j.kind) {
        case K_SORT: run_sort(j.bin); break;
        case K_ROTATE: goto_bin(j.bin, true); break;
        case K_DUMP: dump_cycle(); break;
        case K_LID:
            lid_move(j.a);
            if (!j.a) measure_here();
            break;
        case K_JOG: {
            tn_segment_t s = {j.a >= 0 ? 1 : -1, clampi(j.b, 10, 1500), 100};
            set_state(ST_MOVING, "jog");
            run_segment(&s);
            break;
        }
        case K_ANGLE:
            set_state(ST_MOVING, "servo");
            servo_write_pulse(j.a, tn_angle_to_pulse_us(j.b));
            vTaskDelay(pdMS_TO_TICKS(600));
            servo_off(j.a);
            break;
        case K_AUTO_LID: auto_lid(); measure_here(); break;
        }
        xSemaphoreTake(g_lock, portMAX_DELAY);
        g_lid_h = (tn_hyst_t){0};
        g_snap.lid_detected = false;
        g_cb1_h.streak = 0;
        g_snap.job_done = true;
        if (g_snap.panel.mode == PM_SORT) g_snap.panel.done_ms = esp_timer_get_time() / 1000 + 1;   /* "Xong!" for a few seconds */
        else g_snap.panel.mode = PM_NONE;
        xSemaphoreGive(g_lock);
        g_last_end_ms = esp_timer_get_time() / 1000;
        set_state(ST_IDLE, "idle");
    }
}

/* Tell the panel what is about to run (set when the job is accepted, so the LCD never shows the previous job). Caller holds g_lock. */
static void panel_note(int kind, int bin, int a) {
    tn_panel_msg_t *p = &g_snap.panel;
    memset(p, 0, sizeof *p);
    switch (kind) {
    case K_SORT: p->mode = PM_SORT; p->bin = bin; break;
    case K_AUTO_LID: p->mode = PM_LID; break;
    case K_ROTATE: p->mode = PM_MANUAL; strcpy(p->text, "Quay ngan N"); p->text[10] = (char)('0' + bin); break;
    case K_DUMP: p->mode = PM_MANUAL; strcpy(p->text, "Hat rac"); break;
    case K_LID: p->mode = PM_MANUAL; strcpy(p->text, a ? "Mo nap" : "Dong nap"); break;
    default: p->mode = PM_MANUAL; strcpy(p->text, "Dieu chinh"); break;
    }
}

static int submit(int kind, int bin, int a, int b, char id[9]) {
    if (kind <= K_ROTATE && (bin < 1 || bin > 4)) return -2;
    xSemaphoreTake(g_lock, portMAX_DELAY);
    if (kind <= K_ROTATE && g_snap.tray_lost) {
        xSemaphoreGive(g_lock);
        return -3;
    }
    if (!g_snap.job_done || g_snap.state != ST_IDLE || (g_snap.lid_open && kind != K_LID)) {
        strcpy(id, g_snap.job_id);
        xSemaphoreGive(g_lock);
        return -1;
    }
    if (kind == K_SORT && g_snap.full[bin]) {
        xSemaphoreGive(g_lock);
        return -4;
    }
    bool manual = kind == K_JOG || (kind == K_ANGLE && a == CH_TRAY);
    bool turns = (kind == K_SORT && (bin != 1 || g_snap.position != 1)) ||
                 (kind == K_ROTATE && bin != g_snap.position);
    if (manual || turns) {
        if (tn_nvs_set_str("tray_pos", "?") != ESP_OK) {
            xSemaphoreGive(g_lock);
            return -5;
        }
    }
    if (manual) {
        g_snap.position = 0;
        g_snap.tray_lost = g_snap.needs_home = true;
    }
    job_t j = {.kind = kind, .bin = bin, .a = a, .b = b};
    new_id(j.id);
    strcpy(g_snap.job_id, j.id);
    g_snap.job_done = false;
    g_snap.state = ST_MOVING;
    panel_note(kind, bin, a);
    xSemaphoreGive(g_lock);
    strcpy(id, j.id);
    xQueueSend(g_q, &j, 0);
    return 0;
}

int act_submit_sort(int bin, char id[9]) { return submit(K_SORT, bin, 0, 0, id); }
int act_submit_rotate(int bin, char id[9]) { return submit(K_ROTATE, bin, 0, 0, id); }
int act_submit_dump(char id[9]) { return submit(K_DUMP, 1, 0, 0, id); }
int act_submit_lid(bool open, char id[9]) { return submit(K_LID, 1, open, 0, id); }
int act_submit_jog(int dir, int ms, char id[9]) { return submit(K_JOG, 1, dir, ms, id); }
int act_submit_angle(int ch, int angle, char id[9]) { return submit(K_ANGLE, 1, ch, angle, id); }

/* ---------- calibration helpers ---------- */
int act_set_home(void) {
    xSemaphoreTake(g_lock, portMAX_DELAY);
    if (!g_snap.job_done || g_snap.state != ST_IDLE) {
        xSemaphoreGive(g_lock);
        return -1;
    }
    if (tn_nvs_set_str("tray_pos", "1") != ESP_OK) {
        xSemaphoreGive(g_lock);
        return -5;
    }
    g_snap.position = 1; g_snap.cycles_since_home = 0; g_snap.needs_home = false; g_snap.tray_lost = false;
    xSemaphoreGive(g_lock);
    return 0;
}
/* Calibration aid: hold the pulse ~1.2 s so the drift can be seen, then cut the PWM so the tray cannot creep. */
void act_set_neutral(int us) {
    if (g_snap.state != ST_IDLE) return;
    servo_write_pulse(CH_TRAY, clampi(us, 1300, 1700));
    vTaskDelay(pdMS_TO_TICKS(1200));
    servo_off(CH_TRAY);
}

void act_start(void) {
    g_lock = xSemaphoreCreateMutex();
    g_q = xQueueCreate(2, sizeof(job_t));
    servo_init();
    servo_write_pulse(CH_TRAY, 1500);
    load_calib();
    char tp[8];
    tn_boot_position_t boot = tn_boot_position(tn_nvs_get_str("tray_pos", tp, sizeof tp) == ESP_OK ? tp : NULL);
    g_snap.position = boot.bin;
    g_snap.tray_lost = g_snap.needs_home = boot.locked;
    servo_write_pulse(CH_TRAY, g_cal.tray.neutral_us);
    servo_write_pulse(CH_DUMP, tn_angle_to_pulse_us(g_cal.dump_rest));
    servo_write_pulse(CH_LID, tn_angle_to_pulse_us(g_cal.lid_rest));
    vTaskDelay(pdMS_TO_TICKS(600));
    servo_off(CH_DUMP); servo_off(CH_LID); servo_off(CH_TRAY);
    hx711_init();
    scale_load();
    xTaskCreate(worker, "act_job", 4096, NULL, 5, NULL);
    xTaskCreate(sensor_task, "act_us", 4096, NULL, 3, NULL);
    xTaskCreate(scale_task, "act_scale", 3072, NULL, 2, NULL);
    g_ready = true;
    ESP_LOGI(TAG, "actuator ready");
}

bool act_is_ready(void) { return g_ready; }
