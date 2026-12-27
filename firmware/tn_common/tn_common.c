#include "tn_common.h"
#include "prov_page.h"

#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "cJSON.h"
#include "driver/gpio.h"
#include "esp_app_format.h"
#include "esp_event.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "wifi_sync.h"
#include "sync_protocol.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "dhcpserver/dhcpserver.h"
#include "mdns.h"
#include "nvs.h"
#include "nvs_flash.h"

static const char *TAG = "tn";
#define NVS_NS "trashnet"
#define UDP_PORT 5005
#define FAIL_BEFORE_PROV 4   /* ~15 s of failed connects, then the setup network appears (AP+STA) */
#define CAM_SETUP_TIMEOUT_US (20ULL * 1000000)

/* Dev convenience: a Wi-Fi to join when none is saved. EMPTY by default, so a fresh board opens the setup network
   (captive page, nothing to type in code). To restore the old behaviour build with
   -DDEFAULT_WIFI_SSID=\"MyWifi\" -DDEFAULT_WIFI_PASS=\"secret\". If the default cannot connect, the setup network shows up
   at http://192.168.4.1. */
#ifndef DEFAULT_WIFI_SSID
#define DEFAULT_WIFI_SSID ""
#define DEFAULT_WIFI_PASS ""
#endif

static const tn_cfg_t *g_cfg;
static char g_id[13], g_ip[16] = "0.0.0.0", g_key[33], g_server[96];
static volatile bool g_connected;
static int g_retry;
static esp_timer_handle_t g_reconnect;
static TaskHandle_t g_announce_task, g_heartbeat_task;
static httpd_handle_t g_prov;
static bool g_prov_only;
static bool g_dns_started;
static bool g_radio_started;
static bool g_manual_camera, g_cam_ap;
static esp_timer_handle_t g_cam_deadline;
ESP_EVENT_DEFINE_BASE(TN_CAMERA_SETUP);
static const char *g_camera_sync = "idle";

/* ---------- NVS ---------- */
esp_err_t tn_nvs_get_str(const char *key, char *out, size_t cap) {
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return ESP_FAIL;
    size_t n = cap;
    esp_err_t e = nvs_get_str(h, key, out, &n);
    nvs_close(h);
    return e;
}

esp_err_t tn_nvs_set_str(const char *key, const char *val) {
    nvs_handle_t h;
    esp_err_t e = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (e != ESP_OK) return e;
    e = val ? nvs_set_str(h, key, val) : nvs_erase_key(h, key);
    if (e == ESP_OK) e = nvs_commit(h);
    nvs_close(h);
    return e;
}

const char *tn_device_id(void) { return g_id; }
const char *tn_device_ip(void) { return g_ip; }
bool tn_wifi_connected(void) { return g_connected; }
bool tn_is_provisioning(void) { return g_prov_only; }

/* ---------- HTTP helpers ---------- */
bool tn_auth_ok(httpd_req_t *req) {
    if (!g_key[0]) return true;
    char v[40] = {0};
    if (httpd_req_get_hdr_value_str(req, "X-Key", v, sizeof v) == ESP_OK && strcmp(v, g_key) == 0) return true;
    tn_send_err(req, "401 Unauthorized", "unauthorized");
    return false;
}

esp_err_t tn_send_json(httpd_req_t *req, const char *json) {
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
    return httpd_resp_sendstr(req, json);
}

esp_err_t tn_send_err(httpd_req_t *req, const char *status, const char *msg) {
    char b[96];
    snprintf(b, sizeof b, "{\"error\":\"%s\"}", msg);
    httpd_resp_set_status(req, status);
    return tn_send_json(req, b);
}

int tn_read_body(httpd_req_t *req, char *buf, size_t cap) {
    size_t total = req->content_len;
    if (total == 0 || total >= cap) return total == 0 ? 0 : -1;
    size_t got = 0;
    while (got < total) {
        int r = httpd_req_recv(req, buf + got, total - got);
        if (r <= 0) return -1;
        got += r;
    }
    buf[got] = 0;
    return (int)got;
}

int tn_status_common(char *buf, size_t n) {
    wifi_ap_record_t ap;
    int rssi = esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? ap.rssi : 0;
    return snprintf(buf, n, "\"role\":\"%s\",\"id\":\"%s\",\"fw\":\"%s\",\"ip\":\"%s\",\"rssi\":%d,\"uptime\":%lld,\"heap\":%u,\"camera_sync\":\"%s\"",
                    g_cfg->role, g_id, TN_FW_VERSION, g_ip, rssi, (long long)(esp_timer_get_time() / 1000000),
                    (unsigned)esp_get_free_heap_size(), g_camera_sync);
}

