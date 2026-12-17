<div align="center">

# TrashNet — Đặc tả Kỹ thuật Hệ thống Phân loại Rác Thông minh

**Hệ thống phân loại rác tự động 4 ngăn kết hợp Thị giác máy tính (`YOLO11s` 7 lớp) · `ESP32-CAM OV2640` · `ESP32 Actuator` · `FastAPI Studio` · `Flutter`**

![Python](https://img.shields.io/badge/Python-3.13%20%7C%20FastAPI-0F766E?style=flat-square)
![YOLO11s](https://img.shields.io/badge/YOLO11s-mAP50%2095.2%25%20%7C%204.7ms-1E293B?style=flat-square)
![ESP-IDF](https://img.shields.io/badge/Firmware-ESP--IDF%20v5.4.4-0F766E?style=flat-square)
![WCAG](https://img.shields.io/badge/Web%20UI-WCAG%202.2%20AA%20%7C%20GZip-1E293B?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-64748B?style=flat-square)

</div>

---

## 1. Tổng quan Đặc tả & Tóm tắt Thông số Hệ thống

| Hạng mục | Đặc tả kỹ thuật |
|---|---|
| **Phân loại đầu vào → đầu ra** | **7 lớp YOLO** (`Battery`, `Electronic`, `Glass`, `Mask`, `Metal`, `Paper`, `Plastic`) → ánh xạ về **4 ngăn vật lý** |
| **Mô hình AI chính** | `YOLO11s` (`server/models/trashnet-det.pt`, `imgsz=640`, 9.42M params, 21.4 GFLOPs) |
| **Độ chính xác đo thực tế** | **`mAP50 = 95.2%`** (`mAP50-95 = 81.0%`, 1,204 ảnh `val_mixed`) · **`96.0%` độ chính xác 4 ngăn** trên ảnh ESP32-CAM thực tế (`val_real`) |
| **Tốc độ suy luận (GPU)** | **`4.7 ms/ảnh`** (RTX 3050 Laptop 6GB, FP16 AMP) · tổng chu trình chụp & phân loại **`~0.4 – 0.8 s`** |
| **Bộ dữ liệu chuẩn hóa** | 1 thư mục duy nhất `data/dataset/`: **7,000 ảnh gốc** (`5,950 train` / `1,050 val`, đều 1,000 ảnh/lớp) + **340 ảnh ESP32-CAM thực tế** |
| **Phần cứng IoT** | 1× `ESP32-CAM` (OV2640, SVGA `800×600`, MJPEG `:81` + HTTP `:80`) + 1× `ESP32 DevKit` (3 Servo, 2 HC-SR04, HX711 5kg, LCD 16×2 I2C, 2 LED) |
| **Kết nối & Tự phát hiện** | Zero-config: **mDNS (`_trashnet._tcp`) + UDP Beacon (`:5005`) + HTTP Heartbeat (15s)** + **ESP-NOW đồng bộ Wi-Fi đa kênh (`ch 1..13`)** |
| **Giao diện Web Studio** | `FastAPI` + Vanilla ES Modules (Light-first 2 tông `#0F766E` / `#1E293B`, 100% SVG nội tuyến, GZip giảm 61–85% dung lượng, đạt **WCAG 2.2 AA**) |
| **Ứng dụng Di động** | Flutter (`mobile/`): điều khiển qua Server LAN hoặc chạy độc lập |

---

## 2. Sơ đồ Nghiệp vụ & Luồng Hoạt động IoT

### 2.1. Sơ đồ Use Case Hệ thống

<p align="center">
  <img src="docs/iot_usecase_diagram.png" alt="Sơ đồ Use Case Hệ thống IoT TrashNet" width="100%">
</p>

### 2.2. Luồng Hoạt động Thời gian thực (End-to-End Workflow)

<p align="center">
  <img src="docs/iot_workflow_diagram.png" alt="Sơ đồ Luồng hoạt động IoT TrashNet" width="100%">
</p>

---

## 3. Đặc tả Phân loại AI (7 Lớp YOLO → 4 Ngăn Vật lý)

### 3.1. Bảng ánh xạ Lớp & Chính sách Ngăn

| ID YOLO | Lớp nhận diện | Mã ngăn (`shared/labels.json`) | Ngăn vật lý | Góc mâm quay | Cảm biến chuyên trách |
|:---:|---|---|---|---:|---|
| `5` | **Paper** | `paper` | **Ngăn 1 · Giấy** | `0°` (Home) | — |
| `0` | **Battery** | `ewaste` | **Ngăn 2 · Pin & Điện tử** | `+90°` (Phải) | Load cell 5 kg + HX711 (cân khối lượng & quy đổi VNĐ) |
| `1` | **Electronic** | `ewaste` | **Ngăn 2 · Pin & Điện tử** | `+90°` (Phải) | Load cell 5 kg + HX711 (đầy khi `≥ 4,000 g`) |
| `2` | **Glass** | `other` | **Ngăn 3 · Rác khác** | `−90°` (Trái) | CB1 siêu âm đo đầy (`≤ 3.0 cm`) + CB2 siêu âm mở nắp không chạm |
| `3` | **Mask** | `other` | **Ngăn 3 · Rác khác** | `−90°` (Trái) | CB1 đo đầy + CB2 mở nắp tự động |
| `4` | **Metal** | `other` | **Ngăn 3 · Rác khác** | `−90°` (Trái) | CB1 đo đầy + CB2 mở nắp tự động |
| `6` | **Plastic** | `plastic` | **Ngăn 4 · Nhựa** | `+180°` (Sau) | — |

> **Cơ chế Fallback an toàn:** Khi độ tin cậy thấp hơn ngưỡng `det_tau` (mặc định `0.30` cho thực nghiệm OV2640, cấu hình tại `server/models/det_metrics.json`), hệ thống gắn cờ `uncertain = true` và đẩy rác về **Ngăn 3 (`other`)** để tránh làm lẫn rác tái chế.

### 3.2. Đặc tả Tập dữ liệu & Quy trình Huấn luyện Chống Học vẹt (Anti-Overfit)

- **Chuẩn hóa Active Learning (`ml/active_learning_7cls.py`):** 7,000 ảnh nguồn chuẩn `1,000 ảnh/lớp`, lọc sạch 0 `Bio`, 0 ảnh hỏng, hạ cạnh dài `≤ 1280px`, chia đều `85% train (5,950)` / `15% val (1,050)`.
- **Ảnh thực tế ESP32-CAM (`data/dataset/raw/` & `labeled/`):** 340 ảnh OV2640 thật (`Paper: 100`, `Plastic: 60`, `Battery: 50`, `Electronic: 50`, `Mask: 40`, `Metal: 35`, `Glass: 5`), tách theo block 4 frame liên tiếp `75/25` (`263 train_real` / `77 val_real`) tránh rò rỉ khung hình liền kề.
- **Chiến lược Train 2-Stage (`ml/degrade_detect.py` + `ml/train_detect.py`):**
  - **Stage 1 (15 epoch, 4,726 ảnh):** `4,200` ảnh nền (70% sạch + 30% giả lập nhiễu/chói OV2640) + `train_real × 2`; `freeze=10`, `SGD`, `lr0=0.002`, `cos_lr`, `dropout=0.15`, `weight_decay=0.0015`.
  - **Stage 2 (12 epoch, 1,926 ảnh):** `1,400` ảnh replay cân bằng + `train_real × 2`; `freeze=6`, `lr0=0.0005`, `dropout=0.20`, chọn `best.pt` trên `val_mixed` (`1,204` ảnh = `val_real × 2` + `1,050 base/val`).

### 3.3. Số liệu Đánh giá Thực nghiệm

#### A. Hiệu năng trên `val_mixed` (`1,204` ảnh · `1,277` đối tượng)

| Lớp | Images | Instances | Precision | Recall | mAP@50 | mAP@50-95 |
|---|---:|---:|---:|---:|---:|---:|
| **All (7 lớp)** | **1,204** | **1,277** | **91.1%** | **91.2%** | **95.2%** | **81.0%** |
| `Paper` | 198 | 201 | 97.0% | 98.5% | 99.2% | 87.5% |
| `Mask` | 166 | 168 | 99.4% | 96.9% | 99.1% | 87.3% |
| `Battery` | 174 | 187 | 93.5% | 95.2% | 98.2% | 80.6% |
| `Glass` | 152 | 152 | 89.1% | 92.8% | 97.6% | 81.0% |
| `Metal` | 166 | 186 | 92.1% | 93.9% | 97.6% | 85.8% |
| `Plastic` | 174 | 184 | 89.1% | 89.7% | 93.5% | 80.2% |
| `Electronic` | 174 | 199 | 77.8% | 71.4% | 81.2% | 65.0% |

#### B. Ma trận Nhầm lẫn 4 Ngăn trên Ảnh Thực tế ESP32-CAM (`val_real`, 77 ảnh)

> Tại ngưỡng `det_conf = 0.25`, `det_tau = 0.62`: **độ chính xác phân ngăn đạt `96.0%`** (Riêng **Ngăn 1 Giấy: 24/24 = 100%**, **Ngăn 2 Pin & Điện tử: 23/24 = 95.8%**).

| Thực tế \ Dự đoán | Ngăn 1 · Paper | Ngăn 2 · E-waste | Ngăn 3 · Other | Ngăn 4 · Plastic | Bỏ sót (`bg`) |
|---|---:|---:|---:|---:|---:|
| **Paper** | **24** | 0 | 0 | 0 | 0 |
| **E-waste** (`Battery` + `Electronic`) | 0 | **23** | 1 | 0 | 0 |
| **Other** (`Glass` + `Mask` + `Metal`) | 0 | 3 | **11** | 3 | 0 |
| **Plastic** | 0 | 1 | 0 | **9** | 2 |

---

## 4. Đặc tả Phần cứng & Sơ đồ Mạch IoT

### 4.1. Sơ đồ Kết nối Phần cứng

<p align="center">
  <img src="docs/iot_circuit_diagram.svg" alt="Sơ đồ mạch kết nối ESP32 Actuator TrashNet" width="100%">
</p>

### 4.2. Bảng Phân chân (Pinout) & Yêu cầu Nguồn điện (`ESP32 Actuator`)

| Linh kiện | Chân GPIO ESP32 | Nguồn / Giao tiếp | Đặc tả kỹ thuật & Ràng buộc |
|---|---|---|---|
| **Servo quay mâm (MG996R 360°)** | `GPIO 26` | 5–6 V riêng (`≥ 3 A`), chung GND | Xung chuẩn `1500 µs` đứng yên, biên độ `Δ = ±250 µs`, quay không quá `±180°` và luôn quay ngược lại về Home để không xoắn dây |
| **Servo hất rác (MG995 180°)** | `GPIO 25` | 5–6 V chung nguồn servo | Góc nghỉ `4°` → góc hất `87°` (`fwd 600ms`, `hold 1500ms`, `rev 600ms`) |
| **Servo mở nắp Ngăn 3** | `GPIO 27` | 5–6 V chung nguồn servo | Đóng `10°` / mở `0°`; tự động mở khi CB2 phát hiện tay `≤ 3.0 cm` |
| **Siêu âm CB1 (đo đầy Ngăn 3)** | `TRIG 19` / `ECHO 35` | 5 V, **cầu chia áp 1kΩ + 2kΩ** về 3.3 V | Đo liên tục xuống Ngăn 3; `≤ 3.0 cm` hoặc vùng mù `< 2 cm` báo đầy sau 2 mẫu liên tiếp (`~0.6 s`) |
| **Siêu âm CB2 (mở nắp không chạm)** | `TRIG 21` / `ECHO 34` | 5 V, **cầu chia áp 1kΩ + 2kΩ** về 3.3 V | Quét chu kỳ `~0.3 s`; giữ nắp `lid_hold_ms = 2500 ms`, nghỉ chống nhiễu `lid_quiet_ms = 800 ms` sau khi hất |
| **Load Cell 5 kg + HX711 (Ngăn 2)** | `DT 32` / `SCK 33` | 3.3 V, GND | Đo trọng lượng vật rơi vào Ngăn 2 (`scale_min_item_g = 2 g`), báo đầy khi `≥ 4,000 g` (nhả cờ dưới `3,900 g`) |
| **LCD 16×2 I2C (PCF8574)** | `SDA 23` / `SCL 22` | 5 V (từ VIN/USB), địa chỉ `0x27`/`0x3F` | Dòng 1: `Welcome` hoặc tên ngăn đích; Dòng 2 cố định: `Can nang: <g> g` |
| **LED Xanh (trạng thái OK)** | `GPIO 13` | Qua điện trở `220–330 Ω` → GND | Sáng khi Ngăn 3 bình thường; nháy khi CB1 chưa đo xong |
| **LED Đỏ (cảnh báo đầy / lỗi)** | `GPIO 12` | Qua điện trở `220–330 Ω` → GND | **Strapping pin:** bắt buộc nối cực âm về GND (không kéo lên cao khi boot); nháy khi mất vị trí mâm (`needs_home`) |

### 4.3. Đặc tả `ESP32-CAM` & Đồng bộ Wi-Fi ESP-NOW

- **Cảm biến ảnh:** `OV2640`, độ phân giải mặc định `SVGA (800×600)`, `quality=10`, chạy 2 server độc lập: điều khiển HTTP trên cổng `:80` (`/status`, `/capture`, `/flash`, `/cam`) và luồng MJPEG trên cổng `:81` (`/stream`) để chụp ảnh không khóa luồng live.
- **Chính sách Đèn Flash:** Tắt hoàn toàn tự nháy khi chụp (`/capture`); đèn flash chỉ bật/tắt khi người dùng chủ động gửi lệnh `/flash?on=1|0`.
- **Cấu hình Wi-Fi 1 chạm (`firmware/tn_common/`):** Khi chưa có mạng, thiết bị phát SoftAP `TrashNet-ACT-XXXX` / `TrashNet-CAM-XXXX` (`192.168.4.1`) với Captive Portal tối giản. Khi nhập SSID/Password trên 1 mạch, mạch đó tự động phát gói **ESP-NOW (`TNWIFI1`)** quét toàn dải kênh `1..13` để đồng bộ Wi-Fi sang mạch còn lại.

---

## 5. Đặc tả Giao diện Web Studio, Hiệu năng & Trợ năng

Hệ thống gồm 2 ứng dụng web dùng chung hệ thiết kế **TrashNet Studio** (nền sáng Light-first `#F6F7F9` / `#FFFFFF`, 2 màu thương hiệu **Eco Teal `#0F766E`** + **Slate Navy `#1E293B`**, bo góc sắc nét `xs/sm` `3px–6px`, 100% icon SVG nội tuyến không dùng emoji, hỗ trợ đổi Dark/Light đồng bộ qua `localStorage`):

| Ứng dụng | Cổng | Chức năng chính |
|---|---|---|
| **TrashNet Smart Sorter** (`run_server.bat`) | `:8000` | 5 tab nghiệp vụ: **Live** (camera + hộp kết quả + điều khiển thủ công 4 ngăn/nắp/hất), **Lịch sử** (lưới ảnh + bảng log + Lightbox + xuất CSV), **Thống kê** (biểu đồ cột/donut + tổng khối lượng/VNĐ), **Thiết bị** (hiệu chuẩn servo, trim ngăn, tare/cal cân HX711, sao lưu cấu hình), **Cài đặt** |
| **TrashNet Dataset Collector** (`run_collect.bat`) | `:8010` | Thu thập dataset chuẩn 7 lớp: tự dò IP ESP32-CAM, chụp (`Space`), YOLO tự đóng khung & dự đoán, sửa box trực tiếp trên Canvas hoặc mở **X-AnyLabeling (`X`)** tự đồng bộ `.json`, quản lý **Kho ảnh Raw** theo từng lớp |

### Thông số Hiệu năng (`/webperf`) & Trợ năng (`/a11y`) đã Kiểm chứng

| Chỉ số | Kết quả đo thực tế |
|---|---|
| **Nén GZip an toàn (`SafeGZipMiddleware`)** | `base.css`: `32.1 KB → 6.4 KB (-80.0%)` · `/api/v1/history`: `37.3 KB → 5.4 KB (-85.5%)` · `history.js`: `10.6 KB → 3.4 KB (-68.1%)` · bỏ qua nén trên `/api/v1/events` (SSE) & `/api/v1/camera/stream` (MJPEG) |
| **Chống giật & Tối ưu mạng LAN** | Loại bỏ 100% request thừa do SSE tick ở trang Lịch sử; Google Fonts tải non-blocking (không treo trang khi mất Internet); ảnh lịch sử `loading="lazy" decoding="async"` kèm kích thước cố định (`CLS = 0`) |
| **Chuẩn Trợ năng WCAG 2.2 AA** | **12/12 cặp màu** Light & Dark vượt chuẩn tương phản `≥ 4.5:1` (`min 4.83:1`, `max 17.65:1`); đầy đủ `skip-link`, `aria-current="page"`, `aria-pressed`, `role="status"` / `aria-live`, Lightbox `role="dialog"` trả focus chuẩn bàn phím |

---

## 6. Cấu trúc Dự án & Hướng dẫn Vận hành Nhanh

```text
trashnet/
├── server/                 # FastAPI backend (:8000), collect_app.py (:8010), web UI (ES modules)
│   ├── models/             # trashnet-det.pt (YOLO11s 7-class) + det_metrics.json
│   └── web/                # Giao diện TrashNet Studio (không cần bước build)
├── firmware/               # Firmware ESP-IDF v5.4.4 (cam/, actuator/, tn_common/)
├── ml/                     # Active Learning (active_learning_7cls.py), degrade_detect.py, train_detect.py, eval_detect7.py
├── data/dataset/           # Dataset thống nhất (raw/ 340 ảnh ESP32-CAM, labeled/, base/data.yaml)
├── mobile/                 # Ứng dụng Flutter (Android/iOS)
├── docs/                   # Sơ đồ Use Case, Workflow IoT, Mạch phần cứng (.png/.svg)
└── shared/                 # labels.json (4 ngăn), device-api.md (hợp đồng HTTP/UDP/mDNS)
```

### Lệnh chạy nhanh (Windows)

```bat
:: 1. Khởi chạy Server phân loại chính (http://localhost:8000)
.\run_server.bat

:: 2. Khởi chạy Server thu thập Dataset & gán nhãn (http://localhost:8010)
.\run_collect.bat

:: 3. Nạp firmware ESP32-CAM / ESP32 Actuator
.\firmware\flash.bat cam COM6
.\firmware\flash.bat actuator COM7

:: 4. Huấn luyện lại mô hình 2-stage chống học vẹt & tự cập nhật lên server
.\run_retrain.bat
```

- Chi tiết giao thức HTTP/UDP/mDNS thiết bị: xem [`shared/device-api.md`](shared/device-api.md).
- Giả lập phần cứng không cần mạch thật: `.\run_fake_devices.bat` hoặc mở `firmware/actuator/diagram.json` trên Wokwi.

---

## 7. Bản quyền

Phát hành theo giấy phép [MIT License](LICENSE). Phát triển dựa trên nền tảng [garythung/trashnet](https://github.com/garythung/trashnet). Các thành phần bên thứ ba giữ nguyên giấy phép gốc: [Ultralytics YOLO](https://github.com/ultralytics/ultralytics) (AGPL-3.0), ESP-IDF (Apache-2.0), Flutter (BSD-3-Clause).
