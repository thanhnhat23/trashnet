# Kế hoạch triển khai cho nhóm: Nâng cấp YOLO Detection cho ESP32-CAM OV2640

Căn cứ theo đặc tả kỹ thuật: [SPEC_OV2640_DOMAIN.md](file:///D:/Project_A/trashnet/SPEC_OV2640_DOMAIN.md).

---

## Tổng quan phân công theo giai đoạn

```
[Phase 0: Chỉnh khay & chụp mẫu] ──► [Phase 1: Gán nhãn & tách train/val_real] ──┐
                                                                                 ├──► [Phase 3: Train 2 giai đoạn] ──► [Phase 4: Eval & Đưa lên Server]
[Phase 2: Code pipeline degrade_detect.py + train_detect.py] ────────────────────┘
```

*(Phase 2 có thể làm song song ngay trong lúc nhóm đi chụp ảnh và gán nhãn ở Phase 0–1).*

---

## Phase 0 — Chuẩn bị khay & thu thập ảnh thật từ OV2640
**Phụ trách đề xuất:** Thành viên phần cứng / vận hành mạch

- [ ] **0.1. Tối ưu bề mặt khay & ánh sáng (nếu cần)**
  - Kiểm tra khay trắng hiện tại: nếu quá bóng gây lóe đèn flash làm tàng hình `Plastic` / `Glass`, lót giấy/decal **trắng nhám hoặc xám rất nhạt** và tán sáng nhẹ trước LED flash.
  - Đảm bảo cố định góc đặt camera và bật server ở chế độ kết nối ổn định với ESP32-CAM (`SVGA`, `q=10`, `flash=1`).
- [x] **0.2. Chụp tập ảnh thật từ OV2640** *(đã thu 174 ảnh cho 5 lớp `Battery`, `Mask`, `Metal`, `Paper`, `Plastic` trong `data/esp32_raw_data`; `Bio` & `Glass` sẽ bổ sung thêm nếu cần)*
  - Thu thập **50–70 ảnh / lớp** (tổng **350–500 ảnh**) qua ESP32-CAM (`/capture?res=svga&q=10&flash=1&warmup=2`), lưu vào thư mục tạm theo từng đợt chụp (ví dụ `data/detect_ov2640/raw/`).
  - Yêu cầu đa dạng trong từng lớp (`Battery`, `Bio`, `Glass`, `Mask`, `Metal`, `Paper`, `Plastic`):
    - Đặt giữa khay, lệch mép khay, xoay 0°/45°/90°/180°.
    - Có khoảng 20% ảnh đặt 2 vật cùng lúc trên khay.
    - Riêng `Plastic`, `Glass`, `Paper`, `Mask`: chụp thêm tình huống ánh sáng gắt / bóng đổ.
- **Definition of Done (DoD):** Đủ ≥ 350 ảnh `.jpg` thật từ OV2640, rõ ràng từng đợt chụp để chia tách sạch.

---

## Phase 1 — Gán nhãn & chia tách `train_real` / `val_real`
**Phụ trách đề xuất:** 1–2 thành viên gán nhãn (X-AnyLabeling)

- [x] **1.1. Auto-label nháp bằng model hiện tại** *(script `ml/auto_label_ov2640.py`)*
  - Dùng `yolo_detect_new/weights/best.pt` chạy dự đoán xuất file `.txt` YOLO cho `data/detect_ov2640/raw/`.
- [x] **1.2. Kiểm tra & sửa bounding box bằng X-AnyLabeling** *(174/174 ảnh sạch, 0 rỗng, 0 lỗi)*
  - Mở `xanylabeling` (bản `gpu-cu13` đã cài sẵn) → **Upload → YOLO HBB** (kèm `classes.txt` 7 lớp: `Battery`, `Bio`, `Glass`, `Mask`, `Metal`, `Paper`, `Plastic`).
  - Sửa các box thiếu (`miss`), sai lớp (`class`), hoặc box dư (`extra`), sau đó **Export → YOLO HBB**.
- [x] **1.3. Tách cứng `train_real` và `val_real`** *(122 `train_real` / 52 `val_real`)*
  - Chia theo tỷ lệ **70% `train_real` (~250–350 ảnh)** / **30% `val_real` (~100–150 ảnh)** theo từng phiên/mẫu vật (không để 2 frame giống hệt nhau nằm ở cả train và val).
  - Cấu trúc thư mục chuẩn YOLO:
    - `data/detect_ov2640/train_real/{images,labels}`
    - `data/detect_ov2640/val_real/{images,labels}`
- **DoD:** 100% ảnh ở `train_real` và `val_real` có file `.txt` khớp tên, đủ 7 lớp, không trùng mẫu giữa train và val.

---

## Phase 2 — Xây dựng pipeline Degradation-Aware & Background Randomization
**Phụ trách đề xuất:** Thành viên ML / Code *(làm song song với Phase 0–1)*

- [x] **2.1. Viết script `ml/degrade_detect.py`** (tái sử dụng `degrade()` từ [ml/degrade.py](file:///D:/Project_A/trashnet/ml/degrade.py)):
  - Thêm chế độ **Highlight Compression** (tăng sáng vùng trắng / lóe nhẹ) vào hàm suy giảm cho khay nền trắng.
  - Sinh bản degraded cho **50% ảnh** trong `data/detect/train/images` (phân bổ Level 1: 50%, Level 2: 35%, Level 3: 15%) và copy nguyên file `.txt` tương ứng.
  - Kiểm soát tỷ lệ nền: giữ ~60–70% nền trắng/xám nhám + `train_real`, và ~30–40% nền màu/chất liệu khác từ tập gốc.
- [x] **2.2. Cập nhật [ml/train_detect.py](file:///D:/Project_A/trashnet/ml/train_detect.py) hỗ trợ train 2 giai đoạn cho domain OV2640**
  - Hỗ trợ truyền `--model` (khởi tạo từ `yolo_detect_new/weights/best.pt`), `--batch 8` (phù hợp RTX 3050 6 GB), và tách rõ Stage 1 (tổng quát + degrade) / Stage 2 (domain fine-tune `lr0=0.001`, giảm `mosaic=0.2`, `mixup=0.0`, đánh giá trên `val_real`).
- [x] **2.3. Chuẩn bị `data.yaml` cho Stage 1 và Stage 2**
  - `data_stage1.yaml`: `data/detect/train` (50% gốc + 50% degraded) + `train_real` (×2), `val` trỏ về `val_real`.
  - `data_stage2.yaml`: `train_real` (×4) + ảnh nền trắng degraded mức 1–2, `val` trỏ về `val_real`.
- **DoD:** Chạy thử `--epochs 1` không lỗi trên RTX 3050 6 GB (không OOM).

---

## Phase 3 — Huấn luyện 2 giai đoạn (Training)
**Phụ trách đề xuất:** Thành viên ML (máy có GPU RTX 3050 / Kaggle)

- [x] **3.1. Chạy Stage 1 — Generalization + Degradation** *(20 epochs, `SGD`, `batch=4`, `nbs=32`)*
  - Train 50–80 epochs (`imgsz=640`, `batch=8`, `device=0`), khởi tạo từ `yolo_detect_new/weights/best.pt`.
  - Theo dõi `mAP50` trên `val_real` và `data/detect/val`.
- [x] **3.2. Chạy Stage 2 — OV2640 Domain Fine-tuning** *(20 epochs → `mAP50=0.973`, `mAP50-95=0.893` trên `val_real`)*
  - Load `best.pt` từ Stage 1, train 25–35 epochs với `lr0=0.001`, `lrf=0.05`, `mosaic=0.2`, `mixup=0.0`.
  - Chọn checkpoint có `mAP50` và `recall` cao nhất trên **`val_real`**.
- **DoD:** Có file `best.pt` mới không bị giảm `mAP50` trên tập gốc (`>= 0.95`) và cải thiện rõ rệt trên `val_real`.

---

## Phase 4 — Đánh giá, Calibration ngưỡng & Đưa vào Server
**Phụ trách đề xuất:** Thành viên ML + Kiểm thử tích hợp

- [x] **4.1. Đánh giá trên `val_real` bằng [ml/eval_detect7.py](file:///D:/Project_A/trashnet/ml/eval_detect7.py)** *(4-bin acc = 100.0%, miss = 5.6%, `data/detect/val` = 97.8%)*
  ```powershell
  .\server\.venv\Scripts\python.exe ml\eval_detect7.py --weights <duong_dan_best_moi.pt> --data data\detect_ov2640\val_real --split "" --device 0
  ```
  - Kiểm tra `data/review/eval_detect7.md`:
    - Độ chính xác **4 ngăn** ≥ 90%.
    - Tỷ lệ bỏ sót (`bg` row) ≤ 8%.
    - Ở `det_tau`, tỷ lệ đúng ngăn ≥ 95%.
- [x] **4.2. Cập nhật model và ngưỡng vào Server** *(backup `trashnet-det-v2-backup.pt`, deploy `trashnet-det.pt`, `conf=0.50`, `tau=0.70`)*
  - Sao lưu `server/models/trashnet-det.pt` cũ, copy `best.pt` mới vào `server/models/trashnet-det.pt`.
  - Cập nhật `conf`, `tau` (và thông tin `source`, `trained_at`, `map50`...) vào [server/models/det_metrics.json](file:///D:/Project_A/trashnet/server/models/det_metrics.json).
- [ ] **4.3. Nghiệm thu thực tế End-to-End trên web**
  - Chạy `.\run_server.bat`, đặt mẫu thật từng loại (`Plastic` trong suốt, `Glass`, `Paper`, `Mask`, `Metal`, `Battery`, `Bio`) lên khay trắng qua ESP32-CAM.
  - Xác nhận hệ thống nhận diện đúng ngăn, không bỏ sót vật trắng trên nền trắng, và quay mâm/đổ đúng.
- **DoD:** Đạt toàn bộ tiêu chí nghiệm thu ở Mục 3 của [SPEC_OV2640_DOMAIN.md](file:///D:/Project_A/trashnet/SPEC_OV2640_DOMAIN.md).
