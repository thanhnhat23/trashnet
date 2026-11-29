# SPEC: Cải thiện YOLO Detection cho ESP32-CAM OV2640 trên nền trắng

**Mục tiêu:** Giải quyết hiện tượng nhận diện đúng trên ảnh nét / nền màu nhưng sai khi chạy thực tế qua ESP32-CAM OV2640 trên khay nền trắng, bằng pipeline **Real OV2640 Data + Degradation-Aware Training + Controlled Background Randomization + 2-Stage Domain Fine-tuning**.

---

## 1. Bối cảnh & Chẩn đoán gốc rễ

| Hiện tượng quan sát | Nguyên nhân kỹ thuật |
|---|---|
| Ảnh nét trên nền màu đúng, trên nền trắng sai | Vật sáng màu / trong suốt (`Plastic`, `Glass`, `Paper`, `Mask`) mất tương phản biên trên nền trắng; lóe flash và phơi sáng tự động (AEC) làm cháy chi tiết cạnh. |
| Ảnh nét đúng, qua OV2640 (SVGA, `q=10`) sai | **Domain shift** từ cảm biến giá rẻ: độ phân giải thực thấp, nén JPEG block artifact, mờ focus/rung, nhiễu cảm biến, lệch cân bằng trắng (AWB) và tối góc (vignetting). |

**4 ngăn phân loại đích (từ 7 lớp YOLO):**
- `Paper` → Ngăn 1
- `Glass` → Ngăn 2
- `Plastic` → Ngăn 4
- `Battery`, `Bio`, `Mask`, `Metal` → `Other` (Ngăn 3)

---

## 2. Phạm vi & Nguyên tắc

