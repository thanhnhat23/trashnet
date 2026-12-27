#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "actuator.h"
#include "cJSON.h"
#include "esp_http_server.h"
#include "esp_random.h"
#include "esp_system.h"
#include "tn_common.h"

static char boot_id[9];

static const char *reset_reason(void) {
    switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "power_on";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "interrupt_watchdog";
    case ESP_RST_TASK_WDT: return "task_watchdog";
    case ESP_RST_WDT: return "watchdog";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_DEEPSLEEP: return "deep_sleep";
    case ESP_RST_SDIO: return "sdio";
    default: return "unknown";
    }
}

static const char *state_name(tn_state_t s) {
    static const char *n[] = {"idle", "moving", "dumping", "lid", "error"};
    return n[s];
}

int actuator_status_extra(char *b, size_t n) {
    tn_snapshot_t s; act_snapshot(&s);
    return snprintf(b, n, ",\"state\":\"%s\"", state_name(s.state));
}

/* Distance for the JSON: one decimal, or null when there is no echo / the sensor has not measured that bin. */
static void fmt_cm(char *o, size_t n, int cm10) {
    if (cm10 > 0) snprintf(o, n, "%.1f", cm10 / 10.0); else snprintf(o, n, "null");
}

static esp_err_t status_get(httpd_req_t *r) {
    tn_snapshot_t s; act_snapshot(&s);
    char c[200], b[1500], w[16], it[16], df[10], dl[10], fill[5][10];
    tn_status_common(c, sizeof c);
    fmt_cm(df, sizeof df, s.dist_full_cm10); fmt_cm(dl, sizeof dl, s.dist_lid_cm10);   /* "null" = no echo / not measured */
    for (int i = 1; i <= 4; i++) fmt_cm(fill[i], sizeof fill[i], s.fill_cm10[i]);
    if (s.scale_ok) snprintf(w, sizeof w, "%.1f", s.weight_g10 / 10.0); else strcpy(w, "null");   /* never a made-up number */
    if (s.last_item_job[0] && s.last_item_ok) snprintf(it, sizeof it, "%.1f", s.last_item_g10 / 10.0); else strcpy(it, "null");
    snprintf(b, sizeof b,
        "{%s,\"boot_id\":\"%s\",\"reset_reason\":\"%s\",\"state\":\"%s\",\"job_id\":\"%s\",\"job_done\":%s,\"step\":\"%s\",\"position\":%d,\"cycles_since_home\":%d,"
        "\"dist_full_cm\":%s,\"dist_lid_cm\":%s,\"bin1_full\":%s,\"lid_detected\":%s,\"lid_open\":%s,\"needs_home\":%s,\"tray_lost\":%s,\"last_move\":{\"from\":%d,\"to\":%d,\"deg\":%d,\"ms\":%d},\"fill_cm\":[%s,%s,%s,%s],\"full\":[%s,%s,%s,%s],\"weight_g\":%s,\"scale_ok\":%s,\"scale_stable\":%s,\"scale_cal\":%s,\"scale_raw\":%d,\"last_item_g\":%s,\"last_item_job\":\"%s\",\"scale_bin\":%d,\"lid_bin\":%d,\"vbus_mv\":0,\"calib_ver\":%d,\"calib_saved\":%s,\"scale_saved\":%s,\"scale_rev\":%d}",
        c, boot_id, reset_reason(), state_name(s.state), s.job_id, s.job_done ? "true" : "false", s.step, s.position, s.cycles_since_home,
        df, dl, s.bin1_full ? "true" : "false", s.lid_detected ? "true" : "false", s.lid_open ? "true" : "false", s.needs_home ? "true" : "false", s.tray_lost ? "true" : "false",
        s.last_from, s.last_to, s.last_deg, s.last_ms,
        fill[1], fill[2], fill[3], fill[4],
        s.full[1] ? "true" : "false", s.full[2] ? "true" : "false", s.full[3] ? "true" : "false", s.full[4] ? "true" : "false",
        w, s.scale_ok ? "true" : "false", s.scale_stable ? "true" : "false", s.scale_cal ? "true" : "false", s.scale_raw, it, s.last_item_job,
        act_calib()->scale_bin, act_calib()->lid_bin, act_calib()->version,
        act_calib_saved() ? "true" : "false", act_scale_saved() ? "true" : "false", act_scale_rev());
    return tn_send_json(r, b);
}

