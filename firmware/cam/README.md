# TrashNet camera · AI-Thinker ESP32-CAM

Build with ESP-IDF from this directory using `idf.py set-target esp32` once, then `idf.py build flash monitor`.
Use the same checkout as the actuator for [Wi-Fi pairing](../../README.md#wi-fi). The camera requests saved settings before joining Wi-Fi and listens for the actuator even in setup mode.

For standalone setup, connect to `TrashNet-CAM-XXXX`, open http://192.168.4.1 and save the network. Disable sharing on the actuator to keep separate credentials.
Check [the device API](../../shared/device-api.md) for capture, stream and flash controls.
