#pragma once
#include <stdbool.h>

void wifi_sync_listen(void);
void wifi_sync_request(void);
void wifi_sync_serve(void (*on_saved)(void));
bool wifi_sync_send(const char *ssid, const char *pass);
