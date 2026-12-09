#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../main/panel_logic.h"

static panel_in_t base(void) {
    panel_in_t in;
    memset(&in, 0, sizeof in);
    in.booted = true; in.cb1_valid = true; in.lid_bin = 3; in.now_ms = 100000;
    in.scale_ok = true; in.weight_g10 = 0;
    return in;
}

static panel_out_t run(const panel_in_t *in) {
    panel_out_t o;
    panel_compose(in, &o);
    for (int r = 0; r < 2; r++) assert(strlen(o.line[r]) == PANEL_COLS);   /* always exactly 16: no leftovers on the LCD */
    return o;
}

static int is(const panel_out_t *o, int row, const char *want) {   /* compare ignoring trailing spaces */
    char b[PANEL_COLS + 1];
    memcpy(b, o->line[row], sizeof b);
    for (int i = PANEL_COLS - 1; i >= 0 && b[i] == ' '; i--) b[i] = 0;
    if (strcmp(b, want)) printf("row %d: '%s' != '%s'\n", row, b, want);
    return strcmp(b, want) == 0;
}

int main(void) {
    panel_in_t in = base();
    panel_out_t o;

    in.booted = false;                                   /* power on */
    o = run(&in);
    assert(is(&o, 0, "TrashNet") && is(&o, 1, "Dang khoi dong..") && o.green == LED_BLINK && o.red == LED_OFF);

    in = base(); in.provisioning = true; in.booted = false; strcpy(in.ap_line, "..ACTUATOR-ab12");
    o = run(&in);
    assert(is(&o, 0, "Chua co WiFi") && is(&o, 1, "..ACTUATOR-ab12"));

    in = base();                                         /* ready / idle: Welcome + live weight */
    o = run(&in);
    assert(is(&o, 0, "Welcome") && is(&o, 1, "Can nang: 0 g") && o.green == LED_ON && o.red == LED_OFF);

    in = base(); in.scale_ok = false;                    /* no HX711 reading yet */
    o = run(&in);
    assert(is(&o, 0, "Welcome") && is(&o, 1, "Can nang: -- g"));

    in = base(); in.cb1_valid = false;                   /* no CB1 reading yet */
    o = run(&in);
    assert(o.green == LED_BLINK && o.red == LED_OFF);

    /* sort jobs: top line shows bin 1..4, bottom line stays fixed on live weight */
    const char *names[5] = {"", "Giay -> Ngan 1", "Thuy tinh->Ngan2", "Rac khac->Ngan 3", "Nhua -> Ngan 4"};
    for (int b = 1; b <= 4; b++) {
        in = base(); in.msg.mode = PM_SORT; in.msg.bin = b; in.weight_g10 = 1249;   /* 124.9 g -> 125 g */
        o = run(&in);
        assert(is(&o, 0, names[b]) && is(&o, 1, "Can nang: 125 g"));
    }

    in = base(); in.msg.mode = PM_SORT; in.msg.bin = 2; in.weight_g10 = 50000;     /* 5000 g fits 16 cols */
    in.msg.done_ms = in.now_ms - 1000;                   /* stays on bin name for 5 s, then back to Welcome */
    o = run(&in);
    assert(is(&o, 0, "Thuy tinh->Ngan2") && is(&o, 1, "Can nang: 5000 g"));
    in.now_ms = in.msg.done_ms + PANEL_HOLD_DONE_MS;
    o = run(&in);
    assert(is(&o, 0, "Welcome") && is(&o, 1, "Can nang: 5000 g"));

    in = base(); in.msg.mode = PM_LID; in.weight_g10 = 250;   /* hand over CB2 */
    o = run(&in);
    assert(is(&o, 0, "Mo nap ngan 3") && is(&o, 1, "Can nang: 25 g"));

    in = base(); in.msg.mode = PM_MANUAL; strcpy(in.msg.text, "Quay ngan 2"); in.weight_g10 = 100;
    o = run(&in);
    assert(is(&o, 0, "Quay ngan 2") && is(&o, 1, "Can nang: 10 g"));

    /* full warnings: line 1 shows full when idle, line 2 stays fixed on weight */
    in = base(); in.full[3] = true; in.weight_g10 = 3000;
    o = run(&in);
    assert(is(&o, 0, "NGAN 3 DAY! Do") && is(&o, 1, "Can nang: 300 g") && o.red == LED_ON && o.green == LED_OFF);

    in = base(); in.full[2] = true;                      /* scale bin full: LCD yes, LED no (no LED for bin 2) */
    o = run(&in);
    assert(is(&o, 0, "NGAN 2 DAY! Do") && is(&o, 1, "Can nang: 0 g") && o.green == LED_ON && o.red == LED_OFF);

    in = base(); in.full[2] = in.full[3] = true;
    o = run(&in);
    assert(is(&o, 0, "NGAN 2,3 DAY!") && o.red == LED_ON);

    in = base(); in.full[3] = true; in.msg.mode = PM_SORT; in.msg.bin = 3;   /* sorting bin still shown on line 1 */
    o = run(&in);
    assert(is(&o, 0, "Rac khac->Ngan 3") && is(&o, 1, "Can nang: 0 g"));

    /* faults */
    in = base(); in.tray_error = true; in.weight_g10 = 500;
    o = run(&in);
    assert(is(&o, 0, "Loi mam xoay") && is(&o, 1, "Can nang: 50 g") && o.red == LED_BLINK && o.green == LED_OFF);

    in = base(); in.cb1_fault = true;
    o = run(&in);
    assert(o.red == LED_BLINK && o.green == LED_OFF && is(&o, 0, "Welcome") && is(&o, 1, "Can nang: 0 g"));

    /* a lid bin outside 1..4 must not crash or light the red LED */
    in = base(); in.lid_bin = 0; in.full[1] = true;
    o = run(&in);
    assert(o.green == LED_ON && o.red == LED_OFF);

    puts("panel_logic: all tests passed");
    return 0;
}
