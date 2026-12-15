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
#include "esp_now.h"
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

/* Dev convenience: a Wi-Fi to join when none is saved. EMPTY by default, so a fresh board opens the setup network
   (captive page, nothing to type in code). To restore the old behaviour build with
   -DDEFAULT_WIFI_SSID=\"MyWifi\" -DDEFAULT_WIFI_PASS=\"secret\". If the default cannot connect, the setup network shows up
   after ~15 s (page at http://192.168.4.1:8080). */
#ifndef DEFAULT_WIFI_SSID
#define DEFAULT_WIFI_SSID ""
#define DEFAULT_WIFI_PASS ""
#endif

static const tn_cfg_t *g_cfg;
static char g_id[13], g_ip[16] = "0.0.0.0", g_key[33], g_server[96];
static volatile bool g_connected;
static int g_retry;
static httpd_handle_t g_prov;
static bool g_prov_only;
static bool g_dns_started;
static bool g_espnow_ready;
static volatile bool g_sync_pending;

/* ESP-NOW Wi-Fi sync packet (235 bytes <= 250-byte ESP-NOW limit). */
typedef struct __attribute__((packed)) {
    char magic[8];    /* "TNWIFI1" */
    char ssid[33];
    char pass[65];
    char server[96];
    char key[33];
} tn_espnow_wifi_t;
static tn_espnow_wifi_t g_sync_pkt;
static const uint8_t BCAST_MAC[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};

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
    return snprintf(buf, n, "\"role\":\"%s\",\"id\":\"%s\",\"fw\":\"%s\",\"ip\":\"%s\",\"rssi\":%d,\"uptime\":%lld,\"heap\":%u",
                    g_cfg->role, g_id, TN_FW_VERSION, g_ip, rssi, (long long)(esp_timer_get_time() / 1000000),
                    (unsigned)esp_get_free_heap_size());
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
static void espnow_apply_task(void *arg) {
    tn_espnow_wifi_t p = g_sync_pkt;
    p.ssid[sizeof p.ssid - 1] = 0;
    p.pass[sizeof p.pass - 1] = 0;
    p.server[sizeof p.server - 1] = 0;
    p.key[sizeof p.key - 1] = 0;
    tn_nvs_set_str("ssid", p.ssid);
    tn_nvs_set_str("pass", p.pass);
    if (p.server[0]) tn_nvs_set_str("server", p.server);
    if (p.key[0]) tn_nvs_set_str("key", p.key);
    ESP_LOGW(TAG, "ESP-NOW synced Wi-Fi '%s' from sibling board -> rebooting", p.ssid);
    vTaskDelay(pdMS_TO_TICKS(300));
    esp_restart();
}

static void on_espnow_recv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
    (void)info;
    if (g_sync_pending || len != (int)sizeof(tn_espnow_wifi_t)) return;
    const tn_espnow_wifi_t *p = (const tn_espnow_wifi_t *)data;
    if (memcmp(p->magic, "TNWIFI1", 8) != 0 || !p->ssid[0]) return;
    g_sync_pending = true;
    memcpy(&g_sync_pkt, p, sizeof g_sync_pkt);
    xTaskCreate(espnow_apply_task, "tn_esync", 3072, NULL, 4, NULL);
}

static void espnow_sync_init(wifi_interface_t ifidx) {
    if (!g_espnow_ready) {
        if (esp_now_init() != ESP_OK) return;
        esp_now_register_recv_cb(on_espnow_recv);
        g_espnow_ready = true;
    }
    if (!esp_now_is_peer_exist(BCAST_MAC)) {
        esp_now_peer_info_t peer = {0};
        memcpy(peer.peer_addr, BCAST_MAC, 6);
        peer.ifidx = ifidx;
        peer.channel = 0;
        peer.encrypt = false;
        esp_now_add_peer(&peer);
    } else {
        esp_now_peer_info_t peer = {0};
        memcpy(peer.peer_addr, BCAST_MAC, 6);
        peer.ifidx = ifidx;
        peer.channel = 0;
        peer.encrypt = false;
        esp_now_mod_peer(&peer);
    }
    ESP_LOGI(TAG, "ESP-NOW Wi-Fi sync listening (if=%d)", (int)ifidx);
}

