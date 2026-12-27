/* Only Wi-Fi credentials cross boards. ESP-NOW broadcast has no link encryption,
   so authenticate and encrypt every packet before handing it to the radio. */
#include "wifi_sync.h"
#include "sync_protocol.h"
#include "wifi_pair_key.h"
#include "esp_log.h"
#include "esp_now.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "mbedtls/gcm.h"
#include "nvs.h"
#include <string.h>

static bool listener_started;
typedef struct {
    uint8_t magic[4], iv[12], tag[16], body[sizeof(message_t)];
} packet_t;
_Static_assert(sizeof(packet_t) <= ESP_NOW_MAX_DATA_LEN, "ESP-NOW packet too large");
static const uint8_t broadcast[6] = {255,255,255,255,255,255};
static QueueHandle_t inbox;

static void receive(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
    if (len == sizeof(packet_t) && !memcmp(data, "TNW2", 4))
        xQueueSend(inbox, data, 0);
}

static bool start_radio(void) {
    if (inbox) return true;
    inbox = xQueueCreate(4, sizeof(packet_t));
    if (!inbox || esp_now_init() != ESP_OK) goto fail;
    esp_now_peer_info_t peer = {.ifidx = WIFI_IF_STA, .channel = 0};
    memcpy(peer.peer_addr, broadcast, 6);
    if (esp_now_add_peer(&peer) == ESP_OK && esp_now_register_recv_cb(receive) == ESP_OK) return true;
    esp_now_deinit();
fail:
    if (inbox) vQueueDelete(inbox);
    inbox = NULL;
    return false;
}

static bool transmit(const message_t *msg) {
    packet_t p = {.magic = {'T','N','W','2'}};
    esp_fill_random(p.iv, sizeof p.iv);
    mbedtls_gcm_context ctx;
    mbedtls_gcm_init(&ctx);
    int rc = mbedtls_gcm_setkey(&ctx, MBEDTLS_CIPHER_ID_AES, pair_key, 256);
    if (!rc) rc = mbedtls_gcm_crypt_and_tag(&ctx, MBEDTLS_GCM_ENCRYPT, sizeof *msg,
        p.iv, sizeof p.iv, p.magic, sizeof p.magic, (const uint8_t *)msg, p.body, sizeof p.tag, p.tag);
    mbedtls_gcm_free(&ctx);
    return !rc && esp_now_send(broadcast, (uint8_t *)&p, sizeof p) == ESP_OK;
}

static bool read_message(message_t *msg, TickType_t timeout) {
    packet_t p;
    if (!xQueueReceive(inbox, &p, timeout)) return false;
    mbedtls_gcm_context ctx;
    mbedtls_gcm_init(&ctx);
    int rc = mbedtls_gcm_setkey(&ctx, MBEDTLS_CIPHER_ID_AES, pair_key, 256);
    if (!rc) rc = mbedtls_gcm_auth_decrypt(&ctx, sizeof *msg, p.iv, sizeof p.iv,
        p.magic, sizeof p.magic, p.tag, sizeof p.tag, p.body, (uint8_t *)msg);
    mbedtls_gcm_free(&ctx);
    return rc == 0;
}

static bool save_network(const message_t *msg, bool *changed) {
    nvs_handle_t h;
    if (!sync_valid_network(msg) ||
        nvs_open("trashnet", NVS_READWRITE, &h) != ESP_OK) return false;
    char ssid[33], pass[65];
    size_t sl = sizeof ssid, pl = sizeof pass;
    bool unchanged = nvs_get_str(h, "ssid", ssid, &sl) == ESP_OK &&
                     nvs_get_str(h, "pass", pass, &pl) == ESP_OK &&
                     !strcmp(ssid, msg->ssid) && !strcmp(pass, msg->pass);
    bool ok = unchanged || (nvs_set_str(h, "pass", msg->pass) == ESP_OK &&
              nvs_set_str(h, "ssid", msg->ssid) == ESP_OK && nvs_commit(h) == ESP_OK);
    nvs_close(h);
    if (changed) *changed = ok && !unchanged;
    return ok;
}

/* A late camera searches before starting its AP or joining any saved network.
   The actuator never leaves its router channel to answer. */
static void request_task(void *done) {
    message_t req = {.kind = REQUEST}, response;
    esp_fill_random(req.request, sizeof req.request);
    for (int round = 0; round < 2; ++round) {
        for (uint8_t ch = 1; ch <= 13; ++ch) {
            if (esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE) != ESP_OK) continue;
            if (!transmit(&req) || !read_message(&response, pdMS_TO_TICKS(60)) ||
                !sync_accepts(&req, &response) ||
                !save_network(&response, NULL)) continue;
            req.kind = SAVED;
            memcpy(req.challenge, response.challenge, sizeof req.challenge);
            for (int i = 0; i < 3; ++i) {
                transmit(&req);
                vTaskDelay(pdMS_TO_TICKS(35));
            }
            ESP_LOGI("sync", "received saved network from actuator on channel %d", ch);
            goto finish;
        }
    }
    ESP_LOGI("sync", "no paired actuator reply, using local settings");
