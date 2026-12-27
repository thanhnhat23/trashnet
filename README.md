<p align="center"><img src="docs/trashnet.svg" width="84" height="84" alt="TrashNet logo"></p>
<h1 align="center">TrashNet</h1>
<p align="center">A tabletop waste sorter for students and research teams building and testing automated waste separation at the point of disposal.</p>
<p align="center"><a href="#try-studio">Quick start</a> · <a href="#how-the-ai-decides">AI</a> · <a href="#wi-fi">Wi-Fi</a> · <a href="#communication-architecture-and-protocols">Protocols</a> · <a href="#dataset-and-results">Measurements</a> · <a href="#verification">Tests</a> · <a href="README.vi.md">Tiếng Việt</a></p>

## What problem does TrashNet solve?

At a sorting station, people have to identify each item and choose the right bin. Once different materials land in the same bin, someone has to separate them again. TrashNet automates that first decision and the physical drop. A person places one item on the tray, and the machine identifies it and tips it into one of four bins.

For teams testing the prototype, a second question matters. When an item goes to the wrong bin, did the model misidentify it, did the software choose the wrong destination, or did the mechanism fail to follow the command? TrashNet shows the photo, prediction, selected bin and actuator status so the team can investigate each step.

| Distinct images | Waste classes | Physical bins | mAP50 on 98 camera images | Software tests |
|---:|---:|---:|---:|---:|
| 5,528 | 6 | 4 | 95.55% | 168/168 passed |

## How the system works

In the standard setup, an **ESP32-CAM** sends images to a local **FastAPI** server. **YOLO** recognizes six classes of waste. The server maps them to four physical bins, checks that the item is still present and sends a job to a second **ESP32**. That board drives the turntable, tipping mechanism and lid, then reports its status and sensor readings.

![Camera and actuator exchange images and job updates with the local server while Studio subscribes to results](docs/system.svg)

## What you can do with TrashNet

- **Run the sorter.** Start a single cycle or enable automatic sorting. Follow the camera feed and see when the system holds an item for review.
- **Monitor the hardware.** Check connectivity, calibrate the servos and track the weight in bin 2 and the fill level in bin 3.
- **Review results.** Compare predictions with photos, inspect daily counts and export records for analysis.
- **Improve the model.** Capture and label images in [Collector](server/collect_app.py), review uncertain samples and [retrain the detector](run_train.bat).

## TrashNet Studio

Studio supports English and Vietnamese. The screenshots follow six saved photos through the bundled detector. A simulator supplied the camera stream, scale readings and actuator responses. The [Flutter client](mobile/lib) also supports server-connected and standalone use.

