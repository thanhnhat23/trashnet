<div align="center">

# ♻️ TrashNet

**Smart waste sorter — ESP32-CAM sees it, YOLO names it, the tray drops it in the right bin.**

</div>

---

## How it works

```
ESP32-CAM ──stream──▶ Server (FastAPI + YOLO) ◀──SSE──▶ Web UI / Flutter app
                              │
                              └──job──▶ ESP32 Actuator ─▶ tray · dump arm · lid · 2× ultrasonic
```

1. An item lands on the tray; the camera frame goes to the server.
2. YOLO detects and classifies it: **Paper · Glass · Other · Plastic**.
3. The actuator rotates to the bin, dumps, and returns the opposite way so cables never wind.

## Features

- 🎯 **YOLO detection** with per-bin scores, so you can see when the model hesitates
- ⚡ **Instant results** — shown right after inference, before the tray finishes moving
- 🤍 **White-on-white** handling via empty-tray reference and a low-threshold re-check
- 🗑️ **Bin-full alerts** per function: bin 3 by distance (CB1, ≤ 3 cm), bin 2 by weight (load cell); banner + notification in web and app, Auto waits until the bin is emptied
- ✋ **Hands-free lid** on bin 3 (CB2, own fast loop; hold and quiet times are settings), weight and price of glass
- 🔬 **7-class view** of what the model saw (Battery, Bio, Glass, Mask, Metal, Paper, Plastic) next to the 4-bin decision, with CSV export; unsure frames and empty-tray photos are saved for the next training round
- 📡 **Zero-config discovery** — mDNS, UDP beacon and heartbeat
- 📱 **Flutter app** — via the server, or standalone with on-device YOLO

## Quick start

```bat
run_server.bat                    :: http://localhost:8000
run_fake_devices.bat              :: optional: simulated hardware
firmware\flash.bat cam COM5
firmware\flash.bat actuator COM7
ml\train_detect.bat <bbox_dataset> [empty_tray_photos]
```

First boot (or after a Wi-Fi reset): join the open `TrashNet-CAM-XXXX` / `TrashNet-ACTUATOR-XXXX` network. The setup page opens by itself (captive portal; otherwise browse to `http://192.168.4.1`). Pick your 2.4 GHz network, type the password, tap **Save**. The board restarts and shows up in the server automatically. If a configured board cannot reach its Wi-Fi for a few minutes, it adds the same setup network again and the page is at `http://192.168.4.1:8080` (it does not pop up by itself in that case). `POST /wifi` with `{"ssid":"…","pass":"…"}` still works for scripts.

## Config backup

The server mirrors the actuator's calibration and scale data into `server/var/device_config.json` whenever they change (web, terminal or scale card). After `clean_flash.bat` erases the board, open the web UI: the empty board is detected and gets the saved values back automatically (Devices → *Sao lưu cấu hình* has a manual restore button). Wi-Fi credentials are not part of it: set them again on the setup page.

## Hardware

| Part | Pin | Note |
|---|---|---|
| MG996R tray servo (360°) | GPIO 26 | Separate 5–6 V ≥ 3 A supply, common GND |
| MG995 dump servo | GPIO 25 | 0–180° |
| Lid servo (bin 3) | GPIO 27 | |
| Ultrasonic CB1 — bin 3 full | TRIG 19 / ECHO 35 | Under the lid of bin 3, always looks into it. ≤ 3 cm = full, > 3 cm = not full |
| Ultrasonic CB2 — lid | TRIG 21 / ECHO 34 | Beside bin 3. A hand ≤ 3 cm opens the lid (`lid_hold_ms`, `lid_quiet_ms`) |
| Green LED (bin 3 not full) | GPIO 13 | Anode via 220-330 ohm, cathode to GND. Blinks while CB1 has not measured yet |
| Red LED (bin 3 full) | GPIO 12 | Anode via 220-330 ohm, cathode to GND (strapping pin: keep cathode to GND, never pull up to 3V3/5V or boot fails). Blinks on a tray error (`needs_home`) or when CB1 has had no echo for ~10 s |
| LCD 16x2 + I2C backpack (PCF8574) | SDA 23 / SCL 22, VCC 5V, GND | Address 0x27 or 0x3F (auto). Adjust the blue contrast pot until text shows. Ground must be common with the servo supply; take the 5V from VIN/USB, not from the servo supply. ECHO of both HC-SR04 must go through a 5V-to-3.3V divider (e.g. 1k + 2k) into G35/G34 (input-only pins). Serial key `w` tests the LCD and both LEDs. Without an LCD the board runs as before |
| HX711 + 5 kg load cell (bin 2) | DT 32 / SCK 33, VCC 3V3, GND | Tare + calibrate in Devices → Scale; glass is priced per kg |

```
          Bin 4 (180°)
               │
Bin 3 (−90°) ──●── Bin 2 (+90°)
               │
          Bin 1 (0°, front)
```

## Project layout

```
server/     FastAPI + web UI (vanilla ES modules, no build step)
mobile/     Flutter app
firmware/   cam/ · actuator/ · tn_common/  (ESP-IDF)
ml/         dataset, training, calibration
shared/     labels, design tokens, device API contract
```

Device API: [`shared/device-api.md`](shared/device-api.md)

## Dataset (detection, active learning)

Images and labels are not kept in git (`/data/**` is ignored, only `data.yaml` files are tracked). Get the
detection set from the team's Kaggle/Roboflow and put it at `data/detect/{train,val}/{images,labels}`.
`m_*` files were labelled by a person, `p2_*` are pseudo-labels from the round-1 model.

```bash
python ml/al_review.py --top 300 --copy   # rank p2_* by disagreement, copy the worst to data/review/batch
# fix data/review/batch in X-AnyLabeling or labelImg (YOLO format), delete images that are unusable
python ml/al_review.py --merge            # put the fixes back, mark them reviewed
python ml/al_review.py --pool             # round 3: the frames the server was unsure about + empty-tray photos -> data/review/batch
python ml/eval_detect7.py --data <real tray photos> --split ""   # 7-class + 4-bin confusion and suggested det_conf / det_tau
yolo detect train data=data/detect/data.yaml model=yolo_detect_new/weights/best.pt epochs=30 imgsz=640
```

`data/pbl4_split` and `data/dataset-resized` were committed before the ignore rule. To stop tracking them
(files stay on disk, but teammates' copies are deleted on their next pull, so agree first):
`git rm -r --cached data && git commit -m "chore: stop tracking datasets"`

## Tests

```bash
cd server && python -m pytest tests -q
python -m pytest ml/tests -q
sh firmware/actuator/test/run_host_tests.sh
```

## License

Released under the [MIT License](LICENSE). Copyright (c) 2017 Gary Thung.

Based on [garythung/trashnet](https://github.com/garythung/trashnet). Third-party components keep their own licenses: [Ultralytics YOLO](https://github.com/ultralytics/ultralytics) (AGPL-3.0), ESP-IDF (Apache-2.0), Flutter (BSD-3-Clause).
