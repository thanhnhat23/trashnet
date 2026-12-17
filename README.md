<div align="center">

# TrashNet — Smart Waste Sorting System Technical Specification

**Automated 4-bin waste sorting system powered by `YOLO11s` (7-class) · `ESP32-CAM OV2640` · `ESP32 Actuator` · `FastAPI Studio` · `Flutter`**

![Python](https://img.shields.io/badge/Python-3.13%20%7C%20FastAPI-0F766E?style=flat-square)
![YOLO11s](https://img.shields.io/badge/YOLO11s-mAP50%2095.2%25%20%7C%204.7ms-1E293B?style=flat-square)
![ESP-IDF](https://img.shields.io/badge/Firmware-ESP--IDF%20v5.4.4-0F766E?style=flat-square)
![WCAG](https://img.shields.io/badge/Web%20UI-WCAG%202.2%20AA%20%7C%20GZip-1E293B?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-64748B?style=flat-square)

</div>

---

## 1. System Specification Summary

| Specification | Value / Details |
|---|---|
| **Classification Pipeline** | **7 YOLO classes** (`Battery`, `Electronic`, `Glass`, `Mask`, `Metal`, `Paper`, `Plastic`) → mapped to **4 physical bins** |
| **Detection Model** | `YOLO11s` (`server/models/trashnet-det.pt`, `imgsz=640`, 9.42M parameters, 21.4 GFLOPs) |
| **Measured Accuracy** | **`95.2%` mAP@50** (`81.0%` mAP@50-95 across 1,204 `val_mixed` images) · **`96.0%` 4-bin accuracy** on real ESP32-CAM frames (`val_real`) |
| **Inference Latency (GPU)** | **`4.7 ms/frame`** (RTX 3050 Laptop 6 GB, FP16 AMP) · end-to-end capture & sort decision **`~0.4 – 0.8 s`** |
| **Unified Dataset** | Single root `data/dataset/`: **7,000 base images** (`5,950 train` / `1,050 val`, balanced 1,000/class) + **340 real ESP32-CAM images** |
| **IoT Hardware Nodes** | 1× `ESP32-CAM` (OV2640, SVGA `800×600`, MJPEG `:81` + HTTP `:80`) + 1× `ESP32 DevKit` (3 Servos, 2× HC-SR04, HX711 5 kg, I2C LCD 16×2, 2 LEDs) |
| **Discovery & Provisioning** | Zero-config: **mDNS (`_trashnet._tcp`) + UDP Beacon (`:5005`) + HTTP Heartbeat (15 s)** + **All-channel ESP-NOW Wi-Fi sync (`ch 1..13`)** |
| **Web Studio UI** | `FastAPI` + Vanilla ES Modules (Light-first 2-color `#0F766E` / `#1E293B`, 100% inline SVG, GZip `-61%` to `-85.5%`, **WCAG 2.2 AA** compliant) |
| **Mobile Companion** | Flutter (`mobile/`): LAN server control or standalone on-device mode |

---

## 2. Use Case & End-to-End IoT Workflow

### 2.1. System Use Case Diagram

<p align="center">
  <img src="docs/iot_usecase_diagram.png" alt="TrashNet IoT System Use Case Diagram" width="100%">
</p>

### 2.2. Real-Time Operational Workflow

<p align="center">
  <img src="docs/iot_workflow_diagram.png" alt="TrashNet IoT Operational Workflow Diagram" width="100%">
</p>

---

## 3. AI Classification Specification (7 YOLO Classes → 4 Physical Bins)

### 3.1. Class-to-Bin Mapping & Sensor Assignment

| YOLO ID | Raw Class | Bin ID (`shared/labels.json`) | Physical Bin | Tray Angle | Dedicated Bin Sensors |
|:---:|---|---|---|---:|---|
| `5` | **Paper** | `paper` | **Bin 1 · Paper** | `0°` (Home) | — |
| `0` | **Battery** | `ewaste` | **Bin 2 · Battery & Electronic** | `+90°` (Right) | 5 kg Load Cell + HX711 (weight measurement & value calculation) |
| `1` | **Electronic** | `ewaste` | **Bin 2 · Battery & Electronic** | `+90°` (Right) | 5 kg Load Cell + HX711 (full flag at `≥ 4,000 g`) |
| `2` | **Glass** | `other` | **Bin 3 · Other** | `−90°` (Left) | CB1 ultrasonic fill sensor (`≤ 3.0 cm`) + CB2 hands-free lid sensor |
| `3` | **Mask** | `other` | **Bin 3 · Other** | `−90°` (Left) | CB1 fill sensor + CB2 automatic lid |
| `4` | **Metal** | `other` | **Bin 3 · Other** | `−90°` (Left) | CB1 fill sensor + CB2 automatic lid |
| `6` | **Plastic** | `plastic` | **Bin 4 · Plastic** | `+180°` (Back) | — |

> **Safe Fallback Policy:** Whenever prediction confidence falls below `det_tau` (default `0.30` for live OV2640 operation, configured in `server/models/det_metrics.json`), the item is flagged `uncertain = true` and routed to **Bin 3 (`other`)** to prevent contaminating recyclable streams.

### 3.2. Dataset Architecture & Anti-Overfitting Training Pipeline

- **Active Learning Base (`ml/active_learning_7cls.py`):** 7,000 curated source images balanced at exactly `1,000 images/class` (zero `Bio`, zero corrupted files, longest edge downscaled `≤ 1280px`), stratified `85% train (5,950)` / `15% val (1,050)`.
- **Real ESP32-CAM Domain Set (`data/dataset/raw/` & `labeled/`):** 340 verified OV2640 captures (`Paper: 100`, `Plastic: 60`, `Battery: 50`, `Electronic: 50`, `Mask: 40`, `Metal: 35`, `Glass: 5`), split via strided 4-frame group blocks `75/25` (`263 train_real` / `77 val_real`) to prevent adjacent-frame leakage.
- **2-Stage Domain Fine-Tuning (`ml/degrade_detect.py` + `ml/train_detect.py`):**
  - **Stage 1 (15 epochs, 4,726 images):** `4,200` base pool (70% clean + 30% synthetic OV2640 blur/highlight degradation) + `train_real × 2`; `freeze=10`, `SGD`, `lr0=0.002`, `cos_lr`, `dropout=0.15`, `weight_decay=0.0015`.
  - **Stage 2 (12 epochs, 1,926 images):** `1,400` balanced replay + `train_real × 2`; `freeze=6`, `lr0=0.0005`, `dropout=0.20`; `best.pt` checkpoint selected on `val_mixed` (`1,204` images = `val_real × 2` + `1,050 base/val`).

### 3.3. Empirical Evaluation Metrics

#### A. Detection Performance on `val_mixed` (`1,204` images · `1,277` instances)

| Class | Images | Instances | Precision | Recall | mAP@50 | mAP@50-95 |
|---|---:|---:|---:|---:|---:|---:|
| **All (7 classes)** | **1,204** | **1,277** | **91.1%** | **91.2%** | **95.2%** | **81.0%** |
| `Paper` | 198 | 201 | 97.0% | 98.5% | 99.2% | 87.5% |
| `Mask` | 166 | 168 | 99.4% | 96.9% | 99.1% | 87.3% |
| `Battery` | 174 | 187 | 93.5% | 95.2% | 98.2% | 80.6% |
| `Glass` | 152 | 152 | 89.1% | 92.8% | 97.6% | 81.0% |
| `Metal` | 166 | 186 | 92.1% | 93.9% | 97.6% | 85.8% |
| `Plastic` | 174 | 184 | 89.1% | 89.7% | 93.5% | 80.2% |
| `Electronic` | 174 | 199 | 77.8% | 71.4% | 81.2% | 65.0% |

#### B. 4-Bin Confusion Matrix on Real ESP32-CAM Frames (`val_real`, 77 images)

> At `det_conf = 0.25`, `det_tau = 0.62`: **4-bin sorting accuracy reaches `96.0%`** (**Bin 1 Paper: 24/24 = 100%**, **Bin 2 E-waste: 23/24 = 95.8%**).

| Ground Truth \ Predicted | Bin 1 · Paper | Bin 2 · E-waste | Bin 3 · Other | Bin 4 · Plastic | Missed (`bg`) |
|---|---:|---:|---:|---:|---:|
| **Paper** | **24** | 0 | 0 | 0 | 0 |
| **E-waste** (`Battery` + `Electronic`) | 0 | **23** | 1 | 0 | 0 |
| **Other** (`Glass` + `Mask` + `Metal`) | 0 | 3 | **11** | 3 | 0 |
| **Plastic** | 0 | 1 | 0 | **9** | 2 |

---

## 4. Hardware & Electrical Specification

### 4.1. Circuit Wiring Diagram

<p align="center">
  <img src="docs/iot_circuit_diagram.svg" alt="ESP32 Actuator Circuit Diagram" width="100%">
</p>

### 4.2. GPIO Pinout & Electrical Constraints (`ESP32 Actuator`)

| Component | ESP32 GPIO | Power / Bus | Technical Specification & Constraints |
|---|---|---|---|
| **Tray Rotation Servo (MG996R 360°)** | `GPIO 26` | Dedicated 5–6 V (`≥ 3 A`), common GND | Neutral pulse `1500 µs`, drive `Δ = ±250 µs`; bounded to `±180°` and always reverses back to Home to prevent wire twisting |
| **Dump Arm Servo (MG995 180°)** | `GPIO 25` | Shared 5–6 V servo rail | Rest `4°` → Dump `87°` (`fwd 600 ms`, `hold 1500 ms`, `rev 600 ms`) |
| **Bin 3 Lid Servo** | `GPIO 27` | Shared 5–6 V servo rail | Closed `10°` / Open `0°`; auto-opens when CB2 detects a hand `≤ 3.0 cm` |
| **Ultrasonic CB1 (Bin 3 Full)** | `TRIG 19` / `ECHO 35` | 5 V + **1kΩ / 2kΩ voltage divider** to 3.3 V | Mounted under Bin 3 lid; flags full when `≤ 3.0 cm` or blind-zone (`< 2 cm`) across 2 consecutive readings (`~0.6 s`) |
| **Ultrasonic CB2 (Hands-Free Lid)** | `TRIG 21` / `ECHO 34` | 5 V + **1kΩ / 2kΩ voltage divider** to 3.3 V | Polled every `~0.3 s`; keeps lid open `lid_hold_ms = 2500 ms`, quiet window `lid_quiet_ms = 800 ms` after any sort job |
| **5 kg Load Cell + HX711 (Bin 2)** | `DT 32` / `SCK 33` | 3.3 V, GND | Measures Bin 2 item mass (`scale_min_item_g = 2 g`), triggers full at `≥ 4,000 g` (clears below `3,900 g`) |
| **LCD 16×2 I2C (PCF8574)** | `SDA 23` / `SCL 22` | 5 V (from VIN/USB), addr `0x27` / `0x3F` | Row 1: `Welcome` or target bin; Row 2 fixed: `Can nang: <g> g` |
| **Green Status LED (OK)** | `GPIO 13` | `220–330 Ω` series resistor → GND | Solid when Bin 3 is ready; blinks before first valid CB1 reading |
| **Red Status LED (Full / Error)** | `GPIO 12` | `220–330 Ω` series resistor → GND | **Strapping pin:** cathode must go to GND (never pull high at boot); blinks on tray position loss (`needs_home`) |

### 4.3. `ESP32-CAM` & ESP-NOW Wi-Fi Synchronization

- **Image Sensor:** `OV2640`, default `SVGA (800×600)`, `quality=10`, running dual isolated HTTP servers: control API on port `:80` (`/status`, `/capture`, `/flash`, `/cam`) and MJPEG live stream on port `:81` (`/stream`) so captures never stall streaming.
- **Flash Policy:** Automatic flash blink on `/capture` is disabled; LED flash toggles strictly via explicit `/flash?on=1|0` control.
- **One-Tap Wi-Fi Provisioning (`firmware/tn_common/`):** Unconfigured boards broadcast SoftAP `TrashNet-ACT-XXXX` / `TrashNet-CAM-XXXX` (`192.168.4.1`) with a minimal captive portal. Submitting Wi-Fi credentials on one board automatically broadcasts an encrypted-format **ESP-NOW (`TNWIFI1`)** packet across all channels (`ch 1..13`) to provision the sibling board simultaneously.

---

## 5. Web Studio, Performance & Accessibility Specification

Both web interfaces share the **TrashNet Studio** design system (Light-first `#F6F7F9` / `#FFFFFF`, 2-color brand palette **Eco Teal `#0F766E`** + **Slate Navy `#1E293B`**, sharp `xs/sm` radii `3px–6px`, 100% inline SVG icons with zero emojis, synced Dark/Light toggle via `localStorage`):

| Application | Port | Capabilities |
|---|---|---|
| **TrashNet Smart Sorter** (`run_server.bat`) | `:8000` | 5 views: **Live** (MJPEG viewfinder + AI verdict + manual 4-bin/lid/dump remote), **History** (Card Grid + Table + Lightbox + CSV export), **Stats** (Bar/Donut charts + weight/value totals), **Devices** (servo calibration, bin trim, HX711 tare/cal, config backup/restore), **Settings** |
| **TrashNet Dataset Collector** (`run_collect.bat`) | `:8010` | 7-class dataset capture studio: auto-discovers ESP32-CAM IP, one-key capture (`Space`), YOLO auto-box & prediction, interactive 8-handle Canvas editor + 1-click **X-AnyLabeling (`X`)** round-trip sync, searchable **Raw Gallery** by class |

### Verified Performance (`/webperf`) & Accessibility (`/a11y`) Benchmarks

| Metric | Measured Result |
|---|---|
| **Stream-Safe GZip (`SafeGZipMiddleware`)** | `base.css`: `32.1 KB → 6.4 KB (-80.0%)` · `/api/v1/history`: `37.3 KB → 5.4 KB (-85.5%)` · `history.js`: `10.6 KB → 3.4 KB (-68.1%)` · bypasses `/api/v1/events` (SSE) & `/api/v1/camera/stream` (MJPEG) |
| **LAN & Render Optimization** | Eliminated 1 Hz SSE refetch thrashing on History view (`100%` reduction in idle queries); non-blocking Google Fonts (instant First Paint on offline LAN); `loading="lazy" decoding="async"` with explicit image dimensions (`CLS = 0`) |
| **WCAG 2.2 AA Compliance** | **12/12 Light & Dark text/surface pairs pass `≥ 4.5:1`** (`min 4.83:1`, `max 17.65:1`); keyboard `skip-link`, `aria-current="page"`, `aria-pressed`, `role="status"` / `aria-live`, accessible `role="dialog"` Lightbox with focus restoration |

---

## 6. Repository Layout & Quick Start

```text
trashnet/
├── server/                 # FastAPI backend (:8000), collect_app.py (:8010), vanilla ES module web UI
│   ├── models/             # trashnet-det.pt (YOLO11s 7-class) + det_metrics.json
│   └── web/                # TrashNet Studio frontend (no build step required)
├── firmware/               # ESP-IDF v5.4.4 firmware (cam/, actuator/, tn_common/)
├── ml/                     # Active Learning (active_learning_7cls.py), degrade_detect.py, train_detect.py, eval_detect7.py
├── data/dataset/           # Unified dataset (raw/ 340 ESP32-CAM photos, labeled/, base/data.yaml)
├── mobile/                 # Flutter mobile app (Android/iOS)
├── docs/                   # Use Case, IoT Workflow, and Circuit Wiring diagrams (.png/.svg)
└── shared/                 # labels.json (4-bin schema), device-api.md (HTTP/UDP/mDNS contract)
```

### Quick Start Commands (Windows)

```bat
:: 1. Start the main TrashNet Sorter Server (http://localhost:8000)
.\run_server.bat

:: 2. Start the Dataset Collector Studio (http://localhost:8010)
.\run_collect.bat

:: 3. Flash ESP32-CAM / ESP32 Actuator firmware
.\firmware\flash.bat cam COM6
.\firmware\flash.bat actuator COM7

:: 4. Run 2-stage anti-overfit retraining & deploy to server/models/trashnet-det.pt
.\run_retrain.bat
```

- Full device HTTP/UDP/mDNS API contract: [`shared/device-api.md`](shared/device-api.md).
- Hardware simulation without physical boards: `.\run_fake_devices.bat` or open `firmware/actuator/diagram.json` in Wokwi.

---

## 7. License

Released under the [MIT License](LICENSE). Built upon [garythung/trashnet](https://github.com/garythung/trashnet). Third-party components retain their respective licenses: [Ultralytics YOLO](https://github.com/ultralytics/ultralytics) (AGPL-3.0), ESP-IDF (Apache-2.0), Flutter (BSD-3-Clause).