![Studio detects a battery and shows the last item's 24 g alongside the 144 g currently in bin 2](docs/studio-live.png)

**Last item** shows the change in weight during one completed sort. **Current bin value** uses the weight on the scale right now. In the example above, a 24 g battery adds 48 VND to bin 2. The bin now holds 144 g worth 288 VND at 2,000 VND/kg. Emptying it returns the live readings to 0 g and 0 VND. The previous weighings stay in Statistics.

| In Studio | What you can do |
|---|---|
| Live | Sort an item or enable Auto. Expand **AI details** to inspect class scores and timing. Check both distance sensors, the scale and the current bin value below **Capture empty tray**. |
| History | Review photos, predictions and destinations for completed jobs. Filter, open a larger image or export CSV. |
| Statistics | Compare daily activity, class counts and cumulative weight. Total value applies the current price per kilogram to each category's accumulated weight. History and CSV retain the original amounts. |
| Devices | Set the price per kilogram, tare and calibrate the scale, reconnect a board, adjust servo travel or set Home. Saving a new price updates the current bin value. |
| Settings | Tune capture quality, detection thresholds and review sampling. Switch between English and Vietnamese from the header. |

![History grid with classified photos of a battery, circuit board, metal, mask, plastic and paper](docs/studio-history.png)

### What changes when the price changes?

The two weighings above add up to 144 g. At 2,000 VND/kg, History records 48 VND for the battery and 240 VND for the circuit board. Raising the rate to 5,000 VND/kg in **Devices** brings **Total value** to 720 VND in the open Statistics tab. The original entries still add up to 288 VND.

![Statistics with six sorts, two weighings and the updated value of 720 VND](docs/studio-stats.png)

The scale sits under bin 2. Emptying the bin resets its live value to zero while Statistics keeps the accumulated weight. Live displays zero for negative readings and readings within 2 g of zero. A dash means the reading is unavailable.

<details>
<summary>Devices · Quick tests, scale calibration and price per kilogram</summary>

![Device controls and the 144 g bin at the new price of 5,000 VND per kilogram](docs/studio-devices.png)

</details>

<details>
<summary>Settings · Class thresholds and validation results</summary>

When loading YOLO, the server compares the weights' SHA-256 digest with the [evaluation report](docs/split-evaluation.json). Studio shows the camera and mixed results side by side only when the report matches. After replacing the weights, regenerate the report and restart the server.

![Per-class thresholds and the active model's scores on 98 camera images and 998 mixed images](docs/studio-settings.png)

</details>

## Try Studio

On Windows, install Python with pip and run the following from the repository root. The launcher creates `server/.venv` and installs [the server dependencies](server/requirements.txt).

```powershell
.\run_server.bat
```

Open [Studio](http://localhost:8000) on a trusted LAN. Select **EN** in the header. **VI** switches back to Vietnamese. The browser remembers your choice. Save pending form edits first because switching reloads the current view.

For a bench session without boards, start the simulator in a second terminal and paste its two printed addresses into **Devices → Enter address manually**.

```powershell
.\server\.venv\Scripts\python.exe scripts\fake_devices.py
```

The simulator exercises the device API. For real detections on repository photos, use the [detector replay](#dataset-and-results). For data collection, start `.\run_collect.bat` and open [Collector](http://localhost:8010). Review proposed boxes and correct the class and boundaries before training with `.\run_train.bat`. Keep the previous checkpoint for comparison.

## How the AI decides

The ESP32-CAM provides JPEG captures and an MJPEG stream. The PC runs [YOLO](server/services/detector.py) with [the bundled weights](server/models/trashnet-det.pt). The [orchestrator](server/services/orchestrator.py) combines evidence across frames and checks the actuator before dispatch.

```mermaid
flowchart TD
    T[Auto polls the tray] --> R{Two frames show rim drift?}
    R -->|Yes| P[Pause Auto and check Home]
    R -->|No| A[Observe an item twice]
    A --> B[Capture a burst and check sharpness]
    M[Manual capture] --> B
    B --> C[Detect objects and retry on a smaller region if needed]
    C -->|Empty or multiple items| H[Hold tray]
    C -->|One item| D[Vote by destination]
    D --> E{Actuator ready and bin available?}
    E -->|No| H
    E -->|Yes| F{Fresh frame confirms one stable item?}
    F -->|No| H
    F -->|Yes| G[Send one sort command]
    G -->|Explicit busy response| E
    G -->|Accepted| J[Track matching job ID]
    G -->|Ambiguous response| K[Turn Auto off and ask the operator to check the tray]
    J -->|Completion confirmed| L[Add to history and statistics]
    J -->|Timeout| K
```

1. **Find the item.** Automatic mode polls every 3 seconds by default and needs two consecutive positive checks. The default burst uses five images. Blurry captures can be retried. With a saved empty tray, the server can look for foreground changes and retry detection on a smaller region.
2. **Separate the object from its shadow.** [Vision processing](server/services/vision.py) checks edges in changed regions and can tighten an elongated battery box around a compact outline. Soft shadows, reflective surfaces and low-contrast objects remain difficult. Recapture the empty tray after moving the camera or changing lighting.
3. **Choose a destination.** A dedicated bin needs a majority of qualifying votes, normally three of five. Battery and Electronic votes combine. A confirmed item with insufficient agreement can go to Other. An old record with zero confidence is shown as unidentified.
4. **Check again.** Before dispatch, including after a busy response, the server checks for motion, a hand, missing or multiple objects, and overlap with the previous location. In Auto, at least a third of the box must overlap the tray. A saved tray photo helps locate items when YOLO misses them. It cannot veto a YOLO detection, so a persistent false detection can still trigger a sort. Direct manual motor controls bypass image classification. Keep hands clear of moving parts.

| Bin | YOLO classes | Actuator sequence |
|---|---|---|
| 1 | Paper | Tip at home |
| 2 | Battery, Electronic | Read baseline, rotate, tip, settle, measure the change with HX711 and return |
| 3 | Mask, Metal, other confirmed items | Rotate, open lid, tip, close, measure fill with CB1 and return. CB2 senses hands at the lid. |
| 4 | Plastic | Rotate half a turn, tip and return |

The [bin definitions](shared/labels.json) describe this prototype's mechanical layout. Adapt the routing to your collection rules.

### Before a demonstration

- **Align the tray.** Center bin 1, set Home in Devices and select **Capture empty tray** with both lower edges visible. This saves a fixed rim measurement. The slow background refresh leaves that measurement unchanged. Repeat after adjusting the camera mount.
- **Check the framing.** The default maximum box area is 90%. Existing installations keep their saved limit. Leave space around large sheets, masks and plastic items. A weak Plastic prediction below 0.25 is ignored when its box reaches within 1% of the top, bottom and either side.
- **After an actuator restart**, check **Devices → Last reset**. A new boot ID ends the pending wait and pauses Auto. If the tray stopped away from Home or its position is unknown, use the jog controls to align bin 1 before selecting **Set home**. The board blocks sorting and rotation until then. The periodic reminder after 20 cycles is advisory.
- **Watch for an unconfirmed command.** A lost acknowledgement or a job timeout switches Auto off, including after a server restart. Check the tray and actuator before starting another cycle. Live shows the failure and the server logs it. Only a matching job ID with confirmed completion adds a new history record. Older records are unchanged. Completion confirms the board finished its sequence. It cannot prove the item fell.
- **Wait for live status.** Studio disables capture and manual motion on the Live page when updates stop. Controls return after a fresh server snapshot. The flash switch changes only after the camera confirms the request.
- **Check camera power.** A camera that reports a brownout reset starts with the flash off and waits 1.5 seconds before starting Wi-Fi. Studio shows the reset warning when it receives the camera heartbeat. This requires the updated camera firmware. Repeated resets still require a physical power check.

### How Studio detects tray drift

The [rim check](server/services/vision.py) compares line angles and distances in the two lower corners. It looks for a consistent rotation averaging at least 7° or a shift of both edges by at least 24 pixels in an 800 × 600 view. Auto pauses only after two frames indicate drift. It also checks the latest frame before sending a command. A missing reference or an obscured edge leaves alignment unknown. The check never uses background brightness to decide whether a YOLO prediction is valid.

In a local replay of one empty tray photo, the check flagged all eight simulated rotations of ±9°, ±10°, ±12° and ±15°. It left the five poses at 0°, ±2° and ±5° alone. The same results held at five brightness levels. Combining rotation and translation can move an edge outside the image. Of 96 combined poses, 29 triggered a warning, 29 lacked a usable edge pair and 38 continued without a warning. These are simulated camera views, not measured servo accuracy.

## Wi-Fi

Build the [camera](firmware/cam/README.md) and [actuator](firmware/actuator/README.md) from the same checkout. The first build generates a private `firmware/tn_common/wifi_pair_key.h`. Keep it and both binaries private. Use a separate key per installation. Changing the key requires rebuilding and flashing both boards.

With ESP-IDF configured, adjust the paths in [idf_env.bat](firmware/idf_env.bat) and replace these example serial ports.

```powershell
.\firmware\flash.bat cam COM6
.\firmware\flash.bat actuator COM7
```

On a fresh actuator, join `TrashNet-ACTUATOR-XXXX` and open http://192.168.4.1. Enter the 2.4 GHz Wi-Fi credentials once, leave camera sharing enabled and save. Use this open setup hotspot only in a trusted environment. A configured board normally joins the router directly. To reopen setup, hold BOOT on the idle running actuator for five seconds and release. A clean flash erases stored credentials.

```mermaid
sequenceDiagram
    participant C as ESP32-CAM
    participant A as Actuator
    participant W as Router
    alt Camera starts first
        C->>C: Listen even during setup
        A->>C: Offer saved network at boot
        C->>A: Challenge
    else Actuator starts first
        A->>W: Join saved network
        C->>A: Request on startup across channels
    end
    A->>C: Encrypted Wi-Fi settings via ESP-NOW
    C->>A: Acknowledge saved or matching settings
    C->>W: Join directly
```

Both power orders are supported by the [firmware](firmware/tn_common/wifi_sync.c). The camera makes up to two passes across channels 1–13. A matching configuration avoids a flash write and reboot. Each board keeps its own API key and server settings. **Camera saved Wi-Fi settings** confirms storage. Check the Cam indicator separately for connectivity.

**If the camera cannot join Wi-Fi**, leave the actuator running. With no saved network the camera opens setup after trying to sync. With saved credentials it opens setup after four disconnects or 20 seconds without an IP address, whichever comes first.

1. Join `TrashNet-CAM-XXXX` on a phone in a trusted environment. Stay connected even if the phone reports no internet.
2. Open http://192.168.4.1 and enter the same 2.4 GHz network as the actuator. If the camera already joined a different working network, open http://trashnet-cam.local on that network instead.
3. Save and reconnect the phone to the router. The camera uses the manual settings for this restart. Normal sharing resumes on the next reboot. The setup hotspot closes when the camera gets an IP address.

<details>
<summary>Actuator wiring and first calibration</summary>

![ESP32 actuator circuit including servos, ultrasonic sensors, HX711 and display](docs/iot_circuit_diagram.svg)

| Connection | ESP32 GPIO |
|---|---|
| Rotation, dump, lid servos | 26, 25, 27 |
| CB1 trigger / echo | 19 / 35 |
| CB2 trigger / echo | 21 / 34 |
| HX711 data / clock | 32 / 33 |
| LCD SDA / SCL | 23 / 22 |
| Green / red LEDs | 13 / 12 |

Use a separate servo supply with common ground and level-shift the ultrasonic echoes for 3.3 V inputs. Align bin 1, select **Set home** and calibrate rotation in both directions. Tare the empty bin 2 platform before calibrating with a known mass.
</details>

## Communication architecture and protocols

The camera supplies images, the PC chooses a bin, and the actuator (AC) runs the motors. Studio talks to the PC. Live video and sorting updates travel over separate connections, so a frozen picture alone cannot tell you whether the tray has stopped.

```mermaid
sequenceDiagram
    participant UI as Studio
    participant PC as FastAPI + YOLO
    participant C as ESP32-CAM
    participant A as Actuator
    UI->>PC: POST /api/v1/sort/capture
    PC->>C: GET /capture
    C-->>PC: JPEG frames
    PC->>PC: Detect, vote and check the tray
    PC->>A: POST /action with the target bin
    A-->>PC: 202 Accepted with job_id and boot_id
    loop Until completion, restart or timeout
        PC->>A: GET /status
        A-->>PC: Job, motion step and sensor readings
        PC-->>UI: Progress via SSE
    end
    PC-->>UI: Final result or interruption
```

| Connection | Transport and default port | Data and timing |
|---|---|---|
| Phone → board | HTTP 80, `POST /wifi` | The setup page submits the 2.4 GHz network name and password when you save. |
| AC ↔ CAM | ESP-NOW, no IP port | AC sends the SSID and password in an AES-256-GCM protected message. CAM confirms storage. The API key and server URL stay on each board. |
| Boards ↔ PC | mDNS, UDP 5353 | Boards advertise `_trashnet._tcp`. The server advertises `_trashnet-server._tcp` when mDNS is enabled. |
| Boards → LAN | UDP broadcast 5005 | Each board announces its role and HTTP address when it gets an IP and about every 10 s thereafter. |
| Boards → PC | HTTP 8000, `POST /api/v1/devices/heartbeat` | On IP acquisition and about every 15 s when the server is reachable. Includes board ID, firmware, IP, RSSI, uptime and free heap. |
| PC ↔ CAM | HTTP 80 and 81 | `GET /capture` returns a JPEG on demand. `GET /stream` on port 81 supplies MJPEG. Studio viewers share one upstream stream. |
| PC ↔ AC | HTTP 80 | `POST /action` queues a sort. The monitor polls `GET /status` about every 250 ms during a job or 350 ms with a viewer while idle. Responses include position, lid, distance, weight and reset reason. |
| Studio ↔ PC | HTTP 8000 | REST commands control capture and Auto. `/api/v1/camera/stream` carries MJPEG. `/api/v1/events` carries results and device changes via SSE, with a pulse after 5 s of silence. |

### How the server confirms a sort

This example follows one bin 3 command through `POST /action` and `GET /status`. The IDs are illustrative. On older firmware without `boot_id`, the server checks for a drop in uptime to detect a restart.

**Request**

```json
{"bin":3,"label":"other","name":"Rác khác"}
```

**HTTP 202 response**

```json
{"job_id":"a1b2c3d4","boot_id":"deaf1234"}
```

**Selected fields from a later status response**

```json
{"job_id":"a1b2c3d4","boot_id":"deaf1234","job_done":true,"step":"idle","position":1}
```

HTTP 202 means the board accepted the command. The server records the sort only when `GET /status` confirms completion for that job on the same boot. A temporary network gap leaves the job pending. If the board restarts, the acknowledgement is lost or the wait expires (default 30 s), Auto pauses without replaying the command. Inspect the tray before resuming.

[Device API and payloads](shared/device-api.md) · [Wi-Fi exchange](firmware/tn_common/wifi_sync.c) · [Job tracking](server/services/orchestrator.py)

## Why can a cycle appear to pause?

The [actuator](firmware/actuator/main/actuator.c) queues motion. The server tracks the job ID returned by `POST /action` through `GET /status`. Studio receives server-sent events separately from video. Reloading the page during a job restores the pending result.

| Observation | Check first |
|---|---|
| Bin 2 pauses while status still updates | The scale may wait up to 1.5 s for a baseline, settle for 600 ms after tipping, then wait up to 3 s for a reading. These are firmware limits. |
| Actuator stops answering while Server stays green | Compare job ID, uptime, reset reason and RSSI before and after the gap. A reboot during servo travel warrants checking the supply. |
| Server drops while the board still responds | Check the browser event connection and server logs. Inference runs off the event loop and overlapping actuator polls are serialized. |
| Only video freezes | Check the camera stream on port 81 separately from control on port 80. |

The original intermittent pause has no synchronized board and server trace. These checks distinguish likely causes without assigning a hardware or network fault prematurely. See the [device API](shared/device-api.md).

## Dataset and results

### Dataset size

The local training and validation lists contain **5,528 distinct images**. Stage 2 draws from stage 1. Both stages give the 330 camera images extra weight by listing them twice. Box counts below use each image once.

| Split | Entries | Distinct images | Labeled boxes |
|---|---:|---:|---:|
| Training stage 1 | 4860 | 4530 | 4922 |
| Training stage 2 | 1883 | 1553 | 1767 |
| Camera validation | 98 | 98 | 98 |
| Mixed validation | 998 | 998 | 1064 |

Mixed validation combines 900 images from the base dataset with the 98 camera images. No training image had the same SHA-256 hash as a validation image. Different views of the same object may still appear in both sets.

### Class distribution

| Class | Training images | Validation images | Total |
|---|---:|---:|---:|
| Battery | 738 | 163 | 901 |
| Electronic | 754 | 166 | 920 |
| Mask | 732 | 158 | 890 |
| Metal | 770 | 170 | 940 |
| Paper | 776 | 172 | 948 |
| Plastic | 760 | 170 | 930 |

Each image counts once per class. One validation image contains two classes, so the totals add up to 5,529 across 5,528 distinct images.

The original YOLO stage 1 plot shows labeled objects per class in the upper left. The other panels show how boxes vary in size and position. Training counts include repeated samples.

![YOLO stage 1 class distribution and bounding box statistics](docs/stage1-labels.jpg)

### Detection quality

| Validation set | Images | Precision | Recall | mAP50 | mAP50–95 |
|---|---:|---:|---:|---:|---:|
| Camera | 98 | 94.20% | 87.26% | 95.55% | 75.52% |
| Mixed | 998 | 94.79% | 94.48% | 96.54% | 82.75% |

Precision measures how often a prediction is correct. Recall measures how many labeled objects the detector finds. mAP50 scores detections at 50% box overlap (IoU). mAP50–95 averages across stricter thresholds up to 95%. These scores describe the [deployed detector](server/models/trashnet-det.pt). Measuring successful physical drops requires a separate hardware test.

### Confusion matrix

This heatmap comes from the [archived YOLO training run](yolo_detect_new/results/results.csv). Read down each column to see how the model classified a given class. The background row shows missed objects. The background column shows unmatched predictions.

![Normalized YOLO confusion matrix with true classes in columns and predicted classes in rows](yolo_detect_new/results/confusion_matrix_normalized.png)

[View raw detection counts](yolo_detect_new/results/confusion_matrix.png)

### Which items are hardest to recognize?

We also ran the server on the [329 single-item photos included in this repository](data/dataset/labeled/images). The highest-scoring prediction had the right class in **310 photos**. Of those, **299** also met the 0.50 IoU requirement. The 30 photos that missed one or both requirements break down into 12 wrong classes, 11 correct classes with poorly aligned boxes and 7 missing detections. These photos may overlap training data, so use this replay to check the server’s behavior on known examples.

| Class | Images | Correct class | Correct class and box | Both correct |
|---|---:|---:|---:|---:|
| Battery | 44 | 44 | 43 | 97.73% |
| Electronic | 50 | 50 | 47 | 94.00% |
| Mask | 40 | 36 | 36 | 90.00% |
| Metal | 35 | 26 | 22 | 62.86% |
| Paper | 100 | 100 | 100 | 100.00% |
| Plastic | 60 | 54 | 51 | 85.00% |
| **Total** | 329 | 310 | 299 | 90.88% |

The detector mistook four masks for plastic and missed five of the 35 metal items. Metal also had the lowest share of predictions with both the correct class and a matching box.

### Inference time

| Per image | Time |
|---|---:|
| Median | 22.35 ms |
| 95th percentile | 33.06 ms |

These timings cover the detector call. A complete sorting cycle also includes image capture, network transfer, voting and motor travel.

### Reproduce the results

<details>
<summary>Evaluation settings and commands</summary>

The replay uses the tracked JPEGs, a confidence threshold of 0.20 and five warm-up calls. Validation uses Ultralytics at image size 640 with a confidence floor of 0.001 and NMS IoU of 0.70. The validation command requires the four local manifests generated by [dataset preparation](ml/degrade_detect.py) and their images and labels.

In a separate local check, applying the Plastic edge rule preserved every match and miss on the 329 photos. Two of ten stored backgrounds previously passed the final image check. After the change, none passed. Each photo was repeated for five votes and a final check with motor commands disabled. These ten examples helped develop the rule, so they cannot estimate the false trigger rate at a new venue.

**How framing affects Auto.** Using one local tray reference and the same 329 photos, the server found at least one candidate in 242 photos at the 90% box area limit, 255 at 95% and 322 at 100%. The 80 extra candidates at 100% were labeled by the detector as Paper (38), Mask (26) or Plastic (16). This measures candidate availability before voting, not classification accuracy or successful drops. The rim check detected a usable pair of lines in 181 photos and flagged no drift across the set.

```powershell
.\server\.venv\Scripts\python.exe scripts\benchmark_detector.py
.\server\.venv\Scripts\python.exe scripts\evaluate_splits.py
```

[Timing environment and predictions](docs/detector-replay.json) · [Split counts and validation metrics](docs/split-evaluation.json)

</details>

## Verification

Run these checks before flashing. Install Playwright and its browser to include browser tests.

```powershell
.\server\.venv\Scripts\python.exe -m pip install playwright
.\server\.venv\Scripts\python.exe -m playwright install chromium
.\server\.venv\Scripts\python.exe -m pytest server/tests -q
```

On Linux or WSL with GCC, run `sh firmware/actuator/test/run_host_tests.sh`.

| Check | Evidence |
|---|---|
| Python and browser tests | 168 passed. One test covers all 7,776 five-frame voting sequences from six input cases. Simulated devices cover rim drift, occlusion, dropped replies, actuator restarts and timeouts. Chrome checks both languages, all 12 quick controls, mobile layouts and price changes across tabs. Tests also check that invalid rates and mismatched model reports are rejected. |
| Host C tests | Four programs passed for motion, scale, panel and pairing logic. |
| Firmware | Both targets built with ESP-IDF 5.4.4. |
| Physical bench | Pending. Test both boot orders, wrong pairing key, changed credentials, router loss, an upright battery with a shadow, removal during inference and servo travel under load. Record board and server timestamps together. |

[MIT license](LICENSE)