static void espnow_broadcast_wifi(const char *ssid, const char *pass, const char *server, const char *key) {
    if (!ssid || !ssid[0]) return;
    wifi_mode_t mode = WIFI_MODE_NULL;
    esp_wifi_get_mode(&mode);
    wifi_interface_t ifidx = (mode == WIFI_MODE_AP || mode == WIFI_MODE_APSTA) ? WIFI_IF_AP : WIFI_IF_STA;
    espnow_sync_init(ifidx);
    if (!g_espnow_ready) return;
    tn_espnow_wifi_t pkt = {0};
    memcpy(pkt.magic, "TNWIFI1", 8);
    strlcpy(pkt.ssid, ssid, sizeof pkt.ssid);
    if (pass) strlcpy(pkt.pass, pass, sizeof pkt.pass);
    if (server) strlcpy(pkt.server, server, sizeof pkt.server);
    if (key) strlcpy(pkt.key, key, sizeof pkt.key);
    /* Sweep channels 1..13 so the sibling board receives it whether in SoftAP (ch 1) or STA (any router channel). */
    for (uint8_t ch = 1; ch <= 13; ch++) {
        esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE);
        esp_now_send(BCAST_MAC, (const uint8_t *)&pkt, sizeof pkt);
        vTaskDelay(pdMS_TO_TICKS(15));
        esp_now_send(BCAST_MAC, (const uint8_t *)&pkt, sizeof pkt);
        vTaskDelay(pdMS_TO_TICKS(15));
    }
    ESP_LOGI(TAG, "ESP-NOW broadcast Wi-Fi '%s' across ch 1..13", pkt.ssid);
}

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
    char sync_ssid[33] = {0}, sync_pass[65] = {0}, sync_srv[96] = {0}, sync_key[33] = {0};
    if (cJSON_IsTrue(cJSON_GetObjectItem(j, "primary"))) {
        cJSON_Delete(j);
        char saved[33];
        const char *pssid = primary_wifi_ssid(saved);
        if (!pssid) return tn_send_err(req, "400 Bad Request", "no_primary_wifi");
        strlcpy(sync_ssid, pssid, sizeof sync_ssid);
        if (DEFAULT_WIFI_SSID[0]) {
            strlcpy(sync_pass, DEFAULT_WIFI_PASS, sizeof sync_pass);
            /* With no saved SSID, startup loads the firmware's default network. */
            esp_err_t err = tn_nvs_set_str("ssid", NULL);
            if (err != ESP_OK && err != ESP_ERR_NVS_NOT_FOUND) {
                return tn_send_err(req, "500 Internal Server Error", "wifi_save");
            }
        } else {
            tn_nvs_get_str("pass", sync_pass, sizeof sync_pass);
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
        tn_nvs_set_str("ssid", ssid->valuestring);
        tn_nvs_set_str("pass", p);
        tn_nvs_set_str("key", k);
        tn_nvs_set_str("server", s);
        strlcpy(sync_ssid, ssid->valuestring, sizeof sync_ssid);
        strlcpy(sync_pass, p, sizeof sync_pass);
        if (s) strlcpy(sync_srv, s, sizeof sync_srv);
        if (k) strlcpy(sync_key, k, sizeof sync_key);
        cJSON_Delete(j);
    }
    char out[64];
    snprintf(out, sizeof out, "{\"ok\":true,\"id\":\"%s\"}", g_id);
    tn_send_json(req, out);
    espnow_broadcast_wifi(sync_ssid, sync_pass, sync_srv, sync_key);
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
    char b[160], c[96];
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
        .scan_time.active.min = 50,
        .scan_time.active.max = 120,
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
        if (n < 17 || (buf[2] & 0x80)) continue;                 /* too short, or not a query */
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
    esp_wifi_set_mode(WIFI_MODE_APSTA);   /* AP+STA in both cases: the STA side is needed to scan for networks */
    esp_wifi_set_config(WIFI_IF_AP, &ap);
    esp_wifi_start();                     /* no-op when already started (fallback case) */
    captive_dhcp(ap_if);                  /* DHCP Option 114 + DNS -> this board */
    espnow_sync_init(WIFI_IF_AP);         /* listen for Wi-Fi credentials synced from sibling board */
    if (!g_dns_started) {
        g_dns_started = true;
        xTaskCreate(dns_task, "tn_dns", 3072, NULL, 3, NULL);
    }
    if (!with_sta) {
        start_prov_server();
    }
    ESP_LOGW(TAG, "provisioning AP: %s -> open http://192.168.4.1", ap.ap.ssid);
}

