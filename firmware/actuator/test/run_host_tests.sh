#!/bin/sh
# Host-side unit tests for the maths, panel and Wi-Fi protocol (no ESP-IDF needed).
set -e
cd "$(dirname "$0")"
gcc -std=c11 -Wall -Wextra -O1 -o /tmp/tn_motion_test test_motion_math.c ../main/motion_math.c -lm
/tmp/tn_motion_test
gcc -std=c11 -Wall -Wextra -O1 -o /tmp/tn_scale_test test_scale_math.c ../main/scale_math.c -lm
/tmp/tn_scale_test
gcc -std=c11 -Wall -Wextra -O1 -o /tmp/tn_panel_test test_panel_logic.c ../main/panel_logic.c
/tmp/tn_panel_test
gcc -std=c11 -Wall -Wextra -O1 -o /tmp/tn_sync_test ../../tn_common/test/test_sync_protocol.c
/tmp/tn_sync_test