esp_err_t tn_ota_handler(httpd_req_t *req) {
    if (!tn_auth_ok(req)) return ESP_OK;
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    esp_ota_handle_t h;
    if (!part || esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &h) != ESP_OK) return tn_send_err(req, "500 Internal Server Error", "ota_begin");
    static char chunk[1024];
    int left = req->content_len;
    while (left > 0) {
        int r = httpd_req_recv(req, chunk, left < (int)sizeof chunk ? left : (int)sizeof chunk);
        if (r == HTTPD_SOCK_ERR_TIMEOUT) continue;
        if (r <= 0 || esp_ota_write(h, chunk, r) != ESP_OK) { esp_ota_abort(h); return tn_send_err(req, "500 Internal Server Error", "ota_write"); }
        left -= r;
    }
    if (esp_ota_end(h) != ESP_OK || esp_ota_set_boot_partition(part) != ESP_OK) return tn_send_err(req, "500 Internal Server Error", "ota_end");
    tn_send_json(req, "{\"ok\":true}");
    vTaskDelay(pdMS_TO_TICKS(500));
    esp_restart();
    return ESP_OK;
}

/* ---------- Provisioning (SoftAP + ESP-NOW sync) ---------- */

static const char *primary_wifi_ssid(char saved[static 33]) {
    if (DEFAULT_WIFI_SSID[0]) return DEFAULT_WIFI_SSID;
    return tn_nvs_get_str("ssid", saved, 33) == ESP_OK && saved[0] ? saved : NULL;
}

static esp_err_t wifi_get(httpd_req_t *req) {
    char saved[33];
    const char *ssid = primary_wifi_ssid(saved);
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    if (!ssid) return tn_send_json(req, "null");
    cJSON *name = cJSON_CreateString(ssid);
    char *json = name ? cJSON_PrintUnformatted(name) : NULL;
    cJSON_Delete(name);
    if (!json) return tn_send_err(req, "500 Internal Server Error", "memory");
    esp_err_t err = tn_send_json(req, json);
    free(json);
    return err;
}

static esp_err_t wifi_post(httpd_req_t *req) {
    char body[448];
    if (tn_read_body(req, body, sizeof body) <= 0) return tn_send_err(req, "400 Bad Request", "body");
    cJSON *j = cJSON_Parse(body);
    bool sync = !strcmp(g_cfg->role, "actuator") && !cJSON_IsFalse(cJSON_GetObjectItem(j, "sync"));
    if (cJSON_IsTrue(cJSON_GetObjectItem(j, "primary"))) {
        cJSON_Delete(j);
        char saved[33];
        const char *pssid = primary_wifi_ssid(saved);
        if (!pssid) return tn_send_err(req, "400 Bad Request", "no_primary_wifi");
        if (DEFAULT_WIFI_SSID[0]) {
            /* With no saved SSID, startup loads the firmware's default network. */
            esp_err_t err = tn_nvs_set_str("ssid", NULL);
            if (err != ESP_OK && err != ESP_ERR_NVS_NOT_FOUND) {
                return tn_send_err(req, "500 Internal Server Error", "wifi_save");
            }
        }
    } else {
        const cJSON *ssid = cJSON_GetObjectItem(j, "ssid");
        if (!cJSON_IsString(ssid) || !ssid->valuestring[0]) {
            cJSON_Delete(j);
            return tn_send_err(req, "400 Bad Request", "ssid");
        }
        const cJSON *pass = cJSON_GetObjectItem(j, "pass"), *key = cJSON_GetObjectItem(j, "key"), *srv = cJSON_GetObjectItem(j, "server");
        const char *p = cJSON_IsString(pass) ? pass->valuestring : "";
        const char *k = cJSON_IsString(key) && key->valuestring[0] ? key->valuestring : NULL;
        const char *s = cJSON_IsString(srv) && srv->valuestring[0] ? srv->valuestring : NULL;
        if (strlen(ssid->valuestring) > 32 || strlen(p) > 64) {
            cJSON_Delete(j);
            return tn_send_err(req, "400 Bad Request", "wifi_length");
        }
        if (tn_nvs_set_str("ssid", ssid->valuestring) != ESP_OK || tn_nvs_set_str("pass", p) != ESP_OK) {
            cJSON_Delete(j);
            return tn_send_err(req, "500 Internal Server Error", "wifi_save");
        }
        if (k || strcmp(g_cfg->role, "cam")) tn_nvs_set_str("key", k);
        if (s || strcmp(g_cfg->role, "cam")) tn_nvs_set_str("server", s);
        cJSON_Delete(j);
    }
    if (!strcmp(g_cfg->role, "cam") && tn_nvs_set_str("manual_once", "1") != ESP_OK)
        return tn_send_err(req, "500 Internal Server Error", "manual_save");
    /* Legacy '0' (acknowledged) and missing values still allow sharing. */
    if (tn_nvs_set_str("sync_cam", sync ? "1" : "x") != ESP_OK)
        return tn_send_err(req, "500 Internal Server Error", "sync_save");
    char out[88];
    snprintf(out, sizeof out, "{\"ok\":true,\"id\":\"%s\",\"sync\":%s}", g_id, sync ? "true" : "false");
    tn_send_json(req, out);
    vTaskDelay(pdMS_TO_TICKS(400));
    esp_restart();
    return ESP_OK;
}

