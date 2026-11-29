/* TrashNet actuator: tray (MG996R), dump arm (MG995), lid, two HC-SR04. */
#include <stdio.h>
#include <string.h>
#include "actuator.h"
#include "esp_ota_ops.h"
#include "panel.h"
#include "tn_common.h"

int actuator_status_extra(char *b, size_t n);
void http_api_start(void);
void console_start(void);

#ifdef CONFIG_TN_DEBUG_CONSOLE
#include <stdio.h>
#include "esp_log.h"
static void debug_banner(void) { ESP_LOGI("dbg", "debug console enabled"); }
#else
static void debug_banner(void) {}
#endif

void app_main(void) {
    static const tn_cfg_t cfg = {.role = "actuator", .role_upper = "ACTUATOR", .reset_gpio = 0, .status_extra = actuator_status_extra};
    panel_start();   /* first: "Dang khoi dong.." is on the LCD while Wi-Fi and the rest come up */
    tn_common_start(&cfg);
    if (tn_is_provisioning()) {
        const char *id = tn_device_id();
        char ap[17] = "";   /* the setup network is "TrashNet-ACTUATOR-<last 4 of the id>": show its tail */
        if (id && strlen(id) > 8) snprintf(ap, sizeof ap, "..ACTUATOR-%.4s", id + 8);
        panel_set_provisioning(ap);
        return;
    }
    act_start();
    http_api_start();
    console_start();
    debug_banner();
    esp_ota_mark_app_valid_cancel_rollback();
}