static cJSON *body_json(httpd_req_t *r) {
    char b[400];
    int n = tn_read_body(r, b, sizeof b);
    return n > 0 ? cJSON_Parse(b) : NULL;
}

static int jint(cJSON *j, const char *k, int def) {
    const cJSON *v = j ? cJSON_GetObjectItem(j, k) : NULL;
    return cJSON_IsNumber(v) ? (int)v->valuedouble : def;
}

static esp_err_t job_reply(httpd_req_t *r, int rc, const char *id) {
    char b[64];
    if (rc == 0) { snprintf(b, sizeof b, "{\"job_id\":\"%s\",\"boot_id\":\"%s\"}", id, boot_id); httpd_resp_set_status(r, "202 Accepted"); return tn_send_json(r, b); }
    if (rc == -5) return tn_send_err(r, "500 Internal Server Error", "position_storage");
    if (rc == -1) { snprintf(b, sizeof b, "{\"error\":\"busy\",\"job_id\":\"%s\"}", id); httpd_resp_set_status(r, "409 Conflict"); return tn_send_json(r, b); }
    if (rc == -3) { httpd_resp_set_status(r, "409 Conflict"); return tn_send_json(r, "{\"error\":\"needs_home\"}"); }
    if (rc == -4) { httpd_resp_set_status(r, "409 Conflict"); return tn_send_json(r, "{\"error\":\"bin_full\"}"); }
    return tn_send_err(r, "400 Bad Request", "args");
}

static esp_err_t action_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    char id[9] = "";
    int rc = act_submit_sort(jint(j, "bin", 0), id);
    cJSON_Delete(j);
    return job_reply(r, rc, id);
}

static esp_err_t rotate_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    char id[9] = "";
    int rc = act_submit_rotate(jint(j, "bin", 0), id);
    cJSON_Delete(j);
    return job_reply(r, rc, id);
}

static esp_err_t jog_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    char id[9] = "";
    int rc = act_submit_jog(jint(j, "dir", 1), jint(j, "ms", 100), id);
    cJSON_Delete(j);
    return job_reply(r, rc, id);
}

static esp_err_t home_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    int rc = act_set_home();
    return rc ? job_reply(r, rc, "") : tn_send_json(r, "{\"ok\":true}");
}

static esp_err_t calib_get(httpd_req_t *r) { char b[1024]; act_calib_to_json(b, sizeof b); return tn_send_json(r, b); }

static esp_err_t calib_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    char b[1024];
    if (tn_read_body(r, b, sizeof b) <= 0 || !act_calib_from_json(b)) return tn_send_err(r, "400 Bad Request", "json");
    return calib_get(r);
}

static esp_err_t neutral_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    act_set_neutral(jint(j, "us", 1500));
    cJSON_Delete(j);
    return tn_send_json(r, "{\"ok\":true}");
}

/* rc: 0 ok, -1 a job is running, -2 sensor missing / unusable value, -3 reading not stable. */
static esp_err_t scale_reply(httpd_req_t *r, int rc) {
    if (rc == 0) return tn_send_json(r, "{\"ok\":true}");
    httpd_resp_set_status(r, rc == -2 ? "400 Bad Request" : "409 Conflict");
    return tn_send_json(r, rc == -1 ? "{\"error\":\"busy\"}" : rc == -3 ? "{\"error\":\"unstable\"}" : "{\"error\":\"no_signal\"}");
}

static esp_err_t scale_tare_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    return scale_reply(r, act_scale_tare());
}

static esp_err_t scale_get(httpd_req_t *r) {
    char b[160];
    act_scale_get_json(b, sizeof b);
    return tn_send_json(r, b);
}