__attribute__((unused)) static esp_err_t wifi_reset_post(httpd_req_t *req) {
    if (!tn_auth_ok(req)) return ESP_OK;
    tn_nvs_set_str("ssid", NULL);
    tn_nvs_set_str("pass", NULL);
    tn_send_json(req, "{\"ok\":true}");
    vTaskDelay(pdMS_TO_TICKS(500));
    esp_restart();
    return ESP_OK;
}

static esp_err_t prov_info_get(httpd_req_t *req) {
    char b[256], c[200];
    tn_status_common(c, sizeof c);
    snprintf(b, sizeof b, "{%s,\"provisioning\":true}", c);
    return tn_send_json(req, b);
}

/* ---- provisioning page and nearby network scan ---- */
static esp_err_t prov_page_get(httpd_req_t *req) {
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_set_hdr(req, "Connection", "close");
    return httpd_resp_send(req, PROV_PAGE, sizeof PROV_PAGE - 1);
}

/* Scanning needs the STA interface, so the provisioning AP always runs as AP+STA. Strongest entry per SSID, max 20. */
static esp_err_t prov_scan_get(httpd_req_t *req) {
    wifi_scan_config_t sc = {
        .scan_type = WIFI_SCAN_TYPE_ACTIVE,
        .scan_time.active.min = 30,
        .scan_time.active.max = 85,
    };
    if (esp_wifi_scan_start(&sc, true) != ESP_OK) return tn_send_json(req, "[]");
    uint16_t n = 20;
    wifi_ap_record_t *rec = calloc(n, sizeof *rec);
    if (!rec) return tn_send_err(req, "500 Internal Server Error", "mem");
    esp_wifi_scan_get_ap_records(&n, rec);   /* sorted by signal, strongest first */
    cJSON *arr = cJSON_CreateArray();
    for (int i = 0; i < n; i++) {
        const char *ssid = (const char *)rec[i].ssid;
        if (!ssid[0]) continue;
        bool dup = false;
        for (int j = 0; j < i; j++) if (strcmp(ssid, (const char *)rec[j].ssid) == 0) { dup = true; break; }
        if (dup) continue;
        cJSON *o = cJSON_CreateObject();
        cJSON_AddStringToObject(o, "ssid", ssid);
        cJSON_AddNumberToObject(o, "rssi", rec[i].rssi);
        cJSON_AddBoolToObject(o, "lock", rec[i].authmode != WIFI_AUTH_OPEN);
        cJSON_AddItemToArray(arr, o);
    }
    free(rec);
    char *txt = cJSON_PrintUnformatted(arr);
    cJSON_Delete(arr);
    if (!txt) return tn_send_err(req, "500 Internal Server Error", "mem");
    esp_err_t e = tn_send_json(req, txt);
    free(txt);
    return e;
}