/* ---------- STA ---------- */
static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        g_connected = false;
        strcpy(g_ip, "0.0.0.0");
        int delay = 1000 << (g_retry < 5 ? g_retry : 5);  /* 1s .. 32s */
        if (delay > 30000) delay = 30000;
        g_retry++;
        if (g_retry == FAIL_BEFORE_PROV) start_softap(true);  /* let the user re-provision */
        vTaskDelay(pdMS_TO_TICKS(delay));
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = data;
        snprintf(g_ip, sizeof g_ip, IPSTR, IP2STR(&e->ip_info.ip));
        g_connected = true;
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
        vTaskDelay(pdMS_TO_TICKS(30000));
    }
}

static void heartbeat_task(void *arg) {
    static char body[320], url[128], base[100], extra[200];
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(15000));
        if (!g_connected || !find_server(base, sizeof base)) continue;
        int n = 0;
        char c[160];
        tn_status_common(c, sizeof c);
        extra[0] = 0;
        if (g_cfg->status_extra) g_cfg->status_extra(extra, sizeof extra);
        n = snprintf(body, sizeof body, "{%s%s}", c, extra);
        snprintf(url, sizeof url, "%s/api/v1/devices/heartbeat", base);
        esp_http_client_config_t hc = {.url = url, .method = HTTP_METHOD_POST, .timeout_ms = 3000};
        esp_http_client_handle_t cl = esp_http_client_init(&hc);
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
        if (held >= 50) {  /* 5 s */
            tn_nvs_set_str("ssid", NULL);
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
    esp_wifi_init(&wc);
    esp_wifi_set_ps(WIFI_PS_NONE);  /* lower latency, steadier MJPEG */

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
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_wifi, NULL);
    wifi_config_t sta = {0};
    strlcpy((char *)sta.sta.ssid, ssid, sizeof sta.sta.ssid);
    strlcpy((char *)sta.sta.password, pass, sizeof sta.sta.password);
    esp_wifi_set_mode(WIFI_MODE_STA);
    esp_wifi_set_config(WIFI_IF_STA, &sta);
    esp_wifi_start();
    espnow_sync_init(WIFI_IF_STA);        /* listen for Wi-Fi updates even while connected to an old router */

    char host[32];
    snprintf(host, sizeof host, "trashnet-%s", g_cfg->role);
    mdns_init();
    mdns_hostname_set(host);
    mdns_instance_name_set(host);
    mdns_txt_item_t txt[] = {{"role", g_cfg->role}, {"id", g_id}, {"fw", TN_FW_VERSION}, {"api", "1"}};
    mdns_service_add(host, "_trashnet", "_tcp", 80, txt, 4);

    xTaskCreate(announce_task, "tn_udp", 3072, NULL, 3, NULL);
    xTaskCreate(heartbeat_task, "tn_hb", 5120, NULL, 3, NULL);
    if (g_cfg->reset_gpio >= 0) xTaskCreate(reset_button_task, "tn_btn", 2048, NULL, 2, NULL);
}
