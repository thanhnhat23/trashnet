#pragma once
/* Front panel: 16x2 LCD + green/red LED for the lid bin. Own low-priority task, never called from the servo/sensor tasks. */
void panel_start(void);                              /* call first thing in app_main: "Dang khoi dong.." appears at power-on */
void panel_set_provisioning(const char *ap_line);    /* no Wi-Fi: show how to find the setup network (ap_line <= 16 chars) */
void panel_test(void);                               /* serial key w: sample text + both LEDs for ~4 s */