/* Captive portal: any unknown URL (phones probe /generate_204, /hotspot-detect.html ...) goes to the page. */
static esp_err_t prov_redirect(httpd_req_t *req, httpd_err_code_t err) {
    httpd_resp_set_status(req, "302 Found");
    httpd_resp_set_hdr(req, "Location", "http://192.168.4.1/");
    httpd_resp_set_hdr(req, "Connection", "close");
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    static const char rdr[] = "<!DOCTYPE html><html><head><meta http-equiv=\"refresh\" content=\"0;url=http://192.168.4.1/\"></head><body>Redirecting to <a href=\"http://192.168.4.1/\">TrashNet WiFi Setup</a>...</body></html>";
    return httpd_resp_send(req, rdr, sizeof(rdr) - 1);
}

/* Tiny DNS server: answers every A query with the AP address so the phone opens the page by itself. */
static void dns_task(void *arg) {
    int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(53), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (s < 0 || bind(s, (struct sockaddr *)&a, sizeof a) < 0) { ESP_LOGW(TAG, "dns: bind failed"); vTaskDelete(NULL); return; }
    ESP_LOGI(TAG, "DNS captive portal server active on port 53");
    uint8_t buf[256];
    for (;;) {
        struct sockaddr_in from;
        socklen_t fl = sizeof from;
        int n = recvfrom(s, buf, sizeof buf - 16, 0, (struct sockaddr *)&from, &fl);
        if ((g_cam_deadline && g_connected) || n < 17 || (buf[2] & 0x80)) continue;
        int i = 12;
        while (i < n && buf[i]) i += buf[i] + 1;                  /* skip the question name */
        if (i + 5 > n) continue;
        int qend = i + 5;                                         /* name end + type(2) + class(2) */
        bool is_a = buf[i + 1] == 0 && (buf[i + 2] == 1 || buf[i + 2] == 255);
        buf[2] = 0x84; buf[3] = 0x00;                             /* response, Authoritative Answer, No Error */
        buf[4] = 0; buf[5] = 1;                                   /* one question */
        buf[6] = 0; buf[7] = is_a ? 1 : 0;                        /* answers: A only, nothing for AAAA etc. */
        buf[8] = buf[9] = buf[10] = buf[11] = 0;
        int len = qend;
        if (is_a) {
            static const uint8_t ans[] = {0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4, 192, 168, 4, 1};
            memcpy(buf + len, ans, sizeof ans);
            len += sizeof ans;
        }
        sendto(s, buf, len, 0, (struct sockaddr *)&from, fl);
    }
}

void tn_prov_register_routes(httpd_handle_t server) {
    if (!server) return;
    httpd_uri_t wifi = {.uri = "/wifi", .method = HTTP_GET, .handler = wifi_get};
    httpd_uri_t post = {.uri = "/wifi", .method = HTTP_POST, .handler = wifi_post};
    httpd_uri_t page = {.uri = "/", .method = HTTP_GET, .handler = prov_page_get};
    httpd_uri_t scan = {.uri = "/scan", .method = HTTP_GET, .handler = prov_scan_get};
    httpd_register_uri_handler(server, &wifi);
    httpd_register_uri_handler(server, &post);
    httpd_register_uri_handler(server, &scan);
    httpd_register_uri_handler(server, &page);
    httpd_register_err_handler(server, HTTPD_404_NOT_FOUND, prov_redirect);
}

/* Dedicated provisioning server when in setup mode (!with_sta). */
static void start_prov_server(void) {
    if (g_prov) return;
    httpd_config_t c = HTTPD_DEFAULT_CONFIG();
    c.server_port = 80;
    c.ctrl_port = 32769;
    c.stack_size = 6144;
    c.max_uri_handlers = 8;
    c.lru_purge_enable = true;
    if (httpd_start(&g_prov, &c) != ESP_OK) return;
    httpd_uri_t info = {.uri = "/status", .method = HTTP_GET, .handler = prov_info_get};
    httpd_register_uri_handler(g_prov, &info);
    tn_prov_register_routes(g_prov);
}

/* Captive portal needs the DHCP server to hand out the AP itself as DNS and Captive Portal URI (Option 114). */
static void captive_dhcp(esp_netif_t *ap_if) {
    if (!ap_if) return;
    esp_netif_ip_info_t ip;
    if (esp_netif_get_ip_info(ap_if, &ip) != ESP_OK) return;
    esp_netif_dns_info_t dns = {0};
    dns.ip.type = ESP_IPADDR_TYPE_V4;
    dns.ip.u_addr.ip4.addr = ip.ip.addr;
    dhcps_offer_t offer = OFFER_DNS;
    char uri[] = "http://192.168.4.1/";
    esp_netif_dhcps_stop(ap_if);
    esp_netif_set_dns_info(ap_if, ESP_NETIF_DNS_MAIN, &dns);
    esp_netif_dhcps_option(ap_if, ESP_NETIF_OP_SET, ESP_NETIF_DOMAIN_NAME_SERVER, &offer, sizeof offer);
    esp_netif_dhcps_option(ap_if, ESP_NETIF_OP_SET, ESP_NETIF_CAPTIVEPORTAL_URI, uri, strlen(uri));
    esp_netif_dhcps_start(ap_if);
}

