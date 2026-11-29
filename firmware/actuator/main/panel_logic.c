#include "panel_logic.h"
#include <stdio.h>
#include <string.h>

/* Fixed names by bin, so the panel does not depend on the server. HD44780 has no Vietnamese accents: ASCII only. */
static const char *const BIN_NAME[5] = {"", "Giay", "Thuy tinh", "Rac khac", "Nhua"};

/* Copy s into a 16-column line: cut or pad with spaces, so no old character is left on the LCD. */
static void put(char *dst, const char *s) {
    int n = 0;
    while (n < PANEL_COLS && s[n]) { dst[n] = s[n]; n++; }
    while (n < PANEL_COLS) dst[n++] = ' ';
    dst[PANEL_COLS] = 0;
}

static void sort_line(char *o, int bin) {
    char b[48];
    if (bin < 1 || bin > 4) bin = 1;
    const char *nm = BIN_NAME[bin];
    int n = (int)strlen(nm);
    if (n + 4 + 6 <= PANEL_COLS) snprintf(b, sizeof b, "%s -> Ngan %d", nm, bin);
    else if (n + 2 + 6 <= PANEL_COLS) snprintf(b, sizeof b, "%s->Ngan %d", nm, bin);
    else snprintf(b, sizeof b, "%s->Ngan%d", nm, bin);
    put(o, b);
}

static bool full_line(const panel_in_t *in, char *o) {
    int list[4], n = 0;
    for (int b = 1; b <= 4; b++) if (in->full[b]) list[n++] = b;
    if (!n) return false;
    char b[48];
    if (n == 1) {
        snprintf(b, sizeof b, "NGAN %d DAY! Do", list[0]);
    } else {
        int p = snprintf(b, sizeof b, "NGAN ");
        for (int i = 0; i < n; i++) {
            if (i) p += snprintf(b + p, sizeof b - (size_t)p, ",%d", list[i]);
            else p += snprintf(b + p, sizeof b - (size_t)p, "%d", list[i]);
        }
        snprintf(b + p, sizeof b - (size_t)p, " DAY!");
    }
    put(o, b);
    return true;
}

void panel_compose(const panel_in_t *in, panel_out_t *o) {
    char b[48], full[PANEL_COLS + 1];
    memset(o, 0, sizeof *o);
    o->green = LED_OFF; o->red = LED_OFF;

    if (in->provisioning) {
        put(o->line[0], "Chua co WiFi");
        put(o->line[1], in->ap_line[0] ? in->ap_line : "Ket noi WiFi AP");
        o->green = LED_BLINK;
        return;
    }
    if (!in->booted) {
        put(o->line[0], "TrashNet");
        put(o->line[1], "Dang khoi dong..");
        o->green = LED_BLINK;
        return;
    }

    const tn_panel_msg_t *m = &in->msg;
    bool sort = m->mode == PM_SORT && (m->done_ms == 0 || in->now_ms - m->done_ms < PANEL_HOLD_DONE_MS);
    bool has_full = full_line(in, full);

    if (in->tray_error) put(o->line[0], "Loi mam xoay");
    else if (sort) sort_line(o->line[0], m->bin);
    else if (m->mode == PM_LID) {
        snprintf(b, sizeof b, "Mo nap ngan %d", in->lid_bin >= 1 && in->lid_bin <= 4 ? in->lid_bin : 3);
        put(o->line[0], b);
    } else if (m->mode == PM_MANUAL) put(o->line[0], "Dieu khien tay");
    else put(o->line[0], "Phan loai rac");

    if (has_full) memcpy(o->line[1], full, sizeof full);              /* a full bin always wins line 2 */
    else if (in->tray_error) put(o->line[1], "Can dat Home");
    else if (sort) {
        if (m->done_ms) put(o->line[1], "Xong!");
        else if (m->weighed) {
            snprintf(b, sizeof b, "Nang %d g", m->weight_g10 > 0 ? (m->weight_g10 + 5) / 10 : 0);
            put(o->line[1], b);
        } else put(o->line[1], "Dang xu ly...");
    } else if (m->mode == PM_LID) put(o->line[1], "Bo rac vao...");
    else if (m->mode == PM_MANUAL) put(o->line[1], m->text);
    else put(o->line[1], "San sang");

    if (in->tray_error || in->cb1_fault) o->red = LED_BLINK;
    else if (!in->cb1_valid) o->green = LED_BLINK;
    else if (in->lid_bin >= 1 && in->lid_bin <= 4 && in->full[in->lid_bin]) o->red = LED_ON;
    else o->green = LED_ON;
}
