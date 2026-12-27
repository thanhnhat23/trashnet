#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum { HELLO = 1, CHALLENGE, SETTINGS, SAVED, REQUEST };
typedef struct {
    uint8_t kind, request[16], challenge[16];
    char ssid[33], pass[65];
} message_t;

/* Each exchange starts with a fresh request. The board responding to it
   adds its challenge, which must survive the rest of the exchange. */
static inline bool sync_accepts(const message_t *sent, const message_t *received) {
    if (memcmp(sent->request, received->request, sizeof sent->request)) return false;
    switch (sent->kind) {
        case HELLO: return received->kind == CHALLENGE;
        case REQUEST: return received->kind == SETTINGS;
        case CHALLENGE:
        case SETTINGS:
            return received->kind == (sent->kind == CHALLENGE ? SETTINGS : SAVED) &&
                   !memcmp(sent->challenge, received->challenge, sizeof sent->challenge);
        default: return false;
    }
}

static inline bool sync_valid_network(const message_t *msg) {
    return msg->kind == SETTINGS && msg->ssid[0] && !msg->ssid[32] && !msg->pass[64];
}

static inline bool sync_enabled(bool camera, char preference) {
    /* '0' is the old "already sent" flag. Only an explicit opt-out disables sharing. */
    return !camera && preference != 'x';
}

/* Only the first boot after a direct camera save bypasses the actuator. */
static inline bool camera_accepts_sync(bool manual_boot, bool setup_client) {
    return !manual_boot && !setup_client;
}

static inline bool camera_needs_ap(bool online, bool ap_active, int failures, bool expired) {
    return !online && !ap_active && (failures >= 4 || expired);
}