static void start_softap(bool with_sta) {
    esp_netif_t *ap_if = esp_netif_get_handle_from_ifkey("WIFI_AP_DEF");
    if (!ap_if) ap_if = esp_netif_create_default_wifi_ap();
    wifi_config_t ap = {0};
    snprintf((char *)ap.ap.ssid, sizeof ap.ap.ssid, "TrashNet-%s-%s", g_cfg->role_upper, g_id + 8);
    ap.ap.ssid_len = strlen((char *)ap.ap.ssid);
    ap.ap.channel = 1;
    ap.ap.max_connection = 4;
    ap.ap.authmode = WIFI_AUTH_OPEN;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_APSTA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap));
    if (!g_radio_started) {
        ESP_ERROR_CHECK(esp_wifi_start());
        g_radio_started = true;
    }
    captive_dhcp(ap_if);                  /* DHCP Option 114 + DNS -> this board */
    if (!strcmp(g_cfg->role, "cam")) {
        g_cam_ap = true;
        if (camera_accepts_sync(g_manual_camera, false)) wifi_sync_listen();
    }
    if (!g_dns_started) {
        g_dns_started = true;
        xTaskCreate(dns_task, "tn_dns", 3072, NULL, 3, NULL);
    }
    if (!with_sta) {
        start_prov_server();
        if (g_prov) esp_ota_mark_app_valid_cancel_rollback();
    }
    ESP_LOGW(TAG, "provisioning AP: %s -> open http://192.168.4.1", ap.ap.ssid);
}

/* ---------- STA ---------- */
static void camera_deadline(void *arg) {
    /* Serialize AP changes with disconnect / got-IP on the Wi-Fi event loop. */
    if (esp_event_post(TN_CAMERA_SETUP, 0, NULL, 0, 0) != ESP_OK)
        esp_timer_start_once(g_cam_deadline, 1000000);
}

static void reconnect_wifi(void *arg) {
    if (!g_connected) {
        if (g_cam_deadline && wifi_sync_setup_client()) {
            esp_timer_start_once(g_reconnect, 2000000);
            return;
        }
        esp_err_t err = esp_wifi_connect();
        if (err != ESP_OK && !g_connected) {
            ESP_LOGW(TAG, "Wi-Fi connect: %s", esp_err_to_name(err));
            esp_timer_start_once(g_reconnect, 2000000);
        }
    }
}

static void camera_saved(void) {
    g_camera_sync = "saved";
    ESP_LOGI(TAG, "Camera confirmed saved Wi-Fi");
}

static void send_wifi_task(void *arg) {
    char ssid[33] = {0}, pass[65] = {0};
    bool saved = tn_nvs_get_str("ssid", ssid, sizeof ssid) == ESP_OK &&
                 tn_nvs_get_str("pass", pass, sizeof pass) == ESP_OK && wifi_sync_send(ssid, pass);
    g_camera_sync = saved ? "saved" : "unconfirmed";
    ESP_LOGI(TAG, "Camera Wi-Fi sync: %s", g_camera_sync);
    wifi_sync_serve(camera_saved);
    reconnect_wifi(NULL);
    vTaskDelete(NULL);
}

