#include <assert.h>
#include <stdio.h>
#include "../sync_protocol.h"

int main(void) {
    for (int mask = 0; mask < 8; ++mask) {
        bool online = mask & 1, active = mask & 2, expired = mask & 4;
        assert(camera_needs_ap(online, active, 0, expired) == (mask == 4));
        assert(camera_needs_ap(online, active, 3, expired) == (mask == 4));
        assert(camera_needs_ap(online, active, 4, expired) == (!online && !active));
    }
    assert(camera_accepts_sync(false, false));
    assert(!camera_accepts_sync(true, false));
    assert(!camera_accepts_sync(false, true));
    assert(!camera_accepts_sync(true, true));
    message_t hello = {.kind = HELLO, .request = {42}};
    message_t challenge = {.kind = CHALLENGE, .request = {42}, .challenge = {17}};
    message_t settings = {.kind = SETTINGS, .request = {42}, .challenge = {17}, .ssid = "lab"};
    message_t saved = {.kind = SAVED, .request = {42}, .challenge = {17}};
    message_t request = {.kind = REQUEST, .request = {42}};
    // Camera first, including after a previously acknowledged sync.
    assert(sync_enabled(false, '0') && sync_enabled(false, '1') && sync_enabled(false, 0));
    assert(!sync_enabled(false, 'x') && !sync_enabled(true, '1'));
    assert(sync_accepts(&hello, &challenge));
    assert(sync_accepts(&challenge, &settings));
    assert(sync_accepts(&settings, &saved));
    // Actuator first, followed by a camera with no credentials.
    assert(sync_accepts(&request, &settings));
    assert(!sync_accepts(&request, &saved));
    assert(!sync_accepts(&saved, &settings));
    assert(!sync_accepts(&hello, &settings));
    assert(!sync_accepts(&challenge, &challenge));
    saved.challenge[15]++;
    assert(!sync_accepts(&settings, &saved));
    settings.request[0]++;
    assert(!sync_accepts(&request, &settings));
    assert(!sync_accepts(&challenge, &settings));
    assert(sync_valid_network(&settings));  // open Wi-Fi
    memset(settings.pass, 'a', 64);
    memset(settings.ssid, 'b', 32);
    assert(sync_valid_network(&settings));
    settings.pass[64] = 'a';
    assert(!sync_valid_network(&settings));
    settings.pass[64] = 0;
    settings.ssid[0] = 0;
    assert(!sync_valid_network(&settings));
    puts("sync_protocol OK");
}