- **Trong phạm vi (In-scope):**
  - Pipeline dữ liệu & huấn luyện lại YOLO11n (`imgsz=640`) trong `ml/`.
  - Tập kiểm thử thật `val_real` chụp trực tiếp từ ESP32-CAM OV2640 trên khay máy.
  - Tinh chỉnh ngưỡng `conf`, `tau` qua [ml/eval_detect7.py](file:///D:/Project_A/trashnet/ml/eval_detect7.py) cho [server/models/det_metrics.json](file:///D:/Project_A/trashnet/server/models/det_metrics.json).
  - Khuyến nghị tối ưu ánh sáng / bề mặt khay và thông số sensor OV2640.
- **Ngoài phạm vi (Out-of-scope):**
  - Không dùng GAN / Adversarial Domain Adaptation (phức tạp, khó hội tụ trên vật nhỏ như `Battery`, `Mask`).
  - Không đổi hợp đồng API của `server/` hay firmware `cam`.

---

## 3. Tiêu chí nghiệm thu (Acceptance Criteria)

Mọi thay đổi chỉ đạt yêu cầu khi kiểm tra trên tập **`val_real`** (ảnh thật chụp từ OV2640 trên khay trắng, không lẫn vào tập train):
1. **Độ chính xác 4 ngăn (4-bin accuracy)** ở ngưỡng `det_conf` đề xuất: **≥ 90%**, đặc biệt không nhầm `Plastic` / `Glass` / `Paper` sang `bg` (missed) khi đặt trên nền trắng.
2. **Tỷ lệ bỏ sót (`bg` row trong confusion matrix):** **≤ 8%**.
3. **Độ tin cậy ngưỡng `det_tau`:** tại `conf >= det_tau`, tỷ lệ chọn đúng ngăn đạt **≥ 95%** (theo `--target` của `eval_detect7.py`).
4. **Không giảm chất lượng trên ảnh nền khác:** test trên `data/detect/val` giữ `mAP50 ≥ 0.95`.

---

## 4. Thiết kế kỹ thuật (Pipeline 4 giai đoạn)

### Giai đoạn A — Thu thập dữ liệu miền thật từ OV2640 (`train_real` & `val_real`)
1. Chụp trực tiếp qua ESP32-CAM (`/capture?res=svga&q=10&flash=1&warmup=2`) ngay trên khay của máy:
   - **Tối thiểu 50–70 ảnh / lớp** (tổng ~350–500 ảnh), đủ 7 lớp.
   - Bao gồm: đặt chính giữa, đặt lệch mép, xoay nhiều góc, 2 vật gần nhau, bật/tắt flash, vật trong suốt/trắng (`Plastic`, `Glass`, `Paper`, `Mask`) trên nền trắng.
2. Auto-label nhanh bằng `yolo_detect_new/weights/best.pt`, kiểm tra và sửa box trong **X-AnyLabeling** (`YOLO HBB`).
3. Chia tách cố định theo từng lần chụp (tránh rò rỉ khung hình giống nhau):
   - `train_real`: ~70% (~250–350 ảnh)
   - `val_real`: ~30% (~100–150 ảnh) — **chỉ dùng để đánh giá, không đưa vào train**.

### Giai đoạn B — Degradation-Aware Augmentation cho Detection
Tái sử dụng logic suy giảm OV2640 từ [ml/degrade.py](file:///D:/Project_A/trashnet/ml/degrade.py) và mở rộng cho bài toán detection (ảnh + giữ nguyên nhãn `.txt` YOLO vì không làm biến dạng hình học hộp):
- **Áp dụng xác suất 50%** trên tập ảnh nét gốc `data/detect/train` (giữ 50% ảnh gốc để không mất khả năng nhận diện chi tiết sắc nét).
- **Phân bổ mức suy giảm:**
  - `Level 1` (50%): blur nhẹ, scale `0.65–0.85`, JPEG `35–55`, noise nhẹ.
  - `Level 2` (35%): blur vừa, scale `0.40–0.65`, JPEG `20–40`, noise vừa, lệch AWB (`temp=0.12`), glare nhẹ.
  - `Level 3` (15%): blur/motion mạnh, scale `0.30–0.45`, JPEG `15–28` (tránh xuống quá 10 làm biến mất vật nhỏ).
- **Bổ sung đặc trưng nền trắng cháy sáng (Highlight Compression):**
  - Với xác suất 25%, tăng sáng vùng sáng (`gamma < 0.8` + cộng offset `+10..+25` rồi clip `255`) để mô phỏng nền trắng bị lóe flash làm mờ biên `Plastic`/`Glass`/`Paper`.

### Giai đoạn C — Controlled Background Randomization
Thay vì random nền 100% (làm lệch phân phối so với khay thật), chia tỷ lệ nền trong tập huấn luyện tổng hợp như sau:
1. **60–70% nền gần với khay thực tế:**
   - Giữ nguyên ảnh nền trắng/xám nhạt + ảnh `train_real` từ OV2640.
   - Bổ sung biến thiên màu nền nhẹ theo AWB của OV2640 (trắng ngà, xám nhạt, trắng hơi xanh/vàng) thông qua `hsv_h=0.02, hsv_s=0.5, hsv_v=0.5` của YOLO.
2. **30–40% nền màu / chất liệu khác:**
   - Sử dụng các ảnh nền đa dạng sẵn có trong tập `m_*` / `p2_*` (hoặc copy-paste vật thể từ ảnh tách nền sang nền gỗ/gạch/xám tối có **làm mờ biên nhẹ 1–2 px** và **bóng đổ mềm** để tránh model học đường viền cắt cứng).
   - Mục tiêu: buộc backbone học hình dạng & chất liệu vật thể thay vì dựa vào tương phản nền.

### Giai đoạn D — Domain Adaptation bằng Fine-tuning 2 giai đoạn
Sử dụng lại quy trình 2 giai đoạn của [ml/train_detect.py](file:///D:/Project_A/trashnet/ml/train_detect.py), nâng cấp thành:

1. **Stage 1 — Generalization + Degradation (`epochs=50..80`, `imgsz=640`, `batch=8` hoặc `16`):**
   - Khởi tạo từ `yolo_detect_new/weights/best.pt` (hoặc `yolo11n.pt`).
   - Dữ liệu: `data/detect/train` (50% gốc + 50% degraded) + `train_real` (nhân bản ×2 để cân bằng số lượng).
   - Augmentation YOLO: `mosaic=0.8, mixup=0.1, hsv_h=0.02, hsv_s=0.5, hsv_v=0.5, erasing=0.15, close_mosaic=15`.
2. **Stage 2 — OV2640 Domain Fine-tuning (`epochs=25..35`, `lr0=0.001`, `lrf=0.05`):**
   - Khởi tạo từ `best.pt` của Stage 1.
   - Dữ liệu: ưu tiên tỷ lệ cao ảnh miền đích (`train_real` ×4 + ảnh nền trắng bị degrade mức 1–2).
   - Tắt hoặc giảm mạnh `mosaic=0.2`, `mixup=0.0` ở Stage 2 để model nhìn đúng tỷ lệ vật thể thực trên khay OV2640.
   - Chọn checkpoint tốt nhất dựa trên **`val_real`**, không chọn theo `val` ảnh nét cũ.

---

## 5. Tối ưu phần cứng & cấu hình suy luận đi kèm

1. **Bề mặt khay:** Nếu khay đang dùng nền trắng bóng gây lóe đèn flash, dán thêm lớp **nhám mờ (trắng nhám hoặc xám rất nhạt `#E5E7EB`)** giúp OV2640 giữ biên của chai nhựa/thủy tinh trong suốt tốt hơn rõ rệt.
2. **Đèn chiếu sáng:** Tán sáng nhẹ (giấy mờ/nhựa đục che LED flash hoặc đèn ring nhỏ) để giảm điểm chói cục bộ trên vật bóng (`Metal`, `Plastic`, `Glass`).
3. **Calibration sau khi train xong:**
   ```powershell
   .\server\.venv\Scripts\python.exe ml\eval_detect7.py --weights <best_new.pt> --data <path_to_val_real> --split "" --device 0
   ```
   Lấy 2 giá trị `det_conf` và `det_tau` gợi ý cập nhật vào [server/models/det_metrics.json](file:///D:/Project_A/trashnet/server/models/det_metrics.json).

---

## 6. Kế hoạch triển khai theo từng bước

| Bước | Công việc | Đầu ra |
|---|---|---|
| 1 | Chụp 350–500 ảnh thật từ OV2640 trên khay trắng, gán/sửa nhãn bằng X-AnyLabeling | `data/detect_ov2640/{train_real,val_real}` |
| 2 | Tạo script sinh dữ liệu degrade cho YOLO detection (kế thừa `ml/degrade.py`) + tạo `data.yaml` trộn dữ liệu | `ml/degrade_detect.py` (hoặc mở rộng `ml/degrade.py`) |
| 3 | Chạy Stage 1 + Stage 2 fine-tuning, theo dõi mAP50 trên `val_real` | `best.pt` mới |
| 4 | Chạy `ml/eval_detect7.py` trên `val_real`, cập nhật `server/models/det_metrics.json` & `server/models/trashnet-det.pt` | Model + ngưỡng mới chạy thực tế trên web |