static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == TN_CAMERA_SETUP) {
        if (camera_needs_ap(g_connected, g_cam_ap, g_retry, true)) start_softap(true);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        g_connected = false;
        strcpy(g_ip, "0.0.0.0");
        int delay = 500 << (g_retry < 4 ? g_retry : 4);
        ESP_LOGW(TAG, "Wi-Fi disconnected reason=%u retry in %d ms",
                 (unsigned)((wifi_event_sta_disconnected_t *)data)->reason, delay);
        g_retry++;
        if (g_cam_deadline) {
            if (!g_cam_ap && !esp_timer_is_active(g_cam_deadline))
                esp_timer_start_once(g_cam_deadline, CAM_SETUP_TIMEOUT_US);
            if (camera_needs_ap(false, g_cam_ap, g_retry, false)) start_softap(true);
        } else if (g_retry == FAIL_BEFORE_PROV) start_softap(true);
        esp_timer_stop(g_reconnect);
        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_timer_start_once(g_reconnect, delay * 1000ULL));
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = data;
        snprintf(g_ip, sizeof g_ip, IPSTR, IP2STR(&e->ip_info.ip));
        g_connected = true;
        if (g_cam_deadline) {
            esp_timer_stop(g_cam_deadline);
            if (g_cam_ap && esp_wifi_set_mode(WIFI_MODE_STA) == ESP_OK) g_cam_ap = false;
        }
        esp_timer_stop(g_reconnect);
        if (g_announce_task) xTaskNotifyGive(g_announce_task);
        if (g_heartbeat_task) xTaskNotifyGive(g_heartbeat_task);
        g_retry = 0;
        ESP_LOGI(TAG, "ip %s", g_ip);
    }
}

/* ---------- Discovery + heartbeat ---------- */
static bool find_server(char *url, size_t cap) {
    if (g_server[0]) { snprintf(url, cap, "%s", g_server); return true; }
    mdns_result_t *r = NULL;
    if (mdns_query_ptr("_trashnet-server", "_tcp", 1500, 1, &r) != ESP_OK || !r) return false;
    bool ok = false;
    for (mdns_ip_addr_t *a = r->addr; a; a = a->next) {
        if (a->addr.type == ESP_IPADDR_TYPE_V4) {
            snprintf(url, cap, "http://" IPSTR ":%u", IP2STR(&a->addr.u_addr.ip4), r->port);
            ok = true;
            break;
        }
    }
    mdns_query_results_free(r);
    return ok;
}

static void announce_task(void *arg) {
    int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    int yes = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &yes, sizeof yes);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(UDP_PORT), .sin_addr.s_addr = htonl(INADDR_BROADCAST)};
    for (;;) {
        if (g_connected) {
            char msg[80];
            int n = snprintf(msg, sizeof msg, "TRASHNET:%s:http://%s", g_cfg->role_upper, g_ip);
            sendto(sock, msg, n, 0, (struct sockaddr *)&to, sizeof to);
        }
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(10000));
    }
}

static void heartbeat_task(void *arg) {
    static char body[416], url[128], base[100], extra[200];
    for (;; ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(15000))) {
        if (!g_connected || !find_server(base, sizeof base)) continue;
        int n = 0;
        char c[200];
        tn_status_common(c, sizeof c);
        extra[0] = 0;
        if (g_cfg->status_extra) g_cfg->status_extra(extra, sizeof extra);
        n = snprintf(body, sizeof body, "{%s%s}", c, extra);
        if (n < 0 || n >= (int)sizeof body) continue;
        snprintf(url, sizeof url, "%s/api/v1/devices/heartbeat", base);
        esp_http_client_config_t hc = {.url = url, .method = HTTP_METHOD_POST, .timeout_ms = 3000};
        esp_http_client_handle_t cl = esp_http_client_init(&hc);
        if (!cl) continue;
        esp_http_client_set_header(cl, "Content-Type", "application/json");
        esp_http_client_set_post_field(cl, body, n);
        esp_http_client_perform(cl);
        esp_http_client_cleanup(cl);
    }
}

