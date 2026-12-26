# TrashNet actuator · ESP32

Build with ESP-IDF from this directory using `idf.py set-target esp32` once, then `idf.py build flash monitor`.
Run `sh test/run_host_tests.sh` with GCC to check motion, scale, panel and Wi-Fi protocol logic.

Use a separate 5–6 V servo supply and a common ground. Check [wiring](../../docs/iot_circuit_diagram.svg) before powering up.
Configure [Wi-Fi](../../README.md#wi-fi) on this board. In Devices, calibrate neutral and turn times, align the tray with bin 1, select **Set home**, then tare and calibrate the empty bin 2 scale with a known mass.
See [the device API](../../shared/device-api.md) for job phases and calibration routes.
