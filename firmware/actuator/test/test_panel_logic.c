#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../main/panel_logic.h"

static panel_in_t base(void) {
    panel_in_t in;
    memset(&in, 0, sizeof in);
    in.booted = true; in.cb1_valid = true; in.lid_bin = 3; in.now_ms = 100000;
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

    in = base();                                         /* ready */
    o = run(&in);
    assert(is(&o, 0, "Phan loai rac") && is(&o, 1, "San sang") && o.green == LED_ON && o.red == LED_OFF);

    in.cb1_valid = false;                                /* no CB1 reading yet */
    o = run(&in);
    assert(o.green == LED_BLINK && o.red == LED_OFF);

    /* sort jobs: all four lines of the table, each exactly 16 wide */
    const char *names[5] = {"", "Giay -> Ngan 1", "Thuy tinh->Ngan2", "Rac khac->Ngan 3", "Nhua -> Ngan 4"};
    for (int b = 1; b <= 4; b++) {
        in = base(); in.msg.mode = PM_SORT; in.msg.bin = b;
        o = run(&in);
        assert(is(&o, 0, names[b]) && is(&o, 1, "Dang xu ly..."));
    }
    in = base(); in.msg.mode = PM_SORT; in.msg.bin = 2; in.msg.weighed = true; in.msg.weight_g10 = 1249;   /* 124.9 g */
    o = run(&in);
    assert(is(&o, 0, "Thuy tinh->Ngan2") && is(&o, 1, "Nang 125 g"));

    in.msg.done_ms = in.now_ms - 1000;                   /* done: "Xong!" for 5 s, then back to ready */
    o = run(&in);
    assert(is(&o, 1, "Xong!"));
    in.now_ms = in.msg.done_ms + PANEL_HOLD_DONE_MS;
    o = run(&in);
    assert(is(&o, 0, "Phan loai rac") && is(&o, 1, "San sang"));

    in = base(); in.msg.mode = PM_LID;                   /* hand over CB2 */
    o = run(&in);
    assert(is(&o, 0, "Mo nap ngan 3") && is(&o, 1, "Bo rac vao..."));

    in = base(); in.msg.mode = PM_MANUAL; strcpy(in.msg.text, "Quay ngan 2");
    o = run(&in);
    assert(is(&o, 0, "Dieu khien tay") && is(&o, 1, "Quay ngan 2"));

    /* full warnings: line 2 always shows them, the LED follows the lid bin only */
    in = base(); in.full[3] = true;
    o = run(&in);
    assert(is(&o, 0, "Phan loai rac") && is(&o, 1, "NGAN 3 DAY! Do") && o.red == LED_ON && o.green == LED_OFF);

    in = base(); in.full[2] = true;                      /* scale bin full: LCD yes, LED no (no LED for bin 2) */
    o = run(&in);
    assert(is(&o, 1, "NGAN 2 DAY! Do") && o.green == LED_ON && o.red == LED_OFF);

    in = base(); in.full[2] = in.full[3] = true;
    o = run(&in);
    assert(is(&o, 1, "NGAN 2,3 DAY!") && o.red == LED_ON);

    in = base(); in.full[3] = true; in.msg.mode = PM_SORT; in.msg.bin = 3;   /* rubbish kept although the bin is full */
    o = run(&in);
    assert(is(&o, 0, "Rac khac->Ngan 3") && is(&o, 1, "NGAN 3 DAY! Do"));

    in = base(); in.full[3] = true; in.msg.mode = PM_SORT; in.msg.bin = 3; in.msg.done_ms = in.now_ms - 10;   /* full beats "Xong!" */
    o = run(&in);
    assert(is(&o, 1, "NGAN 3 DAY! Do"));

    /* faults */
    in = base(); in.tray_error = true;
    o = run(&in);
    assert(is(&o, 0, "Loi mam xoay") && is(&o, 1, "Can dat Home") && o.red == LED_BLINK && o.green == LED_OFF);

    in = base(); in.tray_error = true; in.full[3] = true;
    o = run(&in);
    assert(is(&o, 0, "Loi mam xoay") && is(&o, 1, "NGAN 3 DAY! Do"));

    in = base(); in.cb1_fault = true;
    o = run(&in);
    assert(o.red == LED_BLINK && o.green == LED_OFF && is(&o, 1, "San sang"));

    /* a lid bin outside 1..4 must not crash or light the red LED */
    in = base(); in.lid_bin = 0; in.full[1] = true;
    o = run(&in);
    assert(o.green == LED_ON && o.red == LED_OFF);

    puts("panel_logic: all tests passed");
    return 0;
}