static void reset_button_task(void *arg) {
    int pin = g_cfg->reset_gpio, held = 0;
    gpio_config_t io = {.pin_bit_mask = 1ULL << pin, .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    gpio_config(&io);
    for (;;) {
        held = gpio_get_level(pin) == 0 ? held + 1 : 0;
        if (held >= 50) {  /* Wait for BOOT release before resetting GPIO0. */
            ESP_LOGI(TAG, "Release BOOT to open Wi-Fi setup once");
            while (gpio_get_level(pin) == 0) vTaskDelay(pdMS_TO_TICKS(100));
            if (tn_nvs_set_str("setup_once", "1") != ESP_OK) continue;
            esp_restart();
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

void tn_common_start(const tn_cfg_t *cfg) {
    g_cfg = cfg;
    esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) { nvs_flash_erase(); nvs_flash_init(); }
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(g_id, sizeof g_id, "%02x%02x%02x%02x%02x%02x", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    tn_nvs_get_str("key", g_key, sizeof g_key);
    tn_nvs_get_str("server", g_server, sizeof g_server);

    esp_netif_init();
    esp_event_loop_create_default();
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t wc = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&wc));
    esp_wifi_set_ps(WIFI_PS_NONE);  /* lower latency, steadier MJPEG */

    const bool camera = !strcmp(cfg->role, "cam");
    char setup[2] = {0};
    if (!camera && tn_nvs_get_str("setup_once", setup, sizeof setup) == ESP_OK && setup[0] == '1') {
        tn_nvs_set_str("setup_once", NULL);
        g_prov_only = true;
        start_softap(false);
        return;
    }
    if (camera) {
        g_manual_camera = tn_nvs_get_str("manual_once", setup, sizeof setup) == ESP_OK && setup[0] == '1';
        if (g_manual_camera) tn_nvs_set_str("manual_once", NULL);
        ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
        ESP_ERROR_CHECK(esp_wifi_start());
        g_radio_started = true;
        if (camera_accepts_sync(g_manual_camera, false)) wifi_sync_request();
    }
    char ssid[33] = {0}, pass[65] = {0};
    if (tn_nvs_get_str("ssid", ssid, sizeof ssid) != ESP_OK || !ssid[0]) {
        if (DEFAULT_WIFI_SSID[0] != '\0') {
            strlcpy(ssid, DEFAULT_WIFI_SSID, sizeof ssid);
            strlcpy(pass, DEFAULT_WIFI_PASS, sizeof pass);
            tn_nvs_set_str("ssid", ssid);
            tn_nvs_set_str("pass", pass);
            ESP_LOGI(TAG, "initialized with default Wi-Fi: %s", ssid);
        } else {
            g_prov_only = true;
            start_softap(false);
            ESP_LOGW(TAG, "no credentials: open the setup page at http://192.168.4.1");
            return;
        }
    }
    tn_nvs_get_str("pass", pass, sizeof pass);
    char preference[2] = {0};
    tn_nvs_get_str("sync_cam", preference, sizeof preference);
    const bool share = sync_enabled(camera, preference[0]);
    const esp_timer_create_args_t retry = {.callback = reconnect_wifi, .name = "wifi_retry"};
    ESP_ERROR_CHECK(esp_timer_create(&retry, &g_reconnect));
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_wifi, NULL);
    wifi_config_t sta = {0};
    sta.sta.scan_method = WIFI_FAST_SCAN;
    memcpy(sta.sta.ssid, ssid, sizeof sta.sta.ssid);
    memcpy(sta.sta.password, pass, sizeof sta.sta.password);
    if (!camera) ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &sta));
    if (!g_radio_started) {
        ESP_ERROR_CHECK(esp_wifi_start());
        g_radio_started = true;
    }
    if (camera) {
        const esp_timer_create_args_t deadline = {.callback = camera_deadline, .name = "cam_setup"};
        ESP_ERROR_CHECK(esp_timer_create(&deadline, &g_cam_deadline));
        ESP_ERROR_CHECK(esp_event_handler_register(TN_CAMERA_SETUP, 0, on_wifi, NULL));
        ESP_ERROR_CHECK(esp_timer_start_once(g_cam_deadline, CAM_SETUP_TIMEOUT_US));
        if (camera_accepts_sync(g_manual_camera, false)) wifi_sync_listen();
    }
    /* A camera powered first may already have finished requesting credentials.
       Offer them on every actuator boot, even after an earlier acknowledgement. */
    bool sending = share && xTaskCreate(send_wifi_task, "tn_send", 5120, NULL, 3, NULL) == pdPASS;
    if (!sending) {
        if (share) wifi_sync_serve(camera_saved);
        reconnect_wifi(NULL);
    }

    char host[32];
    snprintf(host, sizeof host, "trashnet-%s", g_cfg->role);
    mdns_init();
    mdns_hostname_set(host);
    mdns_instance_name_set(host);
    mdns_txt_item_t txt[] = {{"role", g_cfg->role}, {"id", g_id}, {"fw", TN_FW_VERSION}, {"api", "1"}};
    mdns_service_add(host, "_trashnet", "_tcp", 80, txt, 4);

    xTaskCreate(announce_task, "tn_udp", 3072, NULL, 3, &g_announce_task);
    xTaskCreate(heartbeat_task, "tn_hb", 5120, NULL, 3, &g_heartbeat_task);
    if (g_cfg->reset_gpio >= 0) xTaskCreate(reset_button_task, "tn_btn", 2048, NULL, 2, NULL);
}