/* Restore {offset,factor,cal} saved by the server (after the flash was erased). */
static esp_err_t scale_set_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    const cJSON *o = j ? cJSON_GetObjectItem(j, "offset") : NULL, *f = j ? cJSON_GetObjectItem(j, "factor") : NULL,
                *c = j ? cJSON_GetObjectItem(j, "cal") : NULL;
    int rc = (cJSON_IsNumber(o) && cJSON_IsNumber(f)) ? act_scale_set((int32_t)o->valuedouble, (float)f->valuedouble, cJSON_IsTrue(c)) : -2;
    cJSON_Delete(j);
    return scale_reply(r, rc);
}

static esp_err_t scale_cal_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    int g = jint(j, "grams", 0);
    cJSON_Delete(j);
    return scale_reply(r, act_scale_cal(g));
}

static esp_err_t servo_post(httpd_req_t *r) {
    if (!tn_auth_ok(r)) return ESP_OK;
    cJSON *j = body_json(r);
    char id[9] = "";
    int rc = -2;
    const cJSON *lid = j ? cJSON_GetObjectItem(j, "lid") : NULL;
    if (jint(j, "dump", 0)) rc = act_submit_dump(id);
    else if (cJSON_IsString(lid) && (!strcmp(lid->valuestring, "open") || !strcmp(lid->valuestring, "close"))) rc = act_submit_lid(!strcmp(lid->valuestring, "open"), id);
    else if (j && cJSON_GetObjectItem(j, "angle")) rc = act_submit_angle(CH_DUMP, jint(j, "angle", 4), id);
    else if (j && cJSON_GetObjectItem(j, "lid_angle")) rc = act_submit_angle(CH_LID, jint(j, "lid_angle", 10), id);
    cJSON_Delete(j);
    return job_reply(r, rc, id);
}

void http_api_start(void) {
    snprintf(boot_id, sizeof boot_id, "%08lx", (unsigned long)esp_random());
    httpd_config_t c = HTTPD_DEFAULT_CONFIG();
    c.max_uri_handlers = 20; c.stack_size = 6144; c.lru_purge_enable = true;
    httpd_handle_t h;
    if (httpd_start(&h, &c) != ESP_OK) return;
    httpd_uri_t u[] = {
        {.uri = "/status", .method = HTTP_GET, .handler = status_get, .user_ctx = NULL},
        {.uri = "/action", .method = HTTP_POST, .handler = action_post, .user_ctx = NULL},
        {.uri = "/rotate", .method = HTTP_POST, .handler = rotate_post, .user_ctx = NULL},
        {.uri = "/jog", .method = HTTP_POST, .handler = jog_post, .user_ctx = NULL},
        {.uri = "/home/set", .method = HTTP_POST, .handler = home_post, .user_ctx = NULL},
        {.uri = "/calib", .method = HTTP_GET, .handler = calib_get, .user_ctx = NULL},
        {.uri = "/calib", .method = HTTP_POST, .handler = calib_post, .user_ctx = NULL},
        {.uri = "/calib/neutral", .method = HTTP_POST, .handler = neutral_post, .user_ctx = NULL},
        {.uri = "/servo", .method = HTTP_POST, .handler = servo_post, .user_ctx = NULL},
        {.uri = "/scale/tare", .method = HTTP_POST, .handler = scale_tare_post, .user_ctx = NULL},
        {.uri = "/scale/cal", .method = HTTP_POST, .handler = scale_cal_post, .user_ctx = NULL},
        {.uri = "/scale", .method = HTTP_GET, .handler = scale_get, .user_ctx = NULL},
        {.uri = "/scale/set", .method = HTTP_POST, .handler = scale_set_post, .user_ctx = NULL},
        {.uri = "/ota", .method = HTTP_POST, .handler = tn_ota_handler, .user_ctx = NULL},
    };
    for (size_t i = 0; i < sizeof u / sizeof u[0]; i++) httpd_register_uri_handler(h, &u[i]);
    tn_prov_register_routes(h);
}