finish:
    esp_wifi_set_channel(1, WIFI_SECOND_CHAN_NONE);
    xSemaphoreGive((SemaphoreHandle_t)done);
    vTaskDelete(NULL);
}

void wifi_sync_request(void) {
    if (!start_radio()) return;
    SemaphoreHandle_t done = xSemaphoreCreateBinary();
    if (!done) return;
    if (xTaskCreate(request_task, "wifi_ask", 5120, done, 3, NULL) == pdPASS)
        xSemaphoreTake(done, portMAX_DELAY);
    vSemaphoreDelete(done);
}

static void (*saved_callback)(void);

static void responder_task(void *arg) {
    message_t msg, reply = {0};
    for (;;) {
        if (!read_message(&msg, portMAX_DELAY)) continue;
        if (msg.kind == REQUEST) {
            nvs_handle_t h;
            if (nvs_open("trashnet", NVS_READONLY, &h) != ESP_OK) continue;
            size_t sl = sizeof reply.ssid, pl = sizeof reply.pass;
            reply = (message_t){.kind = SETTINGS};
            bool ready = nvs_get_str(h, "ssid", reply.ssid, &sl) == ESP_OK &&
                         nvs_get_str(h, "pass", reply.pass, &pl) == ESP_OK;
            nvs_close(h);
            if (!ready || !reply.ssid[0]) continue;
            memcpy(reply.request, msg.request, sizeof reply.request);
            esp_fill_random(reply.challenge, sizeof reply.challenge);
            transmit(&reply);
        } else if (sync_accepts(&reply, &msg)) {
            reply = (message_t){0};
            saved_callback();
        }
    }
}

void wifi_sync_serve(void (*on_saved)(void)) {
    if (listener_started) return;
    saved_callback = on_saved;
    listener_started = start_radio() && xTaskCreate(responder_task, "wifi_reply", 5120, NULL, 3, NULL) == pdPASS;
    if (!listener_started) ESP_LOGE("sync", "actuator responder unavailable");
}

bool wifi_sync_setup_client(void) {
    wifi_mode_t mode;
    wifi_sta_list_t clients;
    return esp_wifi_get_mode(&mode) == ESP_OK && mode == WIFI_MODE_APSTA &&
           esp_wifi_ap_get_sta_list(&clients) == ESP_OK && clients.num > 0;
}

static void camera_task(void *arg) {
    message_t msg, reply = {0};
    bool changed = false;
    for (;;) {
        if (!read_message(&msg, portMAX_DELAY)) continue;
        if (!camera_accepts_sync(false, wifi_sync_setup_client())) continue;
        if (msg.kind == HELLO) {
            reply.kind = CHALLENGE;
            memcpy(reply.request, msg.request, sizeof reply.request);
            esp_fill_random(reply.challenge, sizeof reply.challenge);
            transmit(&reply);
        } else if (sync_accepts(&reply, &msg) && save_network(&msg, &changed)) {
            reply.kind = SAVED;
            for (int i = 0; i < 3; ++i) {
                transmit(&reply);
                vTaskDelay(pdMS_TO_TICKS(45));
            }
            ESP_LOGI("sync", "camera Wi-Fi %s", changed ? "updated" : "already matches");
            if (changed) esp_restart();
        }
    }
}

void wifi_sync_listen(void) {
    if (listener_started) return;
    listener_started = start_radio() && xTaskCreate(camera_task, "wifi_sync", 5120, NULL, 3, NULL) == pdPASS;
    if (!listener_started) ESP_LOGE("sync", "camera listener unavailable");
}

/* Run before the actuator joins a router, with no AP clients attached. */
bool wifi_sync_send(const char *ssid, const char *pass) {
    if (!start_radio()) return false;
    message_t hello = {.kind = HELLO}, msg;
    esp_fill_random(hello.request, sizeof hello.request);
    for (int round = 0; round < 3; ++round) {
        for (uint8_t ch = 1; ch <= 13; ++ch) {
            if (esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE) != ESP_OK) continue;
            if (!transmit(&hello) || !read_message(&msg, pdMS_TO_TICKS(75)) ||
                !sync_accepts(&hello, &msg)) continue;
            message_t settings = msg;
            settings.kind = SETTINGS;
            strlcpy(settings.ssid, ssid, sizeof settings.ssid);
            strlcpy(settings.pass, pass, sizeof settings.pass);
            for (int retry = 0; retry < 3; ++retry) {
                if (transmit(&settings) && read_message(&msg, pdMS_TO_TICKS(160)) &&
                    sync_accepts(&settings, &msg)) return true;
            }
        }
    }
    return false;
}
